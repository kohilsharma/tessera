"""Port of `backend/src/synthesis/OpenAICompatibleSynthesisProvider.ts`: any OpenAI-compatible `/chat/completions` host."""

import re
import time
from typing import Any

import httpx

from tessera.lib.openai_compatible import post_json_with_retry
from tessera.synthesis.base import SynthesisRequest


_ORIGIN = re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*)://(?:[^/\\?#@]*@)?(?P<host>[^/\\?#:@\[\]%]+)(?::(?P<port>[0-9]*))?(?:[/\\?#].*)?", re.DOTALL)
_HOST = re.compile(r"[A-Za-z0-9._-]+")
_DEFAULT_PORTS = {"http": 80, "https": 443}
_C0_AND_SPACE = "".join(chr(i) for i in range(0x21))


def url_origin(value: str) -> str:
    """`new URL(value).origin` for the hosts an API base can be: http(s), an ASCII hostname or dotted IPv4, an optional port.
    A recorded `provider` is part of the reuse key, so a spelling that differs from Node's would make every historical run
    miss after the switch. Anything outside that shape raises instead of guessing (internationalised names, IPv6, escapes)."""
    match = _ORIGIN.fullmatch(value.strip(_C0_AND_SPACE))
    scheme = match.group("scheme").lower() if match else ""
    if not match or scheme not in _DEFAULT_PORTS or not _HOST.fullmatch(match.group("host")):
        raise ValueError(f"Unsupported URL for an origin: {value!r}")
    host = match.group("host").lower()
    labels = host.rstrip(".").split(".")
    if labels[-1].isdigit() and not (len(labels) == 4 and all(part.isdigit() and int(part) <= 255 and str(int(part)) == part for part in labels)):
        raise ValueError(f"Unsupported numeric host: {value!r}")  # Node would rewrite it as an IPv4 address
    port = int(match.group("port")) if match.group("port") else None
    if port is not None and port > 65535:
        raise ValueError(f"Invalid port: {value!r}")
    return f"{scheme}://{host}" + (f":{port}" if port is not None and port != _DEFAULT_PORTS[scheme] else "")


class OpenAICompatibleSynthesisProvider:
    def __init__(
        self, api_key: str, model: str, api_base: str, allowed_origin: str,
        # Reasoning models bill their working against the same completion budget as the answer, and on short validated JSON
        # prompts the working can spend the whole budget first. Not part of the OpenAI surface, so only sent when configured.
        disable_thinking: bool = False, client: httpx.Client | None = None,
    ) -> None:
        approved = url_origin(allowed_origin)
        if not url_origin(api_base).startswith("https://") or url_origin(api_base) != approved:
            raise ValueError(f"SYNTHESIS_API_BASE must use the approved origin {approved}")
        self.api_key, self.model, self.disable_thinking = api_key, model, disable_thinking
        self.api_base = api_base.removesuffix("/")
        self.client = client or httpx.Client()

    def complete(self, request: SynthesisRequest) -> str:
        messages = [*([{"role": "system", "content": request.system}] if request.system else []), {"role": "user", "content": request.prompt}]
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2 if request.temperature is None else request.temperature,
            "max_tokens": 2000 if request.max_tokens is None else request.max_tokens,
        }
        if request.json:
            body["response_format"] = {"type": "json_object"}
        if self.disable_thinking:
            body["thinking"] = {"type": "disabled"}
        deadline = None if request.timeout_ms is None else time.monotonic() + request.timeout_ms / 1000
        parsed = post_json_with_retry(self.client, f"{self.api_base}/chat/completions", self.api_key, body, request.task or "synthesis", deadline)
        choices = parsed.get("choices") if isinstance(parsed, dict) else None
        message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not content:
            raise RuntimeError(f"{self.model} returned no completion content")
        return content
