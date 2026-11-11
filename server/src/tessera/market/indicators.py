"""Port of `backend/src/market/indicators.ts` (#88): the indicators are ours and they are arithmetic.

No I/O: every function takes closes, oldest first, and returns a number. Feed these `adjClose`, never `close`: over raw
closes a 2-for-1 split reads as a 50% crash. Each answers `None` rather than a number it cannot stand behind, because a
displayed indicator is a claim. Sums run left to right like `reduce`: Python 3.12+ `sum()` compensates and would round
differently.
"""

import math
import struct
from typing import Any

RSI_PERIOD = 14  # Wilder's original period
TRADING_DAYS_PER_YEAR = 252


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


def _usable_series(closes: list[float]) -> bool:
    return len(closes) > 0 and all(math.isfinite(close) for close in closes)


def _usable_period(period: Any) -> bool:
    return isinstance(period, (int, float)) and not isinstance(period, bool) and float(period).is_integer() and period > 0


def simple_moving_average(closes: list[float], period: Any) -> float | None:
    if not _usable_period(period) or not _usable_series(closes) or len(closes) < period:
        return None
    total = 0.0
    for close in closes[-int(period):]:
        total += close
    return total / period


def relative_strength_index(closes: list[float], period: Any = RSI_PERIOD) -> float | None:
    # One more close than the period: n closes give n-1 changes, and the first average is taken over `period` of them.
    if not _usable_period(period) or not _usable_series(closes) or len(closes) < period + 1:
        return None
    period = int(period)
    changes = [close - closes[index] for index, close in enumerate(closes[1:])]
    average_gain = average_loss = 0.0
    for index in range(period):
        average_gain += max(changes[index], 0) / period
        average_loss += max(-changes[index], 0) / period
    # Wilder's smoothing, which is what makes this the RSI rather than a moving average of gains.
    for index in range(period, len(changes)):
        average_gain = (average_gain * (period - 1) + max(changes[index], 0)) / period
        average_loss = (average_loss * (period - 1) + max(-changes[index], 0)) / period
    # A motionless price is neither overbought nor oversold: answered before "no losses means 100".
    if average_gain == 0 and average_loss == 0:
        return 50
    if average_loss == 0:
        return 100
    return 100 - 100 / (1 + average_gain / average_loss)


def volatility(closes: list[float]) -> float | None:
    """Annualised sample standard deviation of daily log returns, as a percent."""
    if not _usable_series(closes) or len(closes) < 3 or any(close <= 0 for close in closes):
        return None
    returns = [js_log(close / closes[index]) for index, close in enumerate(closes[1:])]
    total = 0.0
    for value in returns:
        total += value
    mean = total / len(returns)
    squares = 0.0
    for value in returns:
        squares += (value - mean) ** 2
    variance = squares / (len(returns) - 1)
    return math.sqrt(variance) * math.sqrt(TRADING_DAYS_PER_YEAR) * 100
