"""Port of `backend/src/market/index.ts`: the one door every market surface reads through (ADR-0036).

Cached against the Redis seam, which fails open: with Redis down every call goes to the provider and the feature still
works. The TTL keeps a Story panel inside Tiingo's free tier (one Ticker on one busy page is one call a minute however many
readers open it). A cached value wraps the Quote so a stored "nothing trades under that Ticker" is told from a miss.
An outage is not an answer and is never stored.
"""

import logging
from typing import Any

from tessera.lib.cache import Cache, ttl_from_env
from tessera.lib.list_query import JS_WHITESPACE
from tessera.market.provider import DailyBar, MarketProvider, MockMarketProvider, Quote, TiingoMarketProvider, normalize_ticker

DEFAULT_TTL_SECONDS = 60
DEFAULT_SERIES_TTL_SECONDS = 3_600
logger = logging.getLogger("tessera")

# A result is ("ready", value) or ("empty" | "unavailable", None).
Result = tuple[str, Any]
EMPTY: Result = ("empty", None)
UNAVAILABLE: Result = ("unavailable", None)


def _trim(value: str) -> str:
    return value.strip(JS_WHITESPACE)


def create_market_provider(settings) -> MarketProvider:
    api_key = _trim(settings.market_api_key)
    explicit = _trim(settings.market_provider).lower()
    if explicit and explicit not in ("mock", "tiingo"):
        raise ValueError(f'MARKET_PROVIDER must be mock or tiingo; got "{explicit}"')
    if (explicit or ("tiingo" if api_key else "mock")) == "mock":
        # A Mock *price* earns the warning more than a Mock vector does: only the Quote's `source` says no market set it.
        if not settings.market_provider:
            logger.warning("[market] no MARKET_API_KEY set - using the Mock provider; prices are simulated.")
        return MockMarketProvider()
    if not api_key:
        raise ValueError("MARKET_PROVIDER=tiingo needs MARKET_API_KEY")
    if not _trim(settings.market_api_base):
        raise ValueError("MARKET_API_BASE is required for the selected market provider")
    return TiingoMarketProvider(api_key, _trim(settings.market_api_base))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_cached_quote(value: Any) -> bool:
    # Cached JSON is untrusted: a key written by an older shape, or by hand.
    if not isinstance(value, dict) or "quote" not in value:
        return False
    quote = value["quote"]
    return quote is None or (isinstance(quote, dict) and _is_number(quote.get("price")))


def _quote_result(cached: dict) -> Result:
    return ("ready", cached["quote"]) if cached["quote"] else EMPTY


def quote_ttl(settings) -> int:
    return ttl_from_env(settings.market_quote_cache_ttl_seconds, DEFAULT_TTL_SECONDS)


def quotes_result(cache: Cache, settings, tickers: list[str]) -> dict[str, Result]:
    normalized = list(dict.fromkeys(t for t in (normalize_ticker(raw) for raw in tickers) if t))
    results: dict[str, Result] = {}
    misses: list[str] = []
    for ticker in normalized:
        cached = cache.get(f"quote:v1:{ticker}")
        if _is_cached_quote(cached):
            results[ticker] = _quote_result(cached)
        else:
            misses.append(ticker)
    if not misses:
        return results
    # Built outside the try: a bad MARKET_API_BASE or a missing key is a misconfiguration that must fail loudly.
    provider = create_market_provider(settings)
    try:
        fresh = provider.quotes(misses)
    except Exception as error:  # noqa: BLE001  any provider failure is "unavailable", never cached
        logger.warning("[market] batch quote failed: %s", error)
        return {**results, **{ticker: UNAVAILABLE for ticker in misses}}
    ttl = quote_ttl(settings)
    for index, ticker in enumerate(misses):
        value: Quote | None = fresh[index] if index < len(fresh) else None
        cache.set(f"quote:v1:{ticker}", {"quote": value}, ttl)
        results[ticker] = ("ready", value) if value else EMPTY
    return results


def quote_result(cache: Cache, settings, ticker: str) -> Result:
    normalized = normalize_ticker(ticker)
    return EMPTY if normalized is None else quotes_result(cache, settings, [normalized])[normalized]


def daily_series_result(cache: Cache, settings, ticker: str) -> Result:
    normalized = normalize_ticker(ticker)
    if normalized is None:
        return EMPTY
    key = f"market-series:v1:{normalized}"
    cached = cache.get(key)
    if isinstance(cached, dict) and isinstance(cached.get("series"), list):
        return ("ready", cached["series"]) if cached["series"] else EMPTY
    provider = create_market_provider(settings)
    try:
        fresh: list[DailyBar] = provider.daily_series(normalized)
    except Exception as error:  # noqa: BLE001
        logger.warning("[market] no daily series for %s: %s", normalized, error)
        return UNAVAILABLE
    cache.set(key, {"series": fresh}, ttl_from_env(settings.market_series_cache_ttl_seconds, DEFAULT_SERIES_TTL_SECONDS))
    return ("ready", fresh) if fresh else EMPTY


