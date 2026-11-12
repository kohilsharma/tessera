"""Port of `runConnector` in `backend/src/ingestion/runConnector.ts`: one connector, one run, one IngestionRun row.

Everything below `run_connector` (fetching, parsing, canonical URLs, duplicate matching, enrichment, counters) is internal and
has no seam of its own; the injected fetchers are what let it be tested against committed feeds with no network. RSS,
Readability extraction (S01-19) and the GDELT GKG and DOC connectors (S01-20) are ported here.

CONTEXT.md "Enrichment": a same-URL sighting that persists any new contribution (stronger text, GKG tone, GKG's authoritative
source Publisher, annotations nobody held) is Enrichment; one that adds nothing is a Duplicate. An Article's text mode only
ever moves up the ladder (ADR-0024), so a later, weaker sighting never degrades text already held.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import column, table, text
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from tessera.db.models import IngestionRun
from tessera.generation.comparable import invalidate_comparable_stories_cache
from tessera.generation.evidence import truncate_ms
from tessera.ingestion.canonical_url import canonicalize_url, normalize_title, parse_url, publisher_domain
from tessera.ingestion.doc import DOC_MAX_RECORDS, doc_request_url, parse_doc_art_list
from tessera.ingestion.fetch import http_fetch_bytes, http_fetch_doc_text, http_fetch_page, http_fetch_text
from tessera.ingestion.gkg import (
    MAX_CATCH_UP_WINDOWS, gkg_window_url, is_gkg_window_stamp, parse_gkg_csv, plan_gkg_catch_up, read_gkg_archive, resolve_gkg_window_url,
)
from tessera.ingestion.readability import ensure_installed, extract_article_text
from tessera.ingestion.rss import parse_rss_feed
from tessera.lib.cache import Cache
from tessera.lib.encoding import iso_ms, utf16_len, without_lone_surrogates
from tessera.lib.public_views import may_serve_text
from tessera.lib.publisher_leaning import leaning_for
from tessera.lib.story_membership import PENDING_ASSIGNMENT

log = logging.getLogger("tessera.ingestion")

TEXT_MODE_RANK = {"metadata_only": 0, "feed_excerpt": 1, "api_content": 2, "licensed_full_text": 3}  # manual_fixture is outside the ladder
TERMS_CLASSES = ("open_metadata", "syndicated_excerpt", "internal_only", "licensed")
# Pages fetched per extraction run. The tick is every 15 minutes, so this is a ceiling of ~1900 pages a day.
MAX_EXTRACTION_ATTEMPTS = 20
# Enough reasons to diagnose a broken feed, not enough to turn errorSummary into a log file. Distinct.
MAX_REPORTED_ITEM_FAILURES = 5

# A candidate's Publisher must let Tessera store the body (every class does since ADR-0032) and raising the rung must not cost
# the Article a serving right it already has: `syndicated_excerpt` clears the feed excerpt and nothing stronger, so it is out.
EXTRACTABLE_TERMS_CLASSES = [
    c for c in TERMS_CLASSES if not may_serve_text(c, "feed_excerpt") or may_serve_text(c, "api_content")
]
# The connector half of the candidate rule, named once (the live smoke picks feeds by it). `= false`, not `IS FALSE`: a NULL feed fails both.
EXTRACTION_FEED_RULE = {"kind": "rss", "feedProvidesFullText": False}

ItemOutcome = Literal["inserted", "enriched", "duplicate", "rejectedByPolicy", "failed"]

_GKG_ANNOTATIONS = table(
    "gkg_annotations", column("articleId"), column("kind"), column("surfaceName"), column("charOffset"),
    # A non-location annotation has no detail: SQL NULL, as TypeORM writes it, not the JSON `null` SQLAlchemy writes by default.
    column("locationDetail", JSONB(none_as_null=True)),
)


def is_stronger_text_mode(candidate: str, held: str) -> bool:
    return candidate in TEXT_MODE_RANK and held in TEXT_MODE_RANK and TEXT_MODE_RANK[candidate] > TEXT_MODE_RANK[held]


@dataclass
class ConnectorRow:
    id: uuid.UUID
    name: str
    kind: str
    endpoint: str
    feedProvidesFullText: bool | None
    enabled: bool


@dataclass
class RunConnectorDeps:
    fetch_text: Callable[[str], str] = http_fetch_text
    fetch_page: Callable[[str], str] = http_fetch_page
    fetch_bytes: Callable[[str], bytes] = http_fetch_bytes
    # Separate from `fetch_text` because the DOC API demands a different caller identity and its own pacing.
    fetch_doc: Callable[[str], str] = http_fetch_doc_text
    # Returns a cache whose `comparable-stories` key a completed run invalidates; None skips it (a test without Redis).
    cache: Cache | None = None


@dataclass
class DiscoveredItem:
    """What every connector reduces to before anything touches the database: one document, already on the rung it can claim."""

    title: str | None
    link: str | None  # not yet canonicalized: that happens in one place, on the way in
    published_at: datetime | None
    text: str | None
    mode: str
    tone: float | None = None
    # GKG names the Publisher independently of the document host. `expects_source_domain` is True for a source that promises
    # the field (GKG); then None means it supplied no usable value. RSS derives the Publisher from the canonical URL.
    source_domain: str | None = None
    expects_source_domain: bool = False
    annotations: list[dict[str, Any]] | None = None
    publisher_name: str | None = None
    failure: str | None = None  # decided during discovery: the item is counted failed with this reason


@dataclass
class Discovery:
    items: list[DiscoveredItem]
    cursor: str | None
    notes: list[str] = field(default_factory=list)


class ItemFailure(Exception):
    """Something about one item makes it unstorable. An expected outcome of untrusted input: it fails the item, not the run."""


def _now() -> datetime:
    return truncate_ms(datetime.now(UTC))


def _db(value: str | None) -> str | None:
    return None if value is None else without_lone_surrogates(value)


# --- publishers, duplicates, enrichment -------------------------------------------------------------------------------------

def resolve_publisher(session: Session, domain: str, name: str) -> dict[str, Any]:
    """Auto-created on first sighting, keyed on the unique domain; insert-or-ignore then read back, because an upsert would
    overwrite the name of a Publisher someone had already curated. A new one takes the column's `licensed` default (ADR-0032)
    and whatever AllSides published about it (`leaning_for` is the only writer; unrated is the common case)."""
    rating = leaning_for(domain) or {}
    session.execute(
        text('INSERT INTO "publishers" ("domain", "name", "leaning", "leaningSource") VALUES (:domain, :name, :leaning, :source) ON CONFLICT DO NOTHING'),
        {"domain": domain, "name": _db(name), "leaning": rating.get("leaning"), "source": rating.get("leaningSource")},
    )
    publisher = dict(session.execute(text('SELECT * FROM "publishers" WHERE "domain" = :domain'), {"domain": domain}).mappings().one())
    # A name that is still just the domain is what GKG leaves behind, so the first source offering a real one replaces it.
    if publisher["name"] == domain and name != domain:
        session.execute(text('UPDATE "publishers" SET "name" = :name WHERE "id" = :id AND "name" = :domain'), {"name": _db(name), "id": publisher["id"], "domain": domain})
        publisher["name"] = name
    return publisher


def find_duplicate_id(session: Session, domain: str, title: str, published_at: datetime) -> uuid.UUID | None:
    """CONTEXT.md "Duplicate": the same reporting at a *different* canonical URL, matched on normalized title + Publisher + date.
    Half-open on the day, since `timestamptz` carries microseconds. The suffix relation lets an authoritative GKG apex match an
    RSS document host beneath it."""
    start = datetime(published_at.year, published_at.month, published_at.day, tzinfo=UTC)
    rows = session.execute(
        text("""SELECT a."id", a."title" FROM "articles" a JOIN "publishers" p ON p."id" = a."publisherId"
                WHERE (p."domain" = :domain OR p."domain" LIKE :child OR :domain LIKE ('%.' || p."domain"))
                  AND a."publishedAt" >= :start AND a."publishedAt" < :next"""),
        {"domain": domain, "child": f"%.{domain}", "start": start, "next": start + timedelta(days=1)},
    ).all()
    normalized = normalize_title(title)
    return next((row.id for row in rows if normalize_title(row.title) == normalized), None)


def record_enrichment(session: Session, run_id: uuid.UUID, article_id: uuid.UUID) -> None:
    """The run-scoped attribution an enrichment writes, at the same moment the `enriched` counter moves, so the count and the
    drill-down list cannot disagree."""
    session.execute(
        text('INSERT INTO "ingestion_run_enrichments" ("runId", "articleId") VALUES (:run, :article) ON CONFLICT DO NOTHING'),
        {"run": run_id, "article": article_id},
    )


def stage_annotations(session: Session, article_id: uuid.UUID, annotations: list[dict[str, Any]] | None) -> int:
    """Idempotent: the unique occurrence index makes re-reading a window insert nothing. Returns how many were new, which is
    what distinguishes an Enrichment from a Duplicate."""
    if not annotations:
        return 0
    rows = [{"articleId": article_id, **annotation} for annotation in annotations]
    staged = session.execute(pg_insert(_GKG_ANNOTATIONS).values(rows).on_conflict_do_nothing().returning(_GKG_ANNOTATIONS.c.articleId))
    return len(staged.all())


HELD_COLUMNS = 'SELECT "id", "publisherId", "analysisTextMode", "discoveredByConnectorId" FROM "articles"'


def _held(session: Session, where: str, **params: Any) -> dict[str, Any] | None:
    row = session.execute(text(f"{HELD_COLUMNS} WHERE {where}"), params).mappings().first()
    return None if row is None else dict(row)


def reconcile_with_held(
    session: Session, held: dict[str, Any], connector_id: uuid.UUID, body: str | None, mode: str, tone: float | None,
    source_publisher_id: uuid.UUID | None, publisher_name: str | None, run_id: uuid.UUID,
) -> ItemOutcome:
    """A same-URL sighting enriches when it persists any new contribution. `body` is None for a `metadata_only` sighting, and
    since that rung is the weakest it can never clear the loop's condition, so the text update only ever writes text that exists."""
    held_publisher = session.execute(text('SELECT * FROM "publishers" WHERE "id" = :id'), {"id": held["publisherId"]}).mappings().one()
    source_publisher = None
    if source_publisher_id is not None:
        source_publisher = session.execute(text('SELECT * FROM "publishers" WHERE "id" = :id'), {"id": source_publisher_id}).mappings().one()
    tone_updated = False
    if tone is not None:
        tone_updated = session.execute(text('UPDATE "articles" SET "tone" = :tone WHERE "id" = :id AND "tone" IS NULL'), {"tone": tone, "id": held["id"]}).rowcount == 1

    publisher_updated = False
    if source_publisher is not None and source_publisher["id"] != held["publisherId"]:
        # Storage is no longer the class's to refuse (ADR-0032), so repointing an Article at the authoritative source Publisher
        # turns on one question: whether it would newly expose text the current Publisher has not cleared. A correction to
        # provenance must not be a serving decision taken sideways.
        raises_serving_rights = (
            held["analysisTextMode"] != "metadata_only"
            and may_serve_text(source_publisher["termsClass"], held["analysisTextMode"])
            and not may_serve_text(held_publisher["termsClass"], held["analysisTextMode"])
        )
        if not raises_serving_rights:
            # Match identity and mode so a concurrent text enrichment or Publisher correction cannot invalidate the decision.
            publisher_updated = session.execute(
                text('UPDATE "articles" SET "publisherId" = :new WHERE "id" = :id AND "publisherId" = :old AND "analysisTextMode" = :mode'),
                {"new": source_publisher["id"], "id": held["id"], "old": held["publisherId"], "mode": held["analysisTextMode"]},
            ).rowcount == 1

    def improve_publisher_name(publisher_id: uuid.UUID) -> bool:
        if not publisher_name:
            return False
        return session.execute(
            text('UPDATE "publishers" SET "name" = :name WHERE "id" = :id AND "name" = "domain" AND "name" <> :name'),
            {"name": _db(publisher_name), "id": publisher_id},
        ).rowcount == 1

    current = {**held, "publisherId": source_publisher["id"]} if publisher_updated and source_publisher is not None else held
    while is_stronger_text_mode(mode, current["analysisTextMode"]):
        # Compare-and-set the rung and Publisher: concurrent sightings may hold different dedupe locks, so only the
        # transaction that still sees this exact state may count the transition as enrichment.
        moved = session.execute(
            text("""UPDATE "articles" SET "analysisText" = :body, "analysisTextMode" = :mode, "discoveredByConnectorId" = :by
                     WHERE "id" = :id AND "analysisTextMode" = :held_mode AND "publisherId" = :publisher"""),
            {"body": _db(body), "mode": mode, "by": current["discoveredByConnectorId"] or connector_id, "id": current["id"],
             "held_mode": current["analysisTextMode"], "publisher": current["publisherId"]},
        ).rowcount == 1
        if moved:
            # The vector and any pending proposal were both judgements about the text this update replaced. Clear them together
            # before an Admin can accept a score for reporting Tessera no longer holds.
            session.execute(
                text("""UPDATE "articles"
                         SET "embedding" = NULL,
                             "storyId" = CASE WHEN "storyAssignmentStatus" = :pending THEN NULL ELSE "storyId" END,
                             "storyAssignmentStatus" = CASE WHEN "storyAssignmentStatus" = :pending THEN NULL ELSE "storyAssignmentStatus" END,
                             "storyAssignmentScore" = CASE WHEN "storyAssignmentStatus" = :pending THEN NULL ELSE "storyAssignmentScore" END
                       WHERE "id" = :id"""),
                {"id": current["id"], "pending": PENDING_ASSIGNMENT},
            )
            improve_publisher_name(current["publisherId"])
            record_enrichment(session, run_id, current["id"])
            return "enriched"
        reloaded = _held(session, '"id" = :id', id=current["id"])
        if reloaded is None:
            raise RuntimeError(f"Article {current['id']} disappeared during enrichment")
        current = reloaded
    name_updated = improve_publisher_name(current["publisherId"])
    outcome: ItemOutcome = "enriched" if tone_updated or publisher_updated or name_updated else "duplicate"
    if outcome == "enriched":
        record_enrichment(session, run_id, current["id"])
    return outcome


