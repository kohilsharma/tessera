"""The seed seam from #143 and backend/tests/seed.test.ts, on isolated Alembic databases and fake Clerk."""

import base64
import json
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from tessera.auth.clerk import InMemoryClerk
from tessera.db.guards import Refused
from tessera.graph.view import load_graph_view
from tessera.ingestion.retention import prune_expired_gdelt_articles
from tessera.seed import seed_all
from tessera.settings import Settings
from tessera.storage import LocalDiskFileStorageProvider

REPO = Path(__file__).resolve().parents[2]
DATA = json.loads((REPO / "server/src/tessera/seed_data.json").read_text())


def test_json_contains_the_parsed_ts_fixtures_field_for_field():
    result = subprocess.run(
        [str(REPO / "backend/node_modules/.bin/tsx"), "../server/tests/ts/seed_fixtures.ts"],
        cwd=REPO / "backend", capture_output=True, text=True, check=True,
    )
    assert json.loads(result.stdout) == DATA


@pytest.fixture
def seeded(migrated_database, tmp_path):
    engine = create_engine(migrated_database)
    settings = Settings(database_url=migrated_database.render_as_string(hide_password=False), redis_url="",
                        clerk_secret_key="sk_test_fake", uploads_dir=str(tmp_path), _env_file=None)
    clerk = InMemoryClerk()
    seed_all(engine, clerk, settings)
    yield engine, clerk, settings
    engine.dispose()


def test_clean_seed_creates_role_accounts_and_an_embedded_multi_publisher_corpus(seeded):
    engine, clerk, _ = seeded
    with engine.connect() as conn:
        users = conn.execute(text('SELECT id, email, role, "clerkUserId" FROM users')).all()
        assert sorted(u.role for u in users) == ["admin", "investor", "student"]
        assert len(clerk.accounts) == 3
        for u in users:
            assert clerk.accounts[u.clerkUserId].external_id == str(u.id)
            assert clerk.accounts[u.clerkUserId].emails == (u.email,)
        assert conn.execute(text('SELECT count(*) FROM articles WHERE embedding IS NULL')).scalar_one() == 0
        assert conn.execute(text('SELECT count(*) FROM (SELECT "storyId" FROM articles WHERE "storyId" IS NOT NULL '
                                 'GROUP BY "storyId" HAVING count(DISTINCT "publisherId") >= 2) s')).scalar_one() == 12
        assert conn.execute(text('SELECT count(*) FROM publishers WHERE leaning IS NOT NULL OR "leaningSource" IS NOT NULL')).scalar_one() == 0
    for digest in clerk.digests.values():
        check = subprocess.run(["node", "-e", 'process.exit(require("bcryptjs").compareSync("tessera-demo", process.argv[1]) ? 0 : 1)', digest],
                               cwd=REPO / "backend", capture_output=True)
        assert check.returncode == 0


def test_clean_setup_has_the_shipped_current_prompt_template(seeded):
    from tessera.generation.config import DEFAULT_PROMPT_PARAMS, PROMPT_VERSION

    engine, _, _ = seeded
    with engine.connect() as conn:
        templates = conn.execute(text('SELECT version, params, "createdByUserId" FROM prompt_templates WHERE "isCurrent"')).all()
        assert len(templates) == 1
        assert templates[0] == (PROMPT_VERSION, DEFAULT_PROMPT_PARAMS, None)


def database_snapshot(engine):
    with engine.connect() as conn:
        tables = conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")).scalars().all()
        return {table: sorted(conn.execute(text(f'SELECT row_to_json(t)::text FROM "{table}" t')).scalars()) for table in tables}


def test_a_second_seed_changes_no_rows_identities_or_files(seeded):
    engine, clerk, settings = seeded
    before = database_snapshot(engine)
    accounts, digests = dict(clerk.accounts), dict(clerk.digests)
    files = {p.name: p.read_bytes() for p in Path(settings.uploads_dir).iterdir()}
    seed_all(engine, clerk, settings)
    assert database_snapshot(engine) == before
    assert clerk.accounts == accounts and clerk.digests == digests
    assert {p.name: p.read_bytes() for p in Path(settings.uploads_dir).iterdir()} == files


