"""Port of `backend/src/market/MarketProvider.ts` and the two adapters beside it, plus Equibles (ADR-0036).

The market seam is the third instance of ADR-0003's pattern: a narrow interface, a real provider chosen from env, and a
deterministic Mock beside it. A Quote is a plain dict in the reference's key order, and its `source` ("tiingo",
"equibles" or "mock") is the rater's name that must travel with the number: a Mock price is plausible-looking and must never
read as a market's.
"""

import math
import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import quote as url_quote
from urllib.parse import urlparse

import httpx

from tessera.lib.encoding import is_number, iso_ms, js_round
from tessera.lib.list_query import JS_WHITESPACE, parse_date

# A Ticker is checked before it becomes a URL query or a cache key, since it arrives from an `Entity` row an Admin edits.
TICKER = re.compile(r"[A-Z][A-Z0-9]{0,6}(?:[.\-][A-Z]{1,3})?")
REQUEST_TIMEOUT_S = 5.0
MOCK_SERIES_DAYS = 260
MOCK_AS_OF = "2026-01-01T00:00:00.000Z"  # fixed, not now(): a Mock whose timestamp moves is one two calls disagree about

Quote = dict[str, Any]
DailyBar = dict[str, Any]


def normalize_ticker(ticker: str) -> str | None:
    upper = ticker.strip(JS_WHITESPACE).upper()
    return upper if TICKER.fullmatch(upper) else None


class MarketProvider(Protocol):
    """`None` in `quotes` is an answer (no quote for that Ticker). Being unreachable is not an answer and raises."""

    def quotes(self, tickers: list[str]) -> list[Quote | None]: ...
    def daily_series(self, ticker: str) -> list[DailyBar]: ...


def _round2(value: float) -> float:
    return js_round(value * 100) / 100


def _hash(ticker: str) -> int:
    """`value * 31 + charCodeAt >>> 0` over UTF-16 code units."""
    data = ticker.encode("utf-16-le", "surrogatepass")
    value = 0
    for i in range(0, len(data), 2):
        value = (value * 31 + (data[i] | (data[i + 1] << 8))) & 0xFFFFFFFF
    return value


class MockMarketProvider:
    """ADR-0003's Mock. Its only input is the Ticker, so the same Ticker is always the same price. The prices are derived,
    not a table: a hardcoded table would be a claim about what real companies are worth."""

    def quotes(self, tickers: list[str]) -> list[Quote | None]:
        result: list[Quote | None] = []
        for ticker in tickers:
            seed = _hash(ticker)
            previous_close = _round2(20 + (seed % 48_000) / 100)
            change_percent = _round2(((seed % 1_001) - 500) / 100)  # at most +-5%, so a watchlist shows both directions
            price = _round2(previous_close * (1 + change_percent / 100))
            result.append({
                "ticker": ticker, "price": price, "change": _round2(price - previous_close), "changePercent": change_percent,
                "previousClose": previous_close, "asOf": MOCK_AS_OF, "source": "mock",
            })
        return result

    def daily_series(self, ticker: str) -> list[DailyBar]:
        seed = _hash(ticker)
        price = 20 + (seed % 48_000) / 100
        bars = []
        for index in range(MOCK_SERIES_DAYS):
            swing = ((seed + index * 17) % 101 - 50) / 1000
            price = max(1, price * (1 + swing))
            bars.append({
                "date": iso_ms(datetime(2025, 1, 1, tzinfo=UTC) + timedelta(days=index)),
                "close": _round2(price), "adjClose": _round2(price),
            })
        return bars


def _encode_uri_component(value: str) -> str:
    return url_quote(value, safe="-_.!~*'()")


def _iso(raw: str) -> str:
    moment = parse_date(raw)
    if moment is None:
        raise ValueError(f"invalid date {raw!r}")  # `new Date(x).toISOString()` throws a RangeError, and so the whole call fails
    return iso_ms(moment)


def _series_start() -> str:
    return (datetime.now(UTC) - timedelta(days=370)).date().isoformat()


def _bars(rows: Iterable[Any], adjusted: str) -> list[DailyBar]:
    """The rows that hold a date and both closes; `adjusted` is the provider's name for the adjusted one."""
    bars: list[DailyBar] = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("date"), str):
            continue
        close, adj = row.get("close"), row.get(adjusted)
        if is_number(close) and is_number(adj) and math.isfinite(close) and math.isfinite(adj):
            bars.append({"date": _iso(row["date"]), "close": close, "adjClose": adj})
    return bars


