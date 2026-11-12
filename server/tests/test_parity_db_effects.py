import psycopg

from parity.compare import show
from parity.db_effects import effects, snapshot


def connect(url):
    return psycopg.connect(url.render_as_string(hide_password=False).replace("+psycopg", ""), autocommit=True)


def test_row_level_changes_are_reported_per_table(migrated_database):
    with connect(migrated_database) as conn:
        conn.execute("CREATE TABLE probe (id int PRIMARY KEY, v text, note text)")
        conn.execute("INSERT INTO probe VALUES (1, 'a', 'x'), (2, 'b', 'x'), (3, 'c', 'x')")
        before = snapshot(conn, ["probe"])
        conn.execute("UPDATE probe SET v = 'B' WHERE id = 2")
        conn.execute("DELETE FROM probe WHERE id = 3")
        conn.execute("INSERT INTO probe VALUES (4, 'd', 'x')")
        after = snapshot(conn, ["probe"])

    tree = effects(before, after, [])

    assert show(tree) == (
        '{"probe": {"inserted": [{"id": 4, "v": "d", "note": "x"}], '
        '"deleted": [{"id": 3, "v": "c", "note": "x"}], '
        '"changed": [{"id": 2, "v": {"before": "b", "after": "B"}}]}}'
    )


def test_ignored_columns_are_dropped_so_new_ids_do_not_matter(migrated_database):
    with connect(migrated_database) as conn:
        conn.execute("CREATE TABLE probe (id int PRIMARY KEY, v text)")
        before = snapshot(conn, ["probe"])
        conn.execute("INSERT INTO probe VALUES (10, 'new')")
        a = effects(before, snapshot(conn, ["probe"]), ["probe.id"])
        conn.execute("DELETE FROM probe")
        conn.execute("INSERT INTO probe VALUES (99, 'new')")
        b = effects(before, snapshot(conn, ["probe"]), ["probe.id"])

    assert show(a) == show(b) == '{"probe": {"inserted": [{"v": "new"}], "deleted": [], "changed": []}}'


def test_an_untouched_table_has_empty_effects(migrated_database):
    with connect(migrated_database) as conn:
        conn.execute("CREATE TABLE probe (id int PRIMARY KEY)")
        snap = snapshot(conn, ["probe"])
    assert show(effects(snap, snap, [])) == '{"probe": {"inserted": [], "deleted": [], "changed": []}}'


def test_uploads_effects_normalise_the_random_part_of_a_key_and_compare_bytes(tmp_path):
    from parity.db_effects import uploads_effects, uploads_snapshot

    brief = "e6d9ddc1-5fc7-4e2e-963d-f81cd2b1e090"
    (tmp_path / f"{brief}-11111111-1111-4111-8111-111111111111.png").write_bytes(b"old")
    (tmp_path / "orphan.png").write_bytes(b"stays")
    before = uploads_snapshot(tmp_path)
    (tmp_path / f"{brief}-11111111-1111-4111-8111-111111111111.png").unlink()
    (tmp_path / f"{brief}-22222222-2222-4222-8222-222222222222.png").write_bytes(b"new")
    tree = uploads_effects(before, uploads_snapshot(tmp_path))

    name = f"{brief}-<uuid>.png"
    assert show(tree) == (
        f'{{"added": [{{"name": "{name}", "sha256": "{__import__("hashlib").sha256(b"new").hexdigest()}"}}], '
        f'"removed": [{{"name": "{name}", "sha256": "{__import__("hashlib").sha256(b"old").hexdigest()}"}}], "changed": []}}'
    )
    assert uploads_snapshot(tmp_path / "missing") == {}


def test_a_case_file_is_padded_with_zeros_to_its_size():
    from parity.cases import file_parts

    [(field, (name, content, mime))] = file_parts([{"base64": "iVBORw0KGgo=", "pad_to": 20, "mime": "image/png"}])
    assert (field, name, mime, len(content), content[:8], set(content[8:])) == ("coverImage", "cover.png", "image/png", 20, b"\x89PNG\r\n\x1a\n", {0})