@pytest.mark.parametrize("key", ["sk_live_fake", "", "wrong_prefix"])
def test_unsafe_or_missing_clerk_keys_are_refused_before_any_write(migrated_database, tmp_path, key):
    with create_engine(migrated_database).connect() as conn:
        engine = conn.engine
        settings = Settings(database_url=str(migrated_database), redis_url="", clerk_secret_key=key,
                            uploads_dir=str(tmp_path), _env_file=None)
        before = database_snapshot(engine)
        clerk = InMemoryClerk()
        with pytest.raises(Refused, match="CLERK_SECRET_KEY|sk_test_"):
            seed_all(engine, clerk, settings)
        assert database_snapshot(engine) == before and clerk.accounts == {} and not list(tmp_path.iterdir())


def test_non_fixture_users_require_a_flag_and_are_not_imported_or_changed(seeded):
    engine, clerk, settings = seeded
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (email, role, \"passwordHash\") VALUES ('real@example.com', 'investor', 'preserved')"))
    before = database_snapshot(engine)
    with pytest.raises(Refused, match="non-fixture users"):
        seed_all(engine, clerk, settings)
    assert database_snapshot(engine) == before
    seed_all(engine, clerk, settings, allow_non_fixture_users=True)
    assert database_snapshot(engine) == before and len(clerk.accounts) == 3


def test_reference_database_is_refused_even_with_cutover_override(monkeypatch, tmp_path):
    monkeypatch.setenv("TESSERA_ALLOW_REFERENCE", "1")
    engine = create_engine("postgresql+psycopg://u:p@localhost:1/tessera")
    settings = Settings(database_url=str(engine.url), redis_url="", clerk_secret_key="sk_test_fake", uploads_dir=str(tmp_path), _env_file=None)
    with pytest.raises(Refused, match="reference"):
        seed_all(engine, InMemoryClerk(), settings)


def test_reference_uploads_are_refused_before_database_or_clerk_writes(migrated_database):
    engine = create_engine(migrated_database)
    settings = Settings(database_url=str(migrated_database), redis_url="", clerk_secret_key="sk_test_fake",
                        uploads_dir=str(REPO / "backend/uploads"), _env_file=None)
    before = database_snapshot(engine)
    clerk = InMemoryClerk()
    with pytest.raises(Refused, match="backend/uploads"):
        seed_all(engine, clerk, settings)
    assert database_snapshot(engine) == before and clerk.accounts == {}


def test_fixture_identity_import_failure_stops_and_a_rerun_resumes(migrated_database, tmp_path):
    engine = create_engine(migrated_database)
    settings = Settings(database_url=str(migrated_database), redis_url="", clerk_secret_key="sk_test_fake",
                        uploads_dir=str(tmp_path), _env_file=None)
    clerk = InMemoryClerk(fail_after=1)
    with pytest.raises(Refused, match="import is incomplete"):
        seed_all(engine, clerk, settings)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT count(*) FROM stories')).scalar_one() == 0
    assert len(clerk.accounts) == 1
    clerk.fail_after = None
    seed_all(engine, clerk, settings)
    assert len(clerk.accounts) == 3
    with engine.connect() as conn:
        assert conn.execute(text('SELECT count(*) FROM stories')).scalar_one() == 12


def test_seeded_search_vectors_equal_the_reference_expression(seeded):
    engine, _, _ = seeded
    with engine.connect() as conn:
        compared, differing = conn.execute(text('''SELECT count(*), count(*) FILTER (WHERE "searchVector" IS DISTINCT FROM (
            setweight(to_tsvector('english', title), 'A') || setweight(to_tsvector('english', "analysisText"), 'B')))
            FROM articles WHERE "analysisText" IS NOT NULL''')).one()
        assert compared == 32 and differing == 0


def test_connectors_include_the_real_feeds_doc_query_and_extraction(seeded):
    from urllib.parse import parse_qs, urlparse

    engine, _, _ = seeded
    with engine.connect() as conn:
        rows = conn.execute(text('SELECT kind, endpoint, enabled, "feedProvidesFullText" FROM ingestion_connectors')).all()
    assert len(rows) == 19
    assert all(r.enabled for r in rows)
    rss = [r for r in rows if r.kind == "rss"]
    assert len(rss) == 16 and {r.feedProvidesFullText for r in rss} == {True, False}
    assert all(r.endpoint.startswith("https://") and ".example" not in r.endpoint for r in rss)
    assert parse_qs(urlparse(next(r.endpoint for r in rows if r.kind == "gdelt_doc")).query)["query"]
    assert [r.endpoint for r in rows if r.kind == "readability"] == ["internal:readability"]