class _HttpProvider:
    """A failure is raised, so a caller can tell "the provider is down" from "nothing trades under that Ticker" and cache
    only the second. No retry loop: a quote is a best-effort read behind a cache, and retrying into a rate limit spends the
    budget the cache protects."""

    name: str
    auth_scheme: str

    def __init__(self, api_key: str, api_base: str, client: httpx.Client | None = None) -> None:
        if urlparse(api_base).scheme != "https":
            raise ValueError("MARKET_API_BASE must be an https endpoint")
        self.api_key = api_key
        self.api_base = api_base[:-1] if api_base.endswith("/") else api_base
        self.client = client  # None: one request through httpx's own, so a provider built per cache miss holds no pool

    def _send(self, url: str) -> httpx.Response:
        # The token goes in a header rather than the query string, so it stays out of request logs and redirect targets.
        get = self.client.get if self.client else httpx.get
        return get(url, headers={"Authorization": f"{self.auth_scheme} {self.api_key}"}, follow_redirects=False, timeout=REQUEST_TIMEOUT_S)

    def _json(self, res: httpx.Response, what: str) -> Any:
        if not res.is_success:
            raise RuntimeError(f"{self.name} {what} failed: {res.status_code}")
        return res.json()

    def _get(self, url: str, what: str) -> Any:
        return self._json(self._send(url), what)


class TiingoMarketProvider(_HttpProvider):
    """Tiingo's IEX quotes and daily prices."""

    name = "tiingo"
    auth_scheme = "Token"

    def quotes(self, tickers: list[str]) -> list[Quote | None]:
        rows = self._get(f"{self.api_base}/iex/?tickers={_encode_uri_component(','.join(tickers))}", f"quote for {','.join(tickers)}")
        quote_rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        by_ticker = {(row["ticker"].upper() if isinstance(row.get("ticker"), str) else None): row for row in quote_rows}
        result: list[Quote | None] = []
        for ticker in tickers:
            row = by_ticker.get(ticker.upper())
            if row is None and len(tickers) == 1 and len(quote_rows) == 1:
                row = quote_rows[0]
            price = None if row is None else (row["tngoLast"] if row.get("tngoLast") is not None else row.get("last"))
            if row is None or not is_number(price) or not math.isfinite(price) or price <= 0:
                result.append(None)
                continue
            previous_close = row["prevClose"] if is_number(row.get("prevClose")) else 0
            # Tiingo reports no change field, so it is subtracted here from *their* previous close, which already accounts
            # for splits and dividends. A close we had stored ourselves would not.
            change = price - previous_close if previous_close > 0 else 0
            timestamp = row.get("timestamp")
            result.append({
                "ticker": ticker, "price": price, "change": change,
                "changePercent": (change / previous_close) * 100 if previous_close > 0 else 0,
                "previousClose": previous_close,
                # Their timestamp, not now(): outside market hours this is the close, and a panel must say how stale it is.
                "asOf": _iso(timestamp) if isinstance(timestamp, str) and timestamp else iso_ms(datetime.now(UTC)),
                "source": "tiingo",
            })
        return result

    def daily_series(self, ticker: str) -> list[DailyBar]:
        url = f"{self.api_base}/tiingo/daily/{_encode_uri_component(ticker)}/prices?startDate={_series_start()}"
        rows = self._get(url, f"daily series for {ticker}")
        return _bars(rows if isinstance(rows, list) else [], "adjClose")


class EquiblesMarketProvider(_HttpProvider):
    """Equibles' end-of-day closes. The Free plan has no live quote, so a quote here is the latest close and its day's move."""

    name = "equibles"
    auth_scheme = "Bearer"

    def _rows(self, res: httpx.Response, what: str) -> list[dict[str, Any]]:
        body = self._json(res, what)
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise RuntimeError(f"equibles {what} failed: no data list")  # an empty list would be cached as "nothing trades here"
        return [row for row in body["data"] if isinstance(row, dict) and isinstance(row.get("date"), str)]

    def quotes(self, tickers: list[str]) -> list[Quote | None]:
        names = ",".join(tickers)
        rows = self._rows(self._send(f"{self.api_base}/prices/latest?tickers={_encode_uri_component(names)}"), f"quote for {names}")
        by_ticker = {row.get("ticker"): row for row in rows}
        result: list[Quote | None] = []
        for ticker in tickers:
            row = by_ticker.get(ticker.replace(".", "-"))  # a share class asked for as BRK.B is answered as BRK-B
            # Across a split they leave the previous close and the move out, and a move of 0 would be ours, not the market's.
            figures = [row.get(key) for key in ("close", "change", "changePercent", "previousClose")] if row else [None]
            if not all(is_number(figure) and math.isfinite(figure) for figure in figures) or row["close"] <= 0:
                result.append(None)
                continue
            result.append({
                "ticker": ticker, "price": row["close"], "change": row["change"], "changePercent": row["changePercent"],
                "previousClose": row["previousClose"],
                # They date a close by its day. New York has closed by 21:00 UTC all year, and it is still that day there.
                "asOf": _iso(f"{row['date']}T21:00:00Z"),
                "source": self.name,
            })
        return result

    def daily_series(self, ticker: str) -> list[DailyBar]:
        what = f"daily series for {ticker}"
        res = self._send(f"{self.api_base}/stocks/{_encode_uri_component(ticker)}/prices?startDate={_series_start()}&limit=500")
        if res.status_code == 404 and '"not_found"' in res.text:  # their code for an unknown Ticker; a wrong address has none
            return []
        return _bars(reversed(self._rows(res, what)), "adjustedClose")  # newest first on the wire; the indicators read oldest first
