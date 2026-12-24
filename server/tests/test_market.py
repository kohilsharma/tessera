"""The market seam against the reference (S01-16, #135). No database.

Every expected value comes from running the TS code (`cd backend && NODE_ENV=test npx tsx ../server/tests/ts/market_fixtures.ts`
writes `fixtures/ts_market.json`); nothing here is computed by the code under test. The Wilder RSI values are also published
outside this repo, so the indicator test can fail rather than merely agree with itself.
"""

import json
import math
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tessera.lib.cache import Cache
from tessera.lib.encoding import js_log, js_round, to_fixed2, to_precision2
from tessera.market.indicators import relative_strength_index, simple_moving_average, volatility
from tessera.market.market_read import validate_market_read
from tessera.market.provider import EquiblesMarketProvider, MockMarketProvider, TiingoMarketProvider, normalize_ticker
from tessera.market.service import create_market_provider, daily_series_result, quote_result, quotes_result

TS = json.loads((Path(__file__).parent / "fixtures" / "ts_market.json").read_text())


def settings(**fields):
    base = dict(
        market_provider="", market_api_key="", market_api_base="", market_quote_cache_ttl_seconds="",
        market_series_cache_ttl_seconds="", market_read_cache_ttl_seconds="",
    )
    return SimpleNamespace(**{**base, **fields})


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, ex=None):
        self.values[key], self.ttls[key] = value, ex

    def delete(self, key):
        self.values.pop(key, None)


# --- Mock provider: same floats and bytes as the reference ------------------------------------------------------------------

def test_the_mock_quotes_match_the_reference_exactly():
    got = MockMarketProvider().quotes(TS["tickers"])
    assert got == TS["quotes"]
    assert [q["source"] for q in got] == ["mock"] * len(TS["tickers"])


@pytest.mark.parametrize("ticker", TS["tickers"])
def test_the_mock_series_and_its_indicators_match_the_reference(ticker):
    bars = MockMarketProvider().daily_series(ticker)
    assert bars == TS["series"][ticker]
    assert len(bars) == 260 and bars[0]["date"] == "2025-01-01T00:00:00.000Z" and bars[-1]["date"] == "2025-09-17T00:00:00.000Z"
    closes = [bar["adjClose"] for bar in bars]
    expected = TS["indicators"][ticker]
    # Exact, not close: the Investor payload and the market-read cache key both carry these floats.
    assert (simple_moving_average(closes, 50), relative_strength_index(closes, 14), volatility(closes)) == (
        expected["sma50"], expected["rsi14"], expected["volatility"],
    )


# --- indicators --------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", TS["closeResults"])
def test_indicators_match_the_reference_on_hand_made_series(name):
    case = TS["closeResults"][name]
    closes = case["closes"]
    assert (simple_moving_average(closes, 3), simple_moving_average(closes, 50), relative_strength_index(closes, 14), volatility(closes)) == (
        case["sma3"], case["sma50"], case["rsi14"], case["volatility"],
    )


@pytest.mark.parametrize("row", TS["periods"], ids=lambda r: str(r["period"]))
def test_a_period_must_be_a_positive_whole_number(row):
    wilder = TS["closeResults"]["wilder33"]["closes"]
    assert (simple_moving_average([1, 2, 3, 4, 5, 6], row["period"]), relative_strength_index(wilder, row["period"])) == (row["sma"], row["rsi"])


def test_wilders_published_14_period_rsi_is_reproduced():
    wilder = TS["closeResults"]["wilder33"]["closes"]
    assert relative_strength_index(wilder[:15]) == pytest.approx(70.464, abs=1e-3)
    for offset, published in enumerate([70.464, 66.249, 66.483, 69.346, 66.294]):
        assert relative_strength_index(wilder[: 15 + offset]) == pytest.approx(published, abs=0.05)


def test_a_flat_series_is_neutral_and_rising_and_falling_series_are_the_extremes():
    assert relative_strength_index([50] * 20) == 50
    assert relative_strength_index(list(range(100, 120))) == 100
    assert relative_strength_index(list(range(100, 80, -1))) == 0
    assert volatility([10, 10, 10, 10, 10]) == 0
    assert volatility([100, 110, 100, 110, 100, 110, 100]) == pytest.approx(165.7411, abs=1e-3)


def test_a_hole_in_a_series_answers_none_rather_than_nan():
    holed = [10, 11, math.nan, 13, 14, 15]
    assert simple_moving_average(holed, 3) is None and volatility(holed) is None
    assert relative_strength_index([*holed, *[16] * 15], 14) is None
    assert simple_moving_average([], 1) is None and simple_moving_average([True, 2], True) is None


