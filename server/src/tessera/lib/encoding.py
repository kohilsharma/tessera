"""JSON the way Express prints it (`res.json`, i.e. JSON.stringify), for every response.

Timestamps are `Date.toISOString()`: UTC, exactly three fractional digits, truncated (never
rounded), `Z` suffix. Floats print as JavaScript prints numbers, so `1.0` is `1`.
"""

import base64
import hashlib
import json
import math
import re
import struct
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from fastapi.responses import Response
from starlette.datastructures import Headers
from starlette.types import Receive, Scope, Send


def iso_ms(moment: datetime) -> str:
    # shortcut: a naive datetime is read as UTC; upgrade if a `timestamp` (no tz) column is ever
    # shown to hold local time.
    utc = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    # `%Y` is not zero-padded on glibc (year 5 prints "5"); toISOString always prints four digits.
    return f"{utc.year:04d}{utc:-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z"


_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def js_string(value: str) -> str:
    """JSON.stringify of a string. A pair is one character in Python, so any surrogate left is lone, and
    well-formed JSON.stringify prints it as a lowercase `\\udXXX` escape where json.dumps would keep it raw."""
    return _LONE_SURROGATE.sub(lambda m: f"\\u{ord(m.group()):04x}", json.dumps(value, ensure_ascii=False))


def has_lone_surrogate(value: str) -> bool:
    return _LONE_SURROGATE.search(value) is not None


def without_lone_surrogates(value: str) -> str:
    """What reaches Postgres from Node: each lone surrogate becomes U+FFFD (Python's driver would refuse to encode it)."""
    return _LONE_SURROGATE.sub("\ufffd", value)


def utf8(value: str) -> bytes:
    """What Node's `hash.update(string)` hashes: UTF-8, with each lone surrogate as U+FFFD."""
    return without_lone_surrogates(value).encode("utf-8")


def utf16_len(value: str) -> int:
    return len(value.encode("utf-16-le", "surrogatepass")) // 2


def utf16_prefix(value: str, units: int) -> str:
    """`value.slice(0, units)`: may end in the first half of a surrogate pair, as in JS."""
    return value.encode("utf-16-le", "surrogatepass")[: units * 2].decode("utf-16-le", "surrogatepass")


def js_number(value: float) -> str:
    """ECMAScript Number::toString for a float; NaN and infinities are `null` as in JSON.stringify."""
    if not math.isfinite(value):
        return "null"
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    _, digit_tuple, exponent = Decimal(repr(abs(value))).as_tuple()
    digits = "".join(map(str, digit_tuple)).rstrip("0") or "0"
    # repr gives the shortest round-trip digits, the same ones JavaScript prints; only the layout differs.
    point = len(digit_tuple) + exponent  # value = 0.DIGITS * 10**point
    k = len(digits)
    if k <= point <= 21:
        body = digits + "0" * (point - k)
    elif 0 < point <= 21:
        body = digits[:point] + "." + digits[point:]
    elif -6 < point <= 0:
        body = "0." + "0" * -point + digits
    else:
        e = point - 1
        mantissa = digits[0] + ("." + digits[1:] if k > 1 else "")
        body = f"{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
    return sign + body


def _write(value: Any, out: list[str]) -> None:
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, str):
        out.append(js_string(value))
    elif isinstance(value, int):
        out.append(str(value))
    elif isinstance(value, float):
        out.append(js_number(value))
    elif isinstance(value, datetime):
        out.append(json.dumps(iso_ms(value)))
    elif isinstance(value, (UUID, Decimal)):
        # Decimal as a string: node-postgres returns `numeric` as a string too.
        out.append(json.dumps(str(value)))
    elif isinstance(value, dict):
        out.append("{")
        for index, (key, item) in enumerate(value.items()):
            if index:
                out.append(",")
            out.append(js_string(str(key)) + ":")
            _write(item, out)
        out.append("}")
    elif isinstance(value, (list, tuple)):
        out.append("[")
        for index, item in enumerate(value):
            if index:
                out.append(",")
            _write(item, out)
        out.append("]")
    else:
        raise TypeError(f"cannot encode {type(value).__name__} as JSON")


def dumps(value: Any) -> str:
    out: list[str] = []
    _write(value, out)
    return "".join(out)


