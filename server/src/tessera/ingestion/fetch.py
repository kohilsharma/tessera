"""Fetching for the RSS and extraction paths: `httpFetchText`, and `httpFetchPage` with its address vetting and pacing.

A feed link is untrusted input. Every address a publisher page resolves to is checked against the lists below before any
socket opens, the connection is then pinned to the addresses that passed (so a resolver that answers differently a moment
later cannot move it, while the URL host still carries Host and TLS SNI), and each redirect hop is vetted from scratch.
"""

import ipaddress
import itertools
import re
import socket
import threading
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpcore
import httpx

from tessera.ingestion.canonical_url import parse_url, publisher_domain
from tessera.lib.list_query import JS_WS, parse_number

USER_AGENT = "TesseraBot/0.1 (+https://github.com/kohilsharma/tessera)"
FETCH_TIMEOUT_SECONDS = 15
EXTRACTION_MIN_DOMAIN_INTERVAL_MS = 2_000
# A GKG window is ~3 MB compressed, so it gets a download-shaped timeout rather than the feed-shaped one.
ARCHIVE_FETCH_TIMEOUT_SECONDS = 60
# ADR-0018: the DOC API blocks a caller that identifies itself as a bot or asks too often, so it gets a browser-like User-Agent
# and a floor on the interval between requests. Its rate limit is real and stated outright: a rapid request is answered 200 with
# GDELT's own plain-text "Please limit requests to one every 5 seconds" notice.
DOC_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
DOC_MIN_INTERVAL_MS = 5_000
MAX_PAGE_BYTES = 4 * 1024 * 1024
MAX_PAGE_REDIRECTS = 5
PAGE_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

# Not globally routable. IPv6 must be global unicast (2000::/3) minus the special-purpose ranges inside it. Not `is_global`:
# the lists are the reference's, and a library's idea of "global" moves with its version.
NON_PUBLIC_IPV4 = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24",
    "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
)]
GLOBAL_UNICAST_IPV6 = ipaddress.ip_network("2000::/3")
NON_PUBLIC_GLOBAL_IPV6 = [ipaddress.ip_network(n) for n in ("2001::/23", "2002::/16", "3fff::/20")]


def _decode_utf8(body: bytes) -> str:
    """`TextDecoder().decode`: UTF-8, a leading BOM dropped, invalid bytes replaced."""
    return body.decode("utf-8-sig", errors="replace")


def http_fetch_text(url: str) -> str:
    """A feed (or any text) over plain GET, redirects followed, anything but 2xx an error."""
    response = httpx.get(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml, */*"},
        timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=True,
    )
    if not response.is_success:
        raise RuntimeError(f"{url} responded {response.status_code}")
    return _decode_utf8(response.content)


def http_fetch_bytes(url: str) -> bytes:
    """A GKG window's zip. GDELT names its files over plain http and redirects to https, so redirects are followed."""
    response = httpx.get(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/zip, */*"},
        timeout=ARCHIVE_FETCH_TIMEOUT_SECONDS, follow_redirects=True,
    )
    if not response.is_success:
        raise RuntimeError(f"{url} responded {response.status_code}")
    return response.content


# --- pacing ---------------------------------------------------------------------------------------------------------

# shortcut: the spacing is held in this process only, which is right while the worker is one process at concurrency 1
# (ADR-0015). Move it to a Redis-held timestamp if the ingestion queue is ever scaled out.
_ready_at: dict[str, float] = {}
_pace_lock = threading.Lock()


def pace(key: str, interval_ms: float) -> None:
    """One key's turn to make a request. The slot is claimed before sleeping, so two callers queue behind each other."""
    with _pace_lock:
        now = time.time() * 1000
        at = _ready_at.get(key, 0)
        wait_ms = max(0, at - now)
        _ready_at[key] = max(now, at) + interval_ms
    if wait_ms > 0:
        time.sleep(wait_ms / 1000)