def test_js_log_is_v8s_math_log_bit_for_bit():
    for x, expected in TS["logs"]:
        assert js_log(x) == expected, x


# --- JavaScript built-ins the prompt and the cache key lean on ----------------------------------------------------------------

@pytest.mark.parametrize(("value", "expected"), TS["toFixed"])
def test_to_fixed_matches_javascript(value, expected):
    assert to_fixed2(value) == expected


def test_negative_zero_prints_without_a_sign_like_to_fixed():
    assert to_fixed2(-0.0) == "0.00"


@pytest.mark.parametrize(("value", "expected"), TS["toPrecision"])
def test_to_precision_matches_javascript(value, expected):
    assert to_precision2(value) == expected


@pytest.mark.parametrize(("value", "expected"), TS["round"])
def test_js_round_matches_math_round(value, expected):
    assert js_round(value) == expected


@pytest.mark.parametrize(("raw", "expected"), TS["normalizeTicker"])
def test_normalize_ticker_matches_the_reference(raw, expected):
    assert normalize_ticker(raw) == expected


# --- market read validation ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", TS["validation"])
def test_validate_market_read_matches_the_reference(name):
    case = TS["validation"][name]
    got = validate_market_read(case["raw"], {"A1": "article-1", "A2": "article-2"})
    assert got == case["result"]


# --- provider selection and the cache -----------------------------------------------------------------------------------------

def test_the_provider_is_chosen_from_env_and_never_silently_falls_back():
    assert isinstance(create_market_provider(settings()), MockMarketProvider)
    assert isinstance(create_market_provider(settings(market_provider=" MOCK ")), MockMarketProvider)
    assert isinstance(create_market_provider(settings(market_api_key="k", market_api_base="https://api.example.com")), TiingoMarketProvider)
    with pytest.raises(ValueError, match='MARKET_PROVIDER must be mock, tiingo or equibles; got "iex"'):
        create_market_provider(settings(market_provider="iex"))
    with pytest.raises(ValueError, match="MARKET_PROVIDER=tiingo needs MARKET_API_KEY"):
        create_market_provider(settings(market_provider="tiingo"))
    equibles_env = dict(market_provider="equibles", market_api_base="https://api.example.com/v1")
    assert isinstance(create_market_provider(settings(**equibles_env, market_api_key="k")), EquiblesMarketProvider)
    with pytest.raises(ValueError, match="MARKET_PROVIDER=equibles needs MARKET_API_KEY"):
        create_market_provider(settings(**equibles_env))
    with pytest.raises(ValueError, match="MARKET_API_BASE is required"):
        create_market_provider(settings(market_api_key="k"))
    with pytest.raises(ValueError, match="https"):
        create_market_provider(settings(market_api_key="k", market_api_base="http://api.example.com"))


def test_a_quote_is_cached_for_its_ttl_and_a_stored_no_quote_is_not_a_miss():
    redis = FakeRedis()
    cache, conf = Cache(redis), settings(market_quote_cache_ttl_seconds="90")
    status, value = quote_result(cache, conf, " nvda ")
    assert status == "ready" and value["ticker"] == "NVDA" and value["source"] == "mock"
    assert redis.ttls == {"tessera-server:quote:v1:mock:NVDA": 90}
    redis.values["tessera-server:quote:v1:mock:ZZZ"] = json.dumps({"quote": None})
    assert quote_result(cache, conf, "ZZZ") == ("empty", None)
    assert quote_result(cache, conf, "not a ticker") == ("empty", None)


def test_cached_json_of_the_wrong_shape_is_a_miss():
    redis = FakeRedis()
    for bad in ('{"quote": {"price": "1"}}', "{}", "[]", '"x"', '{"quote": []}', "not json"):
        redis.values["tessera-server:quote:v1:mock:AAPL"] = bad
        assert quote_result(Cache(redis), settings(), "AAPL")[0] == "ready"
    redis.values["tessera-server:market-series:v1:mock:AAPL"] = json.dumps({"series": "no"})
    assert daily_series_result(Cache(redis), settings(), "AAPL")[0] == "ready"


