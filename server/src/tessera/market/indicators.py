"""Port of `backend/src/market/indicators.ts` (#88): the indicators are ours and they are arithmetic.

No I/O: every function takes closes, oldest first, and returns a number. Feed these `adjClose`, never `close`: over raw
closes a 2-for-1 split reads as a 50% crash. Each answers `None` rather than a number it cannot stand behind, because a
displayed indicator is a claim. Sums run left to right like `reduce`: Python 3.12+ `sum()` compensates and would round
differently.
"""

import math
from typing import Any

from tessera.lib.encoding import js_log

RSI_PERIOD = 14  # Wilder's original period
TRADING_DAYS_PER_YEAR = 252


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