def test_owned_brief_has_a_real_cover_and_names_its_story(seeded):
    engine, _, settings = seeded
    with engine.connect() as conn:
        row = conn.execute(text('''SELECT u.email, b.note, b.category, b."articleCapacityLimit", b."coverImageKey", s.slug, b."generationRunId"
            FROM intelligence_briefs b JOIN users u ON u.id = b."ownerId" JOIN stories s ON s.id = b."storyId"''')).one()
    assert row.email == "student+clerk_test@example.com" and row.note and row.category == "technology"
    assert row.articleCapacityLimit == 20 and row.slug == "advanced-packaging-capacity-race" and row.generationRunId is None
    assert LocalDiskFileStorageProvider(settings.uploads_dir).read(row.coverImageKey) == base64.b64decode(DATA["coverImagePng"])


def test_annotations_cover_four_kinds_and_land_in_the_fixture_text(seeded):
    engine, _, _ = seeded
    with engine.connect() as conn:
        rows = conn.execute(text('''SELECT a.id, a."analysisText", g.kind, g."surfaceName", g."charOffset", g."locationDetail"
            FROM gkg_annotations g JOIN articles a ON a.id = g."articleId" WHERE a."storyId" IS NOT NULL''')).all()
    assert len(rows) == 137
    kinds = {}
    for r in rows:
        kinds.setdefault(r.id, set()).add(r.kind)
        if r.kind == "theme":
            assert 0 <= r.charOffset < len(r.analysisText)
        else:
            assert r.analysisText[r.charOffset:r.charOffset + len(r.surfaceName)] == r.surfaceName
        if r.kind == "location":
            assert isinstance(r.locationDetail["featureId"], str) and isinstance(r.locationDetail["countryCode"], str)
            assert isinstance(r.locationDetail["latitude"], (int, float)) and isinstance(r.locationDetail["longitude"], (int, float))
        else:
            assert r.locationDetail is None
    assert len(kinds) == 27 and all(value == {"theme", "person", "organization", "location"} for value in kinds.values())


def test_names_recur_across_stories_and_the_clean_graph_is_cited(seeded):
    from sqlalchemy.orm import Session

    engine, _, settings = seeded
    with engine.connect() as conn:
        shared = conn.execute(text('''SELECT count(*) FROM (SELECT g."surfaceName" FROM gkg_annotations g
            JOIN articles a ON a.id = g."articleId" WHERE g.kind <> 'theme'
            GROUP BY g."surfaceName" HAVING count(DISTINCT a."storyId") > 1) recurring''')).scalar_one()
        assert shared >= 5
        assert conn.execute(text('SELECT count(*) FROM entities')).scalar_one() == 6
        assert conn.execute(text('SELECT count(*) FROM entity_edges')).scalar_one() == 75
        assert conn.execute(text('SELECT count(*) FROM entity_edges e LEFT JOIN articles a ON a.id = e."articleId" WHERE a.id IS NULL')).scalar_one() == 0
    with Session(engine) as session:
        view = load_graph_view(session, settings)
        assert view["nodes"] and view["edges"]


def test_reseed_converges_legacy_fixture_text_terms_connectors_leanings_and_missing_cover(seeded):
    engine, clerk, settings = seeded
    fixture = DATA["stories"][0]["articles"][0]
    doc = next(c for c in DATA["connectors"] if c["kind"] == "gdelt_doc")
    rss = next(c for c in DATA["connectors"] if c["kind"] == "rss")
    with engine.begin() as conn:
        conn.execute(text('UPDATE articles SET "analysisText" = \'Legacy text\', embedding = NULL WHERE url = :url'), {"url": fixture["url"]})
        conn.execute(text("UPDATE publishers SET \"termsClass\" = 'internal_only' WHERE domain = 'meridianwire.example'"))
        conn.execute(text("INSERT INTO publishers (name, domain) VALUES ('The Guardian', 'theguardian.com')"))
        conn.execute(text('UPDATE ingestion_connectors SET endpoint = \'https://api.gdeltproject.org/api/v2/doc/doc\', enabled = false WHERE name = :name'), {"name": doc["name"]})
        conn.execute(text('UPDATE ingestion_connectors SET "feedProvidesFullText" = NULL, enabled = false WHERE name = :name'), {"name": rss["name"]})
        conn.execute(text('INSERT INTO ingestion_connectors (name, kind, endpoint) VALUES (\'Meridian Wire RSS\', \'rss\', \'https://meridianwire.example/rss\')'))
        conn.execute(text('UPDATE intelligence_briefs SET "coverImageKey" = NULL'))
        conn.execute(text('UPDATE articles SET title = \'Old graph\', embedding = NULL WHERE url = \'https://tessera.example/graph-fixture/1\''))
    seed_all(engine, clerk, settings)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT "analysisText" FROM articles WHERE url = :url'), {"url": fixture["url"]}).scalar_one() == fixture["analysisText"]
        assert conn.execute(text('SELECT count(*) FROM articles WHERE embedding IS NULL')).scalar_one() == 0
        assert conn.execute(text("SELECT \"termsClass\" FROM publishers WHERE domain = 'meridianwire.example'")).scalar_one() == "licensed"
        assert conn.execute(text("SELECT leaning, \"leaningSource\" FROM publishers WHERE domain = 'theguardian.com'")).one() == ("left", "allsides")
        assert conn.execute(text('SELECT endpoint, enabled FROM ingestion_connectors WHERE name = :name'), {"name": doc["name"]}).one() == (doc["endpoint"], False)
        assert conn.execute(text('SELECT "feedProvidesFullText", enabled FROM ingestion_connectors WHERE name = :name'), {"name": rss["name"]}).one() == (rss["feedProvidesFullText"], False)
        assert conn.execute(text('SELECT "coverImageKey" FROM intelligence_briefs')).scalar_one().endswith(".png")
        assert conn.execute(text('SELECT count(*) FROM ingestion_connectors WHERE name = \'Meridian Wire RSS\'')).scalar_one() == 0
        assert conn.execute(text('SELECT title FROM articles WHERE url = \'https://tessera.example/graph-fixture/1\'')).scalar_one() == "Graph demonstration report 1"


