"""Port of `backend/src/lib/openaiCompatible.ts`: the shared POST-with-retry for every OpenAI-compatible endpoint.

A caller with a deadline passes `deadline` (a `time.monotonic()` value): it bounds the whole call, retries and their waits
included, as the reference's one `AbortSignal` does.
"""

import logging
import math
import random
import time
from typing import Any

import httpx

from tessera.lib.list_query import parse_number

RETRYABLE = {408, 409, 429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5


def post_json_with_retry(client: httpx.Client, url: str, api_key: str, body: Any, label: str, deadline: float | None = None,
                         *, repeatable: bool = False) -> Any:
    """`repeatable`: a lost answer costs nothing to ask for again, so it doesn't block the job's next run (`tessera.jobs`)."""
    last_error = ""
    for attempt in range(MAX_ATTEMPTS):
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            if attempt > 0:
                break  # the deadline passed during a wait: the reference stops retrying and reports the last status
            raise httpx.ReadTimeout("The operation was aborted due to timeout")
        # shortcut: httpx timeouts apply per phase, not to the whole call, so a server that trickles bytes can overrun the
        # budget by up to `remaining` per read. Upgrade to a watchdog thread if a provider ever does that.
        extra = {} if remaining is None else {"timeout": remaining}
        # follow_redirects=False matches fetch's `redirect: "error"` closely enough: a 3xx is a non-retryable failure.
        try:
            res = client.post(url, json=body, headers={"Authorization": f"Bearer {api_key}"}, follow_redirects=False, **extra)
        except httpx.TransportError as error:
            if not repeatable:
                from tessera.jobs import mark_provider_outcome_unknown
                mark_provider_outcome_unknown(error)
            raise
        if res.is_success:
            return res.json()
        last_error = f"{res.status_code} {res.text}"
        if res.status_code not in RETRYABLE or attempt == MAX_ATTEMPTS - 1:
            break
        # Honour Retry-After when the server sends one: a rate limiter knows how long it wants us gone.
        retry_after = parse_number(res.headers.get("retry-after") or "")
        delay = retry_after if math.isfinite(retry_after) and retry_after > 0 else (2**attempt * 500 + random.random() * 250) / 1000
        logging.getLogger("tessera").warning("[%s] %s, retrying in up to %sms", label, res.status_code, round(delay * 1000))
        # The wait honours the deadline too: a `Retry-After: 120` on a caller with a 15-second budget must not park the worker.
        if deadline is not None:
            delay = min(delay, max(deadline - time.monotonic(), 0))
        time.sleep(delay)
        if deadline is not None and time.monotonic() >= deadline:
            break
    raise RuntimeError(f"{label} request failed: {last_error}")