def space_doc_request() -> None:
    pace("doc", DOC_MIN_INTERVAL_MS)


def http_fetch_doc_text(url: str) -> str:
    """The DOC API request: a browser identity, and a turn in the one-per-5-seconds queue first."""
    space_doc_request()
    response = httpx.get(
        url, headers={"User-Agent": DOC_USER_AGENT, "Accept": "application/json, */*"},
        timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=True,
    )
    if not response.is_success:
        raise RuntimeError(f"{url} responded {response.status_code}")
    return _decode_utf8(response.content)


def space_extraction_request(url: str) -> None:
    pace(publisher_domain(url), EXTRACTION_MIN_DOMAIN_INTERVAL_MS)


# --- address vetting ------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class PublicAddress:
    address: str
    family: int  # 4 or 6


@dataclass(frozen=True)
class PublicPageTarget:
    url: str  # the href
    hostname: str
    port: int
    addresses: tuple[PublicAddress, ...]  # never empty


Resolver = Callable[[str], list[PublicAddress]]


def is_public_address(entry: PublicAddress) -> bool:
    try:
        ip = ipaddress.ip_address(entry.address.split("%")[0])
    except ValueError:
        return False
    if entry.family == 4 and ip.version == 4:
        return not any(ip in net for net in NON_PUBLIC_IPV4)
    if entry.family == 6 and ip.version == 6:
        return ip in GLOBAL_UNICAST_IPV6 and not any(ip in net for net in NON_PUBLIC_GLOBAL_IPV6)
    return False


def system_resolve(hostname: str) -> list[PublicAddress]:
    # shortcut: getaddrinfo has no timeout of its own; the per-hop deadline is checked once it returns. Run it in a thread
    # with a timeout if a resolver that hangs is ever seen.
    found = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    seen: list[PublicAddress] = []
    for family, _type, _proto, _name, sockaddr in found:
        entry = PublicAddress(str(sockaddr[0]), 4 if family == socket.AF_INET else 6)
        if entry not in seen:
            seen.append(entry)
    return seen


def public_page_target(raw: str, resolve: Resolver = system_resolve) -> PublicPageTarget:
    """Keep every public address the resolver named and refuse the host only when it named none (NAT64 synthetic AAAA records
    sit beside the public IPv4 on some networks). Safe because the connection may use nothing but what this returns."""
    url = parse_url(raw)
    if url is None:
        raise ValueError(f"{raw} is not a public http(s) page URL")
    if url.protocol not in ("http:", "https:") or url.username or url.password:
        raise ValueError(f"{url.href} is not a public http(s) page URL")
    hostname = url.hostname.removeprefix("[").removesuffix("]")
    public = [entry for entry in resolve(hostname) if is_public_address(entry)]
    if not public:
        raise ValueError(f"{url.href} is not a public http(s) page URL")
    port = int(url.port) if url.port else (443 if url.protocol == "https:" else 80)
    return PublicPageTarget(url.href, hostname, port, tuple(public))


# --- one request ----------------------------------------------------------------------------------------------------

class _PinnedBackend(httpcore.SyncBackend):
    """Connects to a vetted address whatever name the pool asks for; TLS still verifies and sends the URL's own host."""

    def __init__(self, addresses: tuple[PublicAddress, ...]) -> None:
        self._addresses = addresses

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):  # noqa: ANN001 - httpcore's signature
        last: Exception | None = None
        for entry in self._addresses:  # the resolver's order; the first that connects wins
            try:
                return super().connect_tcp(entry.address, port, timeout, local_address, socket_options)
            except httpcore.ConnectError as err:
                last = err
        raise last or httpcore.ConnectError("no vetted address")


@dataclass(frozen=True)
class Redirect:
    to: str


@dataclass(frozen=True)
class Page:
    html: str