class JSONResponse(Response):
    """Use for every response body, so no route can drift from the encoder above."""

    media_type = "application/json; charset=utf-8"

    def render(self, content: Any) -> bytes:
        return dumps(content).encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Express's etag package hashes the bytes with SHA-1 and prefixes their hexadecimal length.
        digest = base64.b64encode(hashlib.sha1(self.body, usedforsecurity=False).digest()).decode().rstrip("=")
        self.headers.setdefault("ETag", f'W/"{len(self.body):x}-{digest}"')
        headers = Headers(scope=scope)
        tags = [tag.strip().removeprefix("W/") for tag in headers.get("if-none-match", "").split(",")]
        fresh = (scope["method"] in ("GET", "HEAD") and 200 <= self.status_code < 300
                 and not re.search(r"(?:^|,)\s*no-cache\s*(?:,|$)", headers.get("cache-control", ""))
                 and not headers.get("if-modified-since")
                 and ("*" in tags or self.headers["etag"].removeprefix("W/") in tags))
        if fresh:
            kept = {name: value for name, value in self.headers.items()
                    if name not in ("content-type", "content-length", "transfer-encoding")}
            await Response(status_code=304, headers=kept)(scope, receive, send)
        else:
            await super().__call__(scope, receive, send)


class BytesResponse(JSONResponse):
    """A binary body with Express's weak ETag and 304 freshness, as `res.type(ext).send(buffer)` gives it."""

    def render(self, content: bytes) -> bytes:
        return content


def js_round(value: float) -> int:
    """`Math.round`: halves go up (Python's `round` goes to even)."""
    floor = math.floor(value)
    return floor + 1 if value - floor >= 0.5 else floor


def to_fixed2(value: float) -> str:
    """`Number.prototype.toFixed(2)`: the exact decimal value, ties going away from zero (`format` rounds ties to even)."""
    return str(Decimal(0 if value == 0 else value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def to_precision2(value: float) -> float:
    """`Number(value.toPrecision(2))`: two significant digits, exact ties going up."""
    exact = Decimal(value)
    return float(exact.quantize(Decimal(1).scaleb(exact.adjusted() - 1), rounding=ROUND_HALF_UP)) if value else 0.0


_LN2_HI, _LN2_LO = 6.93147180369123816490e-01, 1.90821492927058770002e-10
_TWO54 = 1.80143985094819840000e+16
_LG = (6.666666666666735130e-01, 3.999999999940941908e-01, 2.857142874366239149e-01, 2.222219843214978396e-01,
       1.818357216161805012e-01, 1.531383769920937332e-01, 1.479819860511658591e-01)


def js_log(x: float) -> float:
    """`Math.log` as V8 computes it (fdlibm `__ieee754_log`). libm's `log` differs in the last bit for some inputs, and the
    standard deviation below subtracts near-equal numbers, so that bit surfaces in the 14th digit of the volatility."""
    if x != x or x <= 0 or x == math.inf:
        return math.nan if x != x or x < 0 else -math.inf if x == 0 else math.inf
    bits = struct.unpack("<Q", struct.pack("<d", x))[0]
    hx, lx, k = bits >> 32, bits & 0xFFFFFFFF, 0
    if hx < 0x00100000:  # subnormal: scale up
        k -= 54
        x *= _TWO54
        bits = struct.unpack("<Q", struct.pack("<d", x))[0]
        hx, lx = bits >> 32, bits & 0xFFFFFFFF
    k += (hx >> 20) - 1023
    hx &= 0x000FFFFF
    i = (hx + 0x95F64) & 0x100000
    x = struct.unpack("<d", struct.pack("<Q", ((hx | (i ^ 0x3FF00000)) << 32) | lx))[0]  # normalize x or x/2
    k += i >> 20
    f = x - 1.0
    dk = float(k)
    if (0x000FFFFF & (2 + hx)) < 3:  # |f| < 2**-20
        if f == 0.0:
            return 0.0 if k == 0 else dk * _LN2_HI + dk * _LN2_LO
        r = f * f * (0.5 - 0.33333333333333333 * f)
        return f - r if k == 0 else dk * _LN2_HI - ((r - dk * _LN2_LO) - f)
    s = f / (2.0 + f)
    z = s * s
    i = hx - 0x6147A
    w = z * z
    j = 0x6B851 - hx
    t1 = w * (_LG[1] + w * (_LG[3] + w * _LG[5]))
    t2 = z * (_LG[0] + w * (_LG[2] + w * (_LG[4] + w * _LG[6])))
    i |= j
    r = t2 + t1
    if i > 0:
        hfsq = 0.5 * f * f
        return f - (hfsq - s * (hfsq + r)) if k == 0 else dk * _LN2_HI - ((hfsq - (s * (hfsq + r) + dk * _LN2_LO)) - f)
    return f - s * (f - r) if k == 0 else dk * _LN2_HI - ((s * (f - r) - dk * _LN2_LO) - f)


def is_number(value: Any) -> bool:
    """JS `typeof value === "number"`: a bool is not one here."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)
