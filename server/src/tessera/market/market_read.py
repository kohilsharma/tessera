"""Port of `backend/src/market/marketRead.ts` (#90): one concise paragraph about a Story for an Investor, written from its
accepted reporting and its Ticker indicators, and validated like any other generated claim.

The outcome is the read, or the rule that refused it, or a stated absence. All three are answers the Investor surface can
render; none is a fault. A refusal is never cached: it must not become the stored answer.
"""

import hashlib
import re
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tessera.db.models import Article, Publisher
from tessera.generation.evidence import evidence_content_hash, evidence_from_articles, freeze_evidence_with
from tessera.generation.validate import _normalise_citation, has_prohibited_investor_language
from tessera.lib.cache import Cache, ttl_from_env
from tessera.lib.encoding import dumps, iso_ms, utf8, utf16_prefix
from tessera.lib.list_query import JS_WHITESPACE, is_uuid, parse_date
from tessera.lib.model_json import parse_model_object
from tessera.lib.story_membership import accepted_membership
from tessera.market.provider import js_round
from tessera.market.story_market import load_story_market
from tessera.synthesis import SynthesisIdentity, SynthesisProvider, SynthesisRequest

# Shorter than the frozen row's excerpt: the prompt carries indicators beside reporting.
MARKET_READ_EXCERPT_CHARS = 900
MARKET_READ_ARTICLES = 8
DEFAULT_CACHE_TTL_SECONDS = 3_600
_CAUSAL = re.compile(r"\b(?:caused|causes|led to|drives|drove|because of|due to)\b", re.ASCII | re.IGNORECASE)