def _inflate(encoding: str, chunks):
    if encoding in ("", "identity"):
        yield from chunks
        return
    if encoding not in ("gzip", "x-gzip", "deflate"):
        raise RuntimeError(f"served an unsupported content-encoding {encoding}")
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS if "gzip" in encoding else zlib.MAX_WBITS)
    for chunk in chunks:
        yield inflater.decompress(chunk)
    yield inflater.flush()


def fetch_vetted_page(target: PublicPageTarget) -> Redirect | Page:
    """One request to a target whose addresses are already vetted. Redirects are reported, never followed (HTTP/1.1 only)."""
    url = urlsplit(target.url)
    default_port = 443 if url.scheme == "https" else 80
    host_header = target.hostname if target.port == default_port else f"{target.hostname}:{target.port}"
    deadline = time.monotonic() + FETCH_TIMEOUT_SECONDS
    pool = httpcore.ConnectionPool(network_backend=_PinnedBackend(target.addresses), http1=True, http2=False, retries=0)
    try:
        with pool.stream(
            "GET", target.url,
            headers=[
                (b"Host", host_header.encode()), (b"User-Agent", USER_AGENT.encode()),
                (b"Accept", b"text/html, application/xhtml+xml"), (b"Accept-Encoding", b"gzip, deflate"),
            ],
            extensions={"timeout": {"connect": FETCH_TIMEOUT_SECONDS, "read": FETCH_TIMEOUT_SECONDS, "write": FETCH_TIMEOUT_SECONDS, "pool": FETCH_TIMEOUT_SECONDS}},
        ) as response:
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in response.headers}
            if response.status in PAGE_REDIRECT_STATUSES:
                if not headers.get("location"):
                    raise RuntimeError(f"{target.url} redirected without a location")
                return Redirect(headers["location"])
            if not 200 <= response.status < 300:
                raise RuntimeError(f"{target.url} responded {response.status}")
            # A PDF or a video is not something Readability can read, and reading it to find that out is the waste this avoids.
            content_type = headers.get("content-type", "")
            if not re.match(JS_WS + r"*(text/html|application/xhtml\+xml)", content_type, re.IGNORECASE):
                raise RuntimeError(f"{target.url} served {content_type or 'no content type'}, not HTML")
            declared = parse_number(headers.get("content-length", "0"))
            if declared > MAX_PAGE_BYTES:
                raise RuntimeError(f"{target.url} declared {int(declared) if declared.is_integer() else declared} bytes")
            body = bytearray()
            for chunk in _inflate(headers.get("content-encoding", "").lower().strip(), response.iter_stream()):
                body += chunk
                if len(body) > MAX_PAGE_BYTES:
                    raise RuntimeError(f"{target.url} exceeded {MAX_PAGE_BYTES} bytes")
                if time.monotonic() > deadline:
                    raise TimeoutError("The operation was aborted due to timeout")
            return Page(_decode_utf8(bytes(body)))
    finally:
        pool.close()




@dataclass
class PageFetchDeps:
    resolve: Resolver = system_resolve
    fetch_vetted: Callable[[PublicPageTarget], Redirect | Page] = fetch_vetted_page


def http_fetch_page(raw_url: str, deps: PageFetchDeps | None = None) -> str:
    deps = deps or PageFetchDeps()
    url = parse_url(raw_url)
    if url is None:
        raise ValueError("Invalid URL")
    current = url.href
    for redirects in itertools.count():
        target = public_page_target(current, deps.resolve)
        current = target.url
        space_extraction_request(current)
        response = deps.fetch_vetted(target)
        if isinstance(response, Page):
            return response.html
        if redirects >= MAX_PAGE_REDIRECTS:
            raise RuntimeError(f"{raw_url} exceeded {MAX_PAGE_REDIRECTS} redirects")
        # Resolved against the hop it came from and vetted from scratch at the top of the loop: a redirect is the publisher
        # choosing the next address, so it is no more trusted than the link that started this.
        following = parse_url(response.to, current)
        if following is None:
            raise ValueError("Invalid URL")
        current = following.href