@pytest.mark.parametrize("values, constraint", [
    ("'Unsourced', 'bad.example', 'right', NULL", "publishers_leaning_sourced_check"),
    ("'Invented', 'bad.example', 'hard-left', 'allsides'", "publishers_leaning_check"),
    ("'Self', 'bad.example', 'right', 'tessera'", "publishers_leaning_source_check"),
])
def test_schema_refuses_invalid_publisher_ratings(seeded, values, constraint):
    from sqlalchemy.exc import IntegrityError

    engine, _, _ = seeded
    with pytest.raises(IntegrityError, match=constraint), engine.begin() as conn:
        conn.execute(text(f'INSERT INTO publishers (name, domain, leaning, "leaningSource") VALUES ({values})'))


def test_fixture_articles_and_annotations_outlive_retention(seeded):
    engine, _, _ = seeded
    with engine.begin() as conn:
        conn.execute(text('UPDATE articles SET "createdAt" = \'2020-01-01T00:00:00Z\''))
    before = database_snapshot(engine)
    assert prune_expired_gdelt_articles(engine) == 0
    assert database_snapshot(engine) == before


def test_same_title_on_another_owners_brief_does_not_receive_the_seed_cover(seeded):
    engine, clerk, settings = seeded
    with engine.begin() as conn:
        other = conn.execute(text("INSERT INTO users (email, role, \"passwordHash\") VALUES ('reader@example.com', 'student', 'preserved') RETURNING id")).scalar_one()
        conn.execute(text('UPDATE intelligence_briefs SET "ownerId" = :owner, "coverImageKey" = NULL'), {"owner": other})
        before = conn.execute(text('SELECT row_to_json(t)::text FROM intelligence_briefs t')).scalar_one()
    seed_all(engine, clerk, settings, allow_non_fixture_users=True)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT row_to_json(t)::text FROM intelligence_briefs t WHERE "ownerId" = :owner'), {"owner": other}).scalar_one() == before
        assert conn.execute(text('''SELECT count(*) FROM intelligence_briefs b JOIN users u ON u.id = b."ownerId"
            WHERE u.email = 'student+clerk_test@example.com' AND b."coverImageKey" IS NOT NULL''')).scalar_one() == 1


def test_unchanged_reseed_still_applies_curated_tickers(seeded):
    engine, clerk, settings = seeded
    # The fixture graph holds no curated organization, so add one the way an earlier pass would have left it.
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO entities (kind, \"canonicalName\", \"normalizedName\") VALUES ('organization', 'Nvidia', 'nvidia')"))
    seed_all(engine, clerk, settings)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT ticker FROM entities WHERE \"normalizedName\" = 'nvidia'")).scalar_one() == "NVDA"


def test_a_deactivated_fixture_user_is_left_unimported_and_does_not_block_the_seed(seeded):
    engine, clerk, settings = seeded
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET active = false, \"clerkUserId\" = NULL WHERE email = 'student+clerk_test@example.com'"))
    seed_all(engine, clerk, settings)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT \"clerkUserId\" FROM users WHERE email = 'student+clerk_test@example.com'")).scalar_one() is None