def to_fixed2(value: float) -> str:
    """`Number.prototype.toFixed(2)`: the exact decimal value, ties going away from zero (`format` rounds ties to even)."""
    return str(Decimal(0 if value == 0 else value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def to_precision2(value: float) -> float:
    """`Number(value.toPrecision(2))`: two significant digits, exact ties going up."""
    exact = Decimal(value)
    return float(exact.quantize(Decimal(1).scaleb(exact.adjusted() - 1), rounding=ROUND_HALF_UP)) if value else 0.0


def validate_market_read(raw: str, evidence: dict[str, str]) -> dict[str, Any]:
    """`{"ok": True, read, citations}` or `{"ok": False, code}`. `evidence` maps evidence ids to Article ids."""
    parsed = parse_model_object(raw)
    if parsed is None:
        return {"ok": False, "code": "unparseable_output"}
    read, citations = parsed.get("read"), parsed.get("citations")
    if not isinstance(read, str) or not read.strip(JS_WHITESPACE):
        return {"ok": False, "code": "schema_violation"}
    if not isinstance(citations, list) or any(not isinstance(i, str) for i in citations):
        return {"ok": False, "code": "schema_violation"}
    unique = [i for i in dict.fromkeys(_normalise_citation(i) for i in citations) if i]
    if not unique:
        return {"ok": False, "code": "claim_without_citation"}
    if any(i not in evidence for i in unique):
        return {"ok": False, "code": "unknown_evidence_id"}
    read = read.strip(JS_WHITESPACE)
    if has_prohibited_investor_language(read) or _CAUSAL.search(read):
        return {"ok": False, "code": "prohibited_investor_language"}
    return {"ok": True, "read": read, "citations": unique}


def prompt_for(reporting: list[dict[str, Any]], markets: list[dict[str, Any]]) -> str:
    def stat(value: float | None, suffix: str = "") -> str:
        return "unavailable" if value is None else f"{to_fixed2(value)}{suffix}"

    return "\n".join([
        "Write one concise market read about this Story for an Investor.",
        "Describe what the reporting says and what the indicators show.",
        "Do not claim that the reporting caused a price move, and do not give advice, recommendations or price targets.",
        'Answer with JSON only: {"read": string, "citations": array of evidence ids}.',
        "Citations must refer to the reporting ids below.",
        "",
        "REPORTING",
        *(f'[{r["evidenceId"]}] {r["publisherName"]} — "{r["title"]}"\n{r["excerpt"]}' for r in reporting),
        "",
        "INDICATORS",
        *(
            f'{m["canonicalName"]} ({m["ticker"]}): price {to_fixed2(m["price"])}, '
            f'day change {to_fixed2(m["change"])} ({to_fixed2(m["changePercent"])}%), '
            f'SMA-50 {stat(m["sma50"])}, RSI-14 {stat(m["rsi14"])}, annualized volatility {stat(m["volatility"], "%")}'
            for m in markets
        ),
    ])


def _bucketed(market: dict[str, Any]) -> dict[str, Any]:
    return {
        "ticker": market["ticker"], "canonicalName": market["canonicalName"],
        "changePercent": js_round(market["changePercent"] / 0.5) * 0.5,
        "rsi14": None if market["rsi14"] is None else js_round(market["rsi14"] / 5) * 5,
        "volatility": None if market["volatility"] is None else to_precision2(market["volatility"]),
    }


def hash_input(story_id: str, reporting: list[dict[str, Any]], markets: list[dict[str, Any]], evidence_hash: str, provider: str, model: str) -> str:
    """Quotes refresh every 60 seconds, so hashing the raw figures changed the key about once a minute and every reader paid
    for a fresh model call. A paragraph about what the reporting and the indicators show does not change when a price moves
    0.2 percent, so price and day change (which moves with price) are dropped and the indicators are bucketed to the resolution
    a paragraph can tell apart. The prompt still describes the real numbers. The reporting half stays unbucketed: new
    reporting genuinely invalidates a read."""
    payload = {
        "input": {"storyId": story_id, "reporting": reporting, "markets": [_bucketed(m) for m in markets]},
        "evidenceHash": evidence_hash, "provider": provider, "model": model,
    }
    return hashlib.sha256(utf8(dumps(payload))).hexdigest()


def _is_cached(value: Any, reporting: list[dict[str, Any]]) -> bool:
    if (
        not isinstance(value, dict) or not isinstance(value.get("evidenceSetId"), str) or not is_uuid(value["evidenceSetId"])
        or not isinstance(value.get("generatedAt"), str) or parse_date(value["generatedAt"]) is None
        or not isinstance(value.get("provider"), str) or not isinstance(value.get("model"), str)
        or not isinstance(value.get("citationDetails"), list)
    ):
        return False
    by_id = {row["evidenceId"]: row["articleId"] for row in reporting}
    validation = validate_market_read(dumps(value), by_id)
    if not validation["ok"] or value["citations"] != validation["citations"] or len(value["citationDetails"]) != len(validation["citations"]):
        return False
    for evidence_id in validation["citations"]:
        row = next(row for row in reporting if row["evidenceId"] == evidence_id)
        detail = next((d for d in value["citationDetails"] if isinstance(d, dict) and d.get("evidenceId") == evidence_id), None)
        if detail is None or not (
            detail.get("articleId") == row["articleId"] and detail.get("title") == row["title"]
            and detail.get("publisherName") == row["publisherName"] and detail.get("publishedAt") == iso_ms(row["publishedAt"])
        ):
            return False
    return True


def generate_market_read(
    session: Session, cache: Cache, settings, synthesis: Callable[[], tuple[SynthesisProvider, SynthesisIdentity]], story_id: str
) -> dict[str, Any]:
    """`{"unavailable": ...}`, `{"refused": code}` or the read. `story_id` is the Story's canonical (lowercase) id."""
    market = load_story_market(session, cache, settings, story_id)
    if not market["market"]:
        return {"unavailable": "market_data"}
    rows = session.execute(
        select(Article, Publisher).join(Publisher, Publisher.id == Article.publisherId)
        .where(Article.storyId == story_id, accepted_membership(Article))
        .order_by(Article.publishedAt.asc(), Article.id.asc()).limit(MARKET_READ_ARTICLES)
    ).all()
    if not rows:
        return {"unavailable": "reporting"}
    selected = evidence_from_articles([(a, p) for a, p in rows], "centroid_rank")
    reporting = [
        {
            "evidenceId": r.evidence_id, "articleId": r.article_id, "publisherName": r.publisher_name, "title": r.title,
            "excerpt": utf16_prefix(r.analysis_text, MARKET_READ_EXCERPT_CHARS), "publishedAt": r.published_at,
        }
        for r in selected
    ]
    markets = [
        {
            "ticker": panel["entity"]["ticker"], "canonicalName": panel["entity"]["canonicalName"], "price": panel["quote"]["price"],
            "change": panel["quote"]["change"], "changePercent": panel["quote"]["changePercent"], **panel["indicators"],
        }
        for panel in market["market"]
    ]
    provider, identity = synthesis()  # after the two "unavailable" answers, as the reference reads the identity
    content_hash = hash_input(story_id, reporting, markets, evidence_content_hash(selected), identity.provider, identity.model)
    key = f"market-read:v2:{content_hash}"
    cached = cache.get(key)
    if _is_cached(cached, reporting):
        return {**cached, "contentHash": content_hash}

    # Frozen before the model is asked, in its own transaction: a set is whole or absent, and a read that cites it can always
    # be traced back to what the model saw.
    evidence_set = freeze_evidence_with(session, story_id, selected)
    session.commit()
    raw = provider.complete(SynthesisRequest(
        task="market_read", system="You write evidence-grounded market intelligence without financial advice.",
        prompt=prompt_for(reporting, markets), json=True, max_tokens=settings.market_read_max_tokens,
    ))
    validation = validate_market_read(raw, {row["evidenceId"]: row["articleId"] for row in reporting})
    if not validation["ok"]:
        return {"refused": validation["code"]}
    # The reference spreads the whole validation, so `ok: true` rides along into the response and the cache.
    result = {
        **validation, "contentHash": content_hash, "provider": identity.provider, "model": identity.model,
        "generatedAt": iso_ms(datetime.now(UTC)), "evidenceSetId": str(evidence_set.id),
        "citationDetails": [
            {"evidenceId": r["evidenceId"], "articleId": r["articleId"], "title": r["title"], "publisherName": r["publisherName"], "publishedAt": iso_ms(r["publishedAt"])}
            for r in reporting if r["evidenceId"] in validation["citations"]
        ],
    }
    cache.set(key, result, ttl_from_env(settings.market_read_cache_ttl_seconds, DEFAULT_CACHE_TTL_SECONDS))
    return result