def test_a_provider_never_serves_what_another_one_cached(monkeypatch):
    # A series carries no `source`, so a chart the Mock drew would otherwise sit under a real quote until its TTL ran out.
    cache = Cache(FakeRedis())
    assert daily_series_result(cache, settings(), "AAPL")[0] == quote_result(cache, settings(), "AAPL")[0] == "ready"
    monkeypatch.setattr("tessera.market.service.create_market_provider", lambda _settings: Broken())
    real = settings(market_provider="equibles", market_api_key="k", market_api_base="https://api.example.com/v1")
    assert daily_series_result(cache, real, "AAPL") == quote_result(cache, real, "AAPL") == ("unavailable", None)


def test_a_cache_outage_goes_to_the_provider():
    class Down:
        def get(self, key):
            raise ConnectionError

        def set(self, key, value, ex=None):
            raise ConnectionError

    assert quote_result(Cache(Down()), settings(), "AAPL")[0] == "ready"
    assert quotes_result(Cache(None), settings(), ["aapl", "AAPL", "bad ticker", "msft"]).keys() == {"AAPL", "MSFT"}


class Broken:
    def quotes(self, tickers):
        raise RuntimeError("down")

    def daily_series(self, ticker):
        raise RuntimeError("down")


def test_an_outage_is_unavailable_and_is_never_stored(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr("tessera.market.service.create_market_provider", lambda _settings: Broken())
    cache = Cache(redis)
    assert quote_result(cache, settings(), "AAPL") == ("unavailable", None)
    assert daily_series_result(cache, settings(), "AAPL") == ("unavailable", None)
    assert quotes_result(cache, settings(), ["AAPL", "MSFT"]) == {"AAPL": ("unavailable", None), "MSFT": ("unavailable", None)}
    assert redis.values == {}


# --- Tiingo ---------------------------------------------------------------------------------------------------------------------

def tiingo(handler):
    return TiingoMarketProvider("secret", "https://api.example.com/", httpx.Client(transport=httpx.MockTransport(handler)))


def test_tiingo_quotes_use_their_previous_close_and_timestamp():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[
            {"ticker": "aapl", "tngoLast": 110.0, "last": 1, "prevClose": 100.0, "timestamp": "2026-01-02T20:00:00+00:00"},
            {"ticker": "MSFT", "tngoLast": None, "last": 50.5, "prevClose": None, "timestamp": "2026-01-02T20:00:00.123456Z"},
            {"ticker": "BAD", "tngoLast": 0},
        ])

    got = tiingo(handler).quotes(["AAPL", "MSFT", "BAD", "GONE"])
    assert str(seen[0].url) == "https://api.example.com/iex/?tickers=AAPL%2CMSFT%2CBAD%2CGONE"
    assert seen[0].headers["authorization"] == "Token secret" and "secret" not in str(seen[0].url)
    assert got[0] == {"ticker": "AAPL", "price": 110.0, "change": 10.0, "changePercent": 10.0, "previousClose": 100.0,
                      "asOf": "2026-01-02T20:00:00.000Z", "source": "tiingo"}
    assert got[1] == {"ticker": "MSFT", "price": 50.5, "change": 0, "changePercent": 0, "previousClose": 0,
                      "asOf": "2026-01-02T20:00:00.123Z", "source": "tiingo"}
    assert got[2:] == [None, None]


def test_a_single_ticker_takes_the_only_row_even_under_another_symbol():
    row = {"ticker": "GOOG", "tngoLast": 10, "prevClose": 8, "timestamp": "2026-01-02T20:00:00Z"}
    assert tiingo(lambda r: httpx.Response(200, json=[row])).quotes(["GOOGL"])[0]["price"] == 10
    assert tiingo(lambda r: httpx.Response(200, json=[row])).quotes(["GOOGL", "MSFT"]) == [None, None]
    assert tiingo(lambda r: httpx.Response(200, json={"not": "a list"})).quotes(["AAPL"]) == [None]


@pytest.mark.parametrize("response", [httpx.Response(500), httpx.Response(302, headers={"location": "https://evil.example"}), httpx.Response(404)])
def test_a_failed_request_raises_so_the_caller_can_tell_down_from_empty(response):
    with pytest.raises(RuntimeError, match="tiingo"):
        tiingo(lambda r: response).quotes(["AAPL"])
    with pytest.raises(RuntimeError, match="tiingo daily series for AAPL failed"):
        tiingo(lambda r: response).daily_series("AAPL")


def test_an_unparseable_timestamp_fails_the_whole_call_as_to_iso_string_does():
    row = {"ticker": "AAPL", "tngoLast": 10, "timestamp": "not a date"}
    with pytest.raises(ValueError):
        tiingo(lambda r: httpx.Response(200, json=[row])).quotes(["AAPL"])


