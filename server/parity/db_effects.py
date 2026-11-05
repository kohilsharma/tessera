"""Row-level database effects of one case, for the tables the case names.

`scripts/restore-verify.sh fingerprint` proves whole databases equal (the harness runs it per
group, see stacks.py). It hashes rows, so it cannot say which row changed; for the few tables a case
names this snapshots the rows before and after and reports what was inserted, deleted or changed.
"""

import re
from typing import NamedTuple

import psycopg

from parity.compare import Obj, parse

ROW_LIMIT = 200_000
_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")


class Table(NamedTuple):
    key_columns: list[str]
    rows: dict[str, Obj]


def snapshot(conn: psycopg.Connection, tables: list[str]) -> dict[str, "Table"]:
    """{table: Table}, rows keyed by primary-key text. Refuses huge tables: name a smaller one or extend the harness."""
    result: dict[str, Table] = {}
    for table in tables:
        if not _NAME.match(table):
            raise ValueError(f"bad table name {table!r}")
        count = conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
        if count > ROW_LIMIT:
            raise ValueError(f"{table} has {count} rows; row-level effects are limited to {ROW_LIMIT}")
        key_columns = [
            r[0]
            for r in conn.execute(
                """SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey)
                   WHERE i.indrelid = %s::regclass AND i.indisprimary ORDER BY array_position(i.indkey, a.attnum)""",
                (f'public."{table}"',),
            )
        ]
        rows: dict[str, Obj] = {}
        for (text,) in conn.execute(f'SELECT row_to_json(t)::text FROM "{table}" t'):
            row = parse(text.encode())
            values = dict(row)
            key = "|".join(str(values[c]) for c in key_columns) if key_columns else text
            rows[key] = row
        result[table] = Table(key_columns, rows)
    return result


def _drop(row: Obj, columns: set[str]) -> Obj:
    return Obj((k, v) for k, v in row if k not in columns)


def effects(before: dict[str, Table], after: dict[str, Table], ignore: list[str]) -> Obj:
    """Comparable tree of what changed. `ignore` entries are `table.column`, dropped from every row."""
    tree = Obj()
    for table, was_table in before.items():
        dropped = {entry.split(".", 1)[1] for entry in ignore if entry.split(".", 1)[0] == table}
        old, new = was_table.rows, after[table].rows
        inserted = [_drop(new[k], dropped) for k in new if k not in old]
        deleted = [_drop(old[k], dropped) for k in old if k not in new]
        changed = []
        for key in old.keys() & new.keys():
            was, now = dict(_drop(old[key], dropped)), dict(_drop(new[key], dropped))
            if was != now:
                entry = Obj((c, was[c]) for c in was_table.key_columns if c in was)
                entry.extend((c, Obj([("before", was[c]), ("after", now[c])])) for c in was if was[c] != now[c])
                changed.append(entry)
        canon = lambda row: repr(list(row))
        outcome = Obj([("inserted", sorted(inserted, key=canon)), ("deleted", sorted(deleted, key=canon)), ("changed", sorted(changed, key=canon))])
        tree.append((table, outcome))
    return tree
