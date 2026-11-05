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