def test_tiingo_daily_bars_drop_rows_missing_a_number_and_keep_the_rest():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json=[
            {"date": "2026-01-02T00:00:00.000Z", "close": 10, "adjClose": 9.5},
            {"date": "2026-01-03T00:00:00.000Z", "close": None, "adjClose": 9.5},
            {"date": 5, "close": 1, "adjClose": 1},
            {"close": 1, "adjClose": 1},
        ])

    assert tiingo(handler).daily_series("BRK.B") == [{"date": "2026-01-02T00:00:00.000Z", "close": 10, "adjClose": 9.5}]
    assert seen[0].startswith("https://api.example.com/tiingo/daily/BRK.B/prices?startDate=")


# --- Equibles: response shapes from https://equibles.com/docs/api/endpoints/prices and /docs/api/errors -----------------------------

def equibles(handler):
    return EquiblesMarketProvider("secret", "https://api.example.com/v1/", httpx.Client(transport=httpx.MockTransport(handler)))


def test_equibles_quotes_are_the_latest_close_in_one_request():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, text=json.dumps({"data": [
            {"ticker": "BRK-B", "currency": "USD", "date": "2026-08-07", "close": 500.0, "adjustedClose": 500.0,
             "previousClose": 510.0, "change": -10.0, "changePercent": -1.9608},
            {"ticker": "SPLIT", "currency": "USD", "date": "2026-08-07", "close": 50.0, "adjustedClose": 50.0},
            {"ticker": "NVDA", "currency": "USD", "date": "2026-08-07", "close": 223.96, "adjustedClose": 223.96,
             "previousClose": 218.99, "change": 4.97, "changePercent": 2.2695},
            {"ticker": "BAD", "date": "2026-08-07", "close": None},
            {"ticker": "HUGE", "date": "2026-08-07", "close": float("inf"), "previousClose": 1, "change": 1, "changePercent": 1},
        ], "notFound": ["GONE"]}))

    got = equibles(handler).quotes(["NVDA", "BRK.B", "SPLIT", "BAD", "HUGE", "GONE"])
    assert [str(request.url) for request in seen] == ["https://api.example.com/v1/prices/latest?tickers=NVDA%2CBRK.B%2CSPLIT%2CBAD%2CHUGE%2CGONE"]
    assert seen[0].headers["authorization"] == "Bearer secret" and "secret" not in str(seen[0].url)
    assert got[0] == {"ticker": "NVDA", "price": 223.96, "change": 4.97, "changePercent": 2.2695, "previousClose": 218.99,
                      "asOf": "2026-08-07T21:00:00.000Z", "source": "equibles"}
    assert got[1]["ticker"] == "BRK.B" and got[1]["change"] == -10.0
    # They leave the day's move out across a split: no quote that day, instead of a flat one nobody reported.
    assert got[2:] == [None, None, None, None]


def test_equibles_daily_bars_come_back_oldest_first_as_the_indicators_read_them():
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json={"ticker": "NVDA", "data": [
            {"date": "2026-12-14", "close": 123.62, "adjustedClose": 123.5},
            {"date": "2026-12-12", "close": 1, "adjustedClose": None},
            {"date": "2026-12-11", "close": 127.53, "adjustedClose": 127.4},
        ]})

    assert equibles(handler).daily_series("NVDA") == [
        {"date": "2026-12-11T00:00:00.000Z", "close": 127.53, "adjClose": 127.4},
        {"date": "2026-12-14T00:00:00.000Z", "close": 123.62, "adjClose": 123.5},
    ]
    assert seen[0].path == "/v1/stocks/NVDA/prices"
    assert seen[0].params["limit"] == "500"  # their default of 260 can cut the year short


def test_an_unknown_equibles_ticker_is_an_answer_and_every_other_failure_is_not():
    unknown = {"error": {"code": "not_found", "message": "Stock not found.", "status": 404}}
    assert equibles(lambda r: httpx.Response(404, json=unknown)).daily_series("ZZZ") == []
    for response in (
        httpx.Response(429, json={"error": {"code": "rate_limited"}}), httpx.Response(401), httpx.Response(503),
        httpx.Response(404, text="<html>"), httpx.Response(302, headers={"location": "https://evil.example"}), httpx.Response(200, json=[]),
    ):
        with pytest.raises(RuntimeError, match="equibles"):
            equibles(lambda r, response=response: response).daily_series("AAPL")
        with pytest.raises(RuntimeError, match="equibles"):
            equibles(lambda r, response=response: response).quotes(["AAPL"])
