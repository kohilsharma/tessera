"""Port of `backend/src/lib/openaiCompatible.ts`: the shared POST-with-retry for every OpenAI-compatible endpoint."""

import logging
import math
import random
import time
from typing import Any

import httpx

from tessera.lib.list_query import JS_WHITESPACE

RETRYABLE = {408, 409, 429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5


def _retry_after_seconds(value: str | None) -> float:
    """`Number(header)`: a missing header is `Number(null)`, 0. Anything not a finite positive number falls back."""
    text = (value or "").strip(JS_WHITESPACE)
    if "_" in text:
        return math.nan
    try:
        return float(text) if text else 0.0
    except ValueError:
        return math.nan


def post_json_with_retry(client: httpx.Client, url: str, api_key: str, body: Any, label: str) -> Any:
    last_error = ""
    for attempt in range(MAX_ATTEMPTS):
        # follow_redirects=False matches fetch's `redirect: "error"` closely enough: a 3xx is a non-retryable failure.
        res = client.post(url, json=body, headers={"Authorization": f"Bearer {api_key}"}, follow_redirects=False)
        if res.is_success:
            return res.json()
        last_error = f"{res.status_code} {res.text}"
        if res.status_code not in RETRYABLE or attempt == MAX_ATTEMPTS - 1:
            break
        retry_after = _retry_after_seconds(res.headers.get("retry-after"))
        delay = retry_after if math.isfinite(retry_after) and retry_after > 0 else (2**attempt * 500 + random.random() * 250) / 1000
        logging.getLogger("tessera").warning("[%s] %s, retrying in up to %sms", label, res.status_code, round(delay * 1000))
        time.sleep(delay)
    raise RuntimeError(f"{label} request failed: {last_error}")
