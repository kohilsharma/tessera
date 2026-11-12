"""Page fetching for Readability extraction (`backend/src/ingestion/runConnector.ts` `httpFetchPage` and friends, #47, #70).

Loopback is refused by design, so the address rules are driven through an injected resolver and the transport through its own
seam, `fetch_vetted_page`, which takes an already-vetted target: the real pool over a real socket, nothing injected.
"""

import gzip
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tessera.ingestion import fetch
from tessera.ingestion.fetch import (
    EXTRACTION_MIN_DOMAIN_INTERVAL_MS, Page, PageFetchDeps, PublicAddress, PublicPageTarget, Redirect, fetch_vetted_page,
    http_fetch_page, pace, public_page_target, space_extraction_request, system_resolve,
)


def never(_target):
    raise AssertionError("an address that is not public must not reach the transport")


def resolves(*entries):
    return lambda _host: [PublicAddress(address, family) for address, family in entries]


def test_private_page_addresses_are_refused_before_fetching_including_redirect_destinations():
    calls = []
    deps = PageFetchDeps(resolve=system_resolve, fetch_vetted=lambda t: calls.append(t) or never(t))
    with pytest.raises(ValueError, match="public"):
        http_fetch_page("http://127.0.0.1/private", deps)
    assert calls == []

    hops = iter([Redirect("http://169.254.169.254/latest/meta-data")])
    deps = PageFetchDeps(resolve=system_resolve, fetch_vetted=lambda t: calls.append(t) or next(hops))
    with pytest.raises(ValueError, match="public"):
        http_fetch_page("http://93.184.216.34/start", deps)
    assert len(calls) == 1


@pytest.mark.parametrize("address", ["fec0::1", "100:0:0:1::1", "2001:2::1", "2002::1", "3fff::1", "::1", "::ffff:127.0.0.1"])
def test_a_host_whose_every_address_is_non_global_is_refused(address):
    deps = PageFetchDeps(resolve=resolves((address, 6)), fetch_vetted=never)
    with pytest.raises(ValueError, match="public"):
        http_fetch_page("http://ipv6.example/story", deps)


@pytest.mark.parametrize("address", ["0.0.0.1", "10.1.2.3", "100.64.0.1", "127.0.0.1", "169.254.169.254", "172.16.0.1", "192.0.0.1",
                                     "192.0.2.1", "192.168.1.1", "198.18.0.1", "198.51.100.1", "203.0.113.1", "224.0.0.1", "240.0.0.1"])
def test_every_reserved_ipv4_range_is_refused(address):
    deps = PageFetchDeps(resolve=resolves((address, 4)), fetch_vetted=never)
    with pytest.raises(ValueError, match="public"):
        http_fetch_page("http://v4.example/story", deps)


def test_the_transport_gets_every_public_address_in_the_answer_and_only_those():
    seen = []
    resolve = resolves(("10.1.2.3", 4), ("93.184.216.36", 4), ("64:ff9b::5db8:d824", 6), ("2606:2800:220:1:248:1893:25c8:1946", 6))
    deps = PageFetchDeps(resolve=resolve, fetch_vetted=lambda t: seen.append(t) or Page("<html><body>safe</body></html>"))
    assert "safe" in http_fetch_page("http://mixed.example/story", deps)
    assert seen[0].addresses == (PublicAddress("93.184.216.36", 4), PublicAddress("2606:2800:220:1:248:1893:25c8:1946", 6))


def test_a_url_with_credentials_or_another_scheme_is_refused():
    for url in ("ftp://example.com/x", "http://user:pass@example.com/x", "http://[::1]/x"):
        with pytest.raises(ValueError, match="public"):
            public_page_target(url, resolves(("93.184.216.34", 4)) if "[" not in url else system_resolve)


def test_more_than_five_redirects_is_an_error():
    deps = PageFetchDeps(resolve=resolves(("93.184.216.34", 4)), fetch_vetted=lambda _t: Redirect("/again"))
    with pytest.raises(RuntimeError, match="exceeded 5 redirects"):
        http_fetch_page("http://loop.example/start", deps)


class Clock:
    """Stands in for time.time and time.sleep: sleeping advances the clock, so pacing is asserted without waiting."""

    def __init__(self):
        self.now = 1_000_000.0
        self.slept: list[float] = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(fetch.time, "time", c.time)
    monkeypatch.setattr(fetch.time, "sleep", c.sleep)
    monkeypatch.setattr(fetch, "_ready_at", {})
    return c