def reconcile_and_stage(
    session: Session, existing: dict[str, Any], item: DiscoveredItem, connector_id: uuid.UUID, body: str | None,
    source_publisher_id: uuid.UUID | None, run_id: uuid.UUID,
) -> ItemOutcome:
    """Both same-URL paths (the Article already held, and the one that won a race with our own insert) reconcile and then stage
    annotations against the row that survived."""
    outcome = reconcile_with_held(
        session, existing, connector_id, body, item.mode, item.tone, source_publisher_id, item.publisher_name, run_id,
    )
    # An item declined on rights grounds must leave no derived rows behind. Nothing declines one today (ADR-0032).
    if outcome == "rejectedByPolicy":
        return outcome
    staged = stage_annotations(session, existing["id"], item.annotations)
    # A sighting that staged occurrences nobody held contributed something, so it is an Enrichment even with nothing else to add.
    if outcome == "duplicate" and staged > 0:
        record_enrichment(session, run_id, existing["id"])
    return "enriched" if outcome == "duplicate" and staged > 0 else outcome


def ingest_item(engine: Engine, item: DiscoveredItem, connector: ConnectorRow, run_id: uuid.UUID) -> ItemOutcome:
    """One item, start to finish. Raises ItemFailure for anything about the item that makes it unstorable: a feed is untrusted
    input, so a missing link, an unparseable date or an item with no title fails the item and not the run."""
    if item.failure:  # discovery already knows this one cannot be stored, and says why
        raise ItemFailure(item.failure)
    title = item.title
    if not title:
        raise ItemFailure("item has no title")
    if not item.link:
        raise ItemFailure("item has no link")
    url = canonicalize_url(item.link)
    if not url:
        raise ItemFailure(f"item link is not an absolute http(s) URL: {item.link}")
    published_at = item.published_at
    if published_at is None:
        raise ItemFailure(f"item has no parseable date: {title}")
    body = item.text
    # Only `metadata_only` may hold no text (ADR-0024). Any other rung with none is a source that promised text and did not
    # deliver it: a failed item, not a row that quietly claims a rung it cannot support.
    if body is None and item.mode != "metadata_only":
        raise ItemFailure(f"item has no analysable text: {title}")

    source_url = None
    if item.expects_source_domain and item.source_domain is None:
        raise ItemFailure(f"item has no parseable source domain: {title}")
    if item.expects_source_domain:
        source_url = parse_url(f"https://{item.source_domain}")
        if (
            source_url is None or source_url.username or source_url.password or source_url.port
            or source_url.pathname != "/" or source_url.search or source_url.hash or "." not in source_url.hostname
        ):
            raise ItemFailure(f"item has no parseable source domain: {title}")
    document_domain = publisher_domain(url)
    source_domain = publisher_domain(source_url.href) if source_url else None
    if source_domain and document_domain != source_domain and not document_domain.endswith(f".{source_domain}"):
        raise ItemFailure(f"item source domain {source_domain} is unrelated to document host {document_domain}: {title}")
    domain = source_domain or document_domain
    # shortcut: one lock per normalized title and day across all Publishers (as in the reference), so apex/subdomain aliases share it; shard by Publisher if lock contention ever shows.
    dedupe_key = f"{iso_ms(published_at)[:10]}\n{normalize_title(title)}"
    title_db, body_db = _db(title), _db(body)

    with Session(engine) as session, session.begin():
        # The issue-defined duplicate identity has no stored normalized-title column, so a transaction-scoped lock makes its
        # check+insert atomic without adding schema solely for one write path.
        session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": dedupe_key})
        held = _held(session, '"url" = :url', url=url)
        if held:
            source = resolve_publisher(session, source_domain, item.publisher_name or source_domain) if source_domain else None
            return reconcile_and_stage(session, held, item, connector.id, body_db, source["id"] if source else None, run_id)

        if find_duplicate_id(session, domain, title, published_at):
            return "duplicate"

        publisher = resolve_publisher(session, domain, item.publisher_name or domain)
        inserted = session.execute(
            text("""INSERT INTO "articles" ("storyId", "publisherId", "discoveredByConnectorId", "ingestionRunId", "title", "url",
                                            "analysisText", "analysisTextMode", "tone", "publishedAt")
                    VALUES (NULL, :publisher, :connector, :run, :title, :url, :body, :mode, :tone, :published)
                    ON CONFLICT DO NOTHING RETURNING "id" """),
            {"publisher": publisher["id"], "connector": connector.id, "run": run_id, "title": title_db, "url": url,
             "body": body_db, "mode": item.mode, "tone": item.tone, "published": published_at},
        ).first()
        if inserted:
            stage_annotations(session, inserted.id, item.annotations)
            return "inserted"

        # A differently-titled item can use a different advisory lock while racing on the same canonical URL. ON CONFLICT keeps
        # the transaction usable, so we reconcile with the winner instead of losing either contribution.
        raced = _held(session, '"url" = :url', url=url)
        if raced is None:
            raise RuntimeError(f"Article insert was ignored without a canonical URL conflict: {url}")
        return reconcile_and_stage(session, raced, item, connector.id, body_db, publisher["id"] if source_domain else None, run_id)


# --- discovery --------------------------------------------------------------------------------------------------------------

def discover_rss(connector: ConnectorRow, deps: RunConnectorDeps) -> Discovery:
    feed = parse_rss_feed(deps.fetch_text(connector.endpoint), connector.endpoint)
    return Discovery(
        cursor=feed.last_build_date,
        items=[
            DiscoveredItem(title=i.title, link=i.link, published_at=i.published_at, text=i.text, mode="feed_excerpt", publisher_name=feed.channel_title)
            for i in feed.items
        ],
    )


def last_processed_window(engine: Engine, connector_id: uuid.UUID) -> str | None:
    """CONTEXT.md "Window Cursor": the last window this connector *finished*, read back from the runs it persisted. Ordered by
    the cursor itself, because the stamps are fixed width (lexical order is chronological order), so it cannot go backwards
    because a run completed out of order. Only succeeded runs count: re-reading a window is idempotent."""
    before: str | None = None
    with Session(engine) as session:
        while True:
            row = session.execute(
                text("""SELECT "cursor" FROM "ingestion_runs"
                         WHERE "connectorId" = :connector AND "status" = 'succeeded' AND "cursor" IS NOT NULL
                           AND (CAST(:before AS varchar) IS NULL OR "cursor" < :before)
                         ORDER BY "cursor" DESC LIMIT 1"""),
                {"connector": connector_id, "before": before},
            ).first()
            if row is None:
                return None
            if is_gkg_window_stamp(row.cursor):
                return row.cursor
            before = row.cursor