def test_every_redirect_hop_is_paced_on_the_destination_publisher_domain(clock):
    hops = iter([Redirect("http://93.184.216.35/final"), Page("<html><body>done</body></html>")])
    deps = PageFetchDeps(resolve=resolves(("93.184.216.35", 4)), fetch_vetted=lambda _t: next(hops))
    assert "done" in http_fetch_page("http://93.184.216.35/start", deps)
    # The second hop is the same domain, so it waits out the interval the first one claimed.
    assert clock.slept == [EXTRACTION_MIN_DOMAIN_INTERVAL_MS / 1000]


def test_requests_to_one_publisher_are_spaced_and_another_publisher_is_not_held_up(clock):
    space_extraction_request("https://a.example/one")
    space_extraction_request("https://b.example/one")
    assert clock.slept == []
    space_extraction_request("https://a.example/two")
    assert clock.slept == [2.0]
    pace("k", 50)
    pace("k", 50)
    assert clock.slept[-1] == pytest.approx(0.05)


class PageServer:
    def __init__(self, handler):
        self.seen: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"  # bodies end when the connection closes, so a chunk-less body has no declared length

            def do_GET(self):
                outer.seen.append({"host": self.headers.get("Host"), "ua": self.headers.get("User-Agent")})
                try:
                    handler(self)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *_args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def get(self, path, addresses=(PublicAddress("127.0.0.1", 4),)):
        return fetch_vetted_page(PublicPageTarget(f"http://pinned.invalid:{self.port}{path}", "pinned.invalid", self.port, tuple(addresses)))

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def server():
    made = []

    def make(handler):
        made.append(PageServer(handler))
        return made[-1]

    yield make
    for s in made:
        s.close()


def test_a_page_is_fetched_over_the_socket_it_pinned_and_a_redirect_is_reported_not_followed(server):
    def handler(req):
        if req.path == "/moved":
            req.send_response(302)
            req.send_header("Location", "https://elsewhere.example/story")
            req.end_headers()
            return
        req.send_response(200)
        req.send_header("Content-Type", "text/html; charset=utf-8")
        req.end_headers()
        req.wfile.write(b"<html><body><article><p>a page, fetched over a real socket</p></article></body></html>")

    s = server(handler)
    assert "real socket" in s.get("/story").html
    assert s.get("/moved") == Redirect("https://elsewhere.example/story")
    # Every vetted address is handed over and the pool walks them: nothing listens on 127.0.0.2 and the page still arrives.
    assert "real socket" in s.get("/story", [PublicAddress("127.0.0.2", 4), PublicAddress("127.0.0.1", 4)]).html
    # The publisher is told who is asking and sees the name from the URL: the pin moves the socket, never the Host.
    assert [seen["host"] for seen in s.seen] == [f"pinned.invalid:{s.port}"] * 3
    assert all("TesseraBot" in seen["ua"] for seen in s.seen)


def test_a_gzip_body_is_inflated_and_a_bom_is_dropped(server):
    def handler(req):
        body = gzip.compress("﻿<html><body>café</body></html>".encode())
        req.send_response(200)
        req.send_header("Content-Type", "text/html")
        req.send_header("Content-Encoding", "gzip")
        req.end_headers()
        req.wfile.write(body)

    assert server(handler).get("/x").html == "<html><body>café</body></html>"


def test_a_page_it_cannot_read_and_one_it_cannot_hold_are_refused(server):
    def handler(req):
        if req.path == "/paper.pdf":
            req.send_response(200)
            req.send_header("Content-Type", "application/pdf")
            req.end_headers()
            req.wfile.write(b"%PDF-1.4")
        elif req.path == "/declared":
            req.send_response(200)
            req.send_header("Content-Type", "text/html")
            req.send_header("Content-Length", str(5 * 1024 * 1024))
            req.end_headers()
            req.wfile.write(b"a" * 1024)
        elif req.path == "/missing":
            req.send_response(404)
            req.end_headers()
        else:  # no declared length, so the ceiling can only be found by reading the body
            req.send_response(200)
            req.send_header("Content-Type", "text/html")
            req.end_headers()
            for _ in range(5):
                req.wfile.write(b"a" * 1024 * 1024)

    s = server(handler)
    with pytest.raises(RuntimeError, match=r"application/pdf.*not HTML"):
        s.get("/paper.pdf")
    with pytest.raises(RuntimeError, match="declared 5242880 bytes"):
        s.get("/declared")
    with pytest.raises(RuntimeError, match="exceeded 4194304 bytes"):
        s.get("/chunked")
    with pytest.raises(RuntimeError, match="responded 404"):
        s.get("/missing")