def discover_gkg(engine: Engine, connector: ConnectorRow, deps: RunConnectorDeps) -> Discovery:
    """ADR-0018: poll `lastupdate.txt`, take the current 15-minute window, turn its rows into Articles. ADR-0024: GKG has no body
    and no snippet, so every row is the weakest rung, `metadata_only`, with genuinely null text. `lastupdate.txt` names only the
    *current* window, so windows missed since the cursor are healed first, bounded by the catch-up cap."""
    current = resolve_gkg_window_url(deps.fetch_text(connector.endpoint), connector.endpoint)
    held = last_processed_window(engine, connector.id)
    plan = plan_gkg_catch_up(held, current.stamp)
    notes = (
        [f"skipped {plan.skippedWindows} missed window(s) before {current.stamp}: over the {MAX_CATCH_UP_WINDOWS}-window catch-up cap"]
        if plan.skippedWindows > 0 else []
    )
    items: list[DiscoveredItem] = []
    failures: list[str] = []
    # The cursor advances only through the contiguous prefix that was read. Later windows still ingest after a failure but stay
    # retryable with the gap on the next run; re-reading them is idempotent.
    cursor, blocked = held, False
    for stamp in plan.stamps:
        try:
            rows = parse_gkg_csv(read_gkg_archive(deps.fetch_bytes(gkg_window_url(current, stamp))))
            items.extend(
                DiscoveredItem(
                    title=row.title, link=row.documentIdentifier, published_at=row.publishedAt, text=None, mode="metadata_only",
                    tone=row.tone, source_domain=row.sourceDomain, expects_source_domain=True, annotations=row.annotations,
                )
                for row in rows
            )
            if not blocked:
                cursor = stamp
        except Exception as err:  # noqa: BLE001 - one window's fault is that window's failure, as in the reference
            blocked = True
            failures.append(f"window {stamp} failed: {err}")
    # Nothing read at all is a failed run, not a successful run that happened to discover nothing.
    if plan.stamps and len(failures) == len(plan.stamps):
        raise RuntimeError("; ".join(failures))
    return Discovery(items=items, cursor=cursor, notes=[*notes, *failures])


def discover_doc(connector: ConnectorRow, deps: RunConnectorDeps) -> Discovery:
    """ADR-0018's third surface: on-demand keyword and `theme:` search, one request per run. No cursor: the record cap truncates
    one end of a result set that is re-ranked on every request, so a stamp taken from it names nothing a later request can resume."""
    articles = parse_doc_art_list(deps.fetch_doc(doc_request_url(connector.endpoint)))
    return Discovery(
        cursor=None,
        # The cap is GDELT's and there is no paging past it: a full response means matches were dropped, and a truncated result
        # set reported as complete is a claim about coverage Tessera cannot support.
        notes=(
            [f"hit the {DOC_MAX_RECORDS}-record cap: this result set is truncated, not the full match set for the query \u2014 narrow the query or shorten its timespan"]
            if len(articles) >= DOC_MAX_RECORDS else []
        ),
        # DOC names no publisher beyond the host, which the canonical URL already carries.
        items=[DiscoveredItem(title=a.title, link=a.url, published_at=a.seenAt, text=None, mode="metadata_only") for a in articles],
    )


def discover_extraction(engine: Engine, deps: RunConnectorDeps) -> Discovery:
    """The only surface that discovers nothing new: it re-reads pages Tessera already holds an excerpt for and replaces the
    excerpt with the body. RSS-discovered, still on the excerpt rung, from a feed classified as lacking bodies, never yet
    attempted, from a Publisher whose rights leave room for the swap. GKG and DOC rows are excluded twice over (by connector kind
    and by their `metadata_only` rung): 63k firehose rows a day would make this a crawler nobody asked for."""
    with Session(engine) as session:
        found = session.execute(
            text("""SELECT a."id", a."title", a."url", a."publishedAt", a."analysisText"
                      FROM "articles" a JOIN "publishers" p ON p."id" = a."publisherId"
                     WHERE a."extractionAttemptedAt" IS NULL AND a."analysisTextMode" = 'feed_excerpt'
                       AND a."discoveredByConnectorId" IN (
                             SELECT "id" FROM "ingestion_connectors" WHERE "kind" = :kind AND "feedProvidesFullText" = :full_text)
                       AND p."termsClass" = ANY(:classes)
                     ORDER BY a."createdAt" DESC LIMIT :limit"""),
            {"kind": EXTRACTION_FEED_RULE["kind"], "full_text": EXTRACTION_FEED_RULE["feedProvidesFullText"],
             "classes": EXTRACTABLE_TERMS_CLASSES, "limit": MAX_EXTRACTION_ATTEMPTS + 1},
        ).all()
    candidates = found[:MAX_EXTRACTION_ATTEMPTS]
    if candidates:
        ensure_installed()  # before any Article is marked attempted: a missing install must not use up the candidates

    items: list[DiscoveredItem] = []
    for candidate in candidates:
        # Marked before the fetch, not after: a page that hangs the process or crashes the run must not be the page every future
        # run starts with.
        with Session(engine) as session, session.begin():
            session.execute(text('UPDATE "articles" SET "extractionAttemptedAt" = :now WHERE "id" = :id'), {"now": _now(), "id": candidate.id})
        held_length = utf16_len(candidate.analysisText) if candidate.analysisText else 0
        body: str | None = None
        failure: str | None = None
        try:
            extracted = extract_article_text(deps.fetch_page(candidate.url), candidate.url)
            if extracted is None:  # a consent wall, a paywall stub or a nav skeleton: fetched fine, but not reporting
                failure = f"no readable body at {candidate.url}"
            elif utf16_len(extracted) <= held_length:  # the ladder is one-way, so a not-clearly-longer body would replace it for nothing
                failure = f"body no longer than the excerpt held for {candidate.url}"
            else:
                body = extracted
        except Exception as err:  # noqa: BLE001 - any fetch or transport fault is this item's failure, as in the reference
            failure = f"extraction failed for {candidate.url}: {err}"
        items.append(DiscoveredItem(
            title=candidate.title, link=candidate.url, published_at=candidate.publishedAt, text=body,
            mode="api_content", failure=failure,  # ADR-0024's third rung: a body read off the publisher's own page
        ))
    notes = (
        [f"hit the {MAX_EXTRACTION_ATTEMPTS}-page cap: more Articles are waiting for extraction than this run read"]
        if len(found) > MAX_EXTRACTION_ATTEMPTS else []
    )
    return Discovery(items=items, cursor=None, notes=notes)


def discover(engine: Engine, connector: ConnectorRow, deps: RunConnectorDeps) -> Discovery:
    if connector.kind == "rss":
        return discover_rss(connector, deps)
    if connector.kind == "readability":
        return discover_extraction(engine, deps)
    if connector.kind == "gdelt_gkg":
        return discover_gkg(engine, connector, deps)
    if connector.kind == "gdelt_doc":
        return discover_doc(connector, deps)
    raise RuntimeError(f'No connector implementation for kind "{connector.kind}"')


# --- the run ----------------------------------------------------------------------------------------------------------------

def run_connector(engine: Engine, connector: ConnectorRow, deps: RunConnectorDeps) -> IngestionRun | None:
    """Returns None when the connector is disabled: it did not run, so there is no IngestionRun to record. The last of three
    places that rule is enforced (the Admin trigger refuses at once, the tick skips it) and the only one that cannot be bypassed:
    a connector disabled after its job was enqueued still runs nothing."""
    if not connector.enabled:
        return None

    with Session(engine) as session, session.begin():
        run = IngestionRun(connectorId=connector.id, connectorName=connector.name, status="running", startedAt=_now())
        session.add(run)
        session.flush()
        run_id = run.id

    counters: dict[ItemOutcome, int] = {"inserted": 0, "enriched": 0, "duplicate": 0, "rejectedByPolicy": 0, "failed": 0}
    item_failures: dict[str, None] = {}  # an insertion-ordered set
    discovered = 0
    cursor: str | None = None
    notes: list[str] = []

    def finish(status: str, summary: str | None) -> None:
        with Session(engine) as session, session.begin():
            session.execute(
                text("""UPDATE "ingestion_runs" SET "status" = :status, "completedAt" = :completed, "discovered" = :discovered,
                               "inserted" = :inserted, "enriched" = :enriched, "duplicate" = :duplicate,
                               "rejectedByPolicy" = :rejected, "failed" = :failed, "cursor" = :cursor, "errorSummary" = :summary
                         WHERE "id" = :id"""),
                {"status": status, "completed": _now(), "discovered": discovered, "inserted": counters["inserted"],
                 "enriched": counters["enriched"], "duplicate": counters["duplicate"], "rejected": counters["rejectedByPolicy"],
                 "failed": counters["failed"], "cursor": cursor, "summary": _db(summary), "id": run_id},
            )

    try:
        discovery = discover(engine, connector, deps)
        cursor, notes, discovered = discovery.cursor, discovery.notes, len(discovery.items)
        for item in discovery.items:
            try:
                counters[ingest_item(engine, item, connector, run_id)] += 1
            except ItemFailure as failure:
                counters["failed"] += 1
                if len(item_failures) < MAX_REPORTED_ITEM_FAILURES:
                    item_failures[str(failure)] = None
        summary = [*notes, *item_failures]
        finish("succeeded", "; ".join(summary) if summary else None)
    except Exception as err:  # noqa: BLE001 - any fault in the run itself is a failed run with its reason on the row
        log.warning("ingestion run failed", extra={"connectorId": str(connector.id), "error": str(err)})
        # Anything discovered but not yet classified when the run itself fails is a failed item too: every persisted run keeps
        # one outcome per discovery.
        counters["failed"] += discovered - sum(counters.values())
        finish("failed", "; ".join([*notes, str(err)]))

    with Session(engine, expire_on_commit=False) as session:
        result = session.get(IngestionRun, run_id)
        session.expunge(result)
    if deps.cache is not None:
        invalidate_comparable_stories_cache(deps.cache)
    return result
