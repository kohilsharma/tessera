"""Check a SQLAlchemy mapping against the live schema (for later tickets' mappings)."""

from sqlalchemy import Connection, Table, text
from sqlalchemy.dialects import postgresql

# SQLAlchemy's compiled names on the left, Postgres format_type() names on the right.
_ALIASES = {
    "varchar": "character varying",
    "float": "double precision",
    "timestamptz": "timestamp with time zone",
    "int": "integer",
    "bool": "boolean",
}


def _normalize(type_name: str) -> str:
    name = type_name.lower().replace("public.", "")
    base, paren, rest = name.partition("(")
    suffix = ""
    while base.endswith("[]"):
        base, suffix = base[:-2], suffix + "[]"
    return _ALIASES.get(base.strip(), base.strip()) + suffix + paren + rest


def mapping_problems(conn: Connection, table: Table, *, exhaustive: bool = True) -> list[str]:
    """Differences between `table` and the live table of the same name; empty when they agree.

    `exhaustive` also reports live columns the mapping omits.
    """
    rows = conn.execute(
        text(
            "SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull "
            "FROM pg_attribute a WHERE a.attrelid = to_regclass(:name) "
            "AND a.attnum > 0 AND NOT a.attisdropped"
        ),
        {"name": f"public.{table.name}"},
    ).all()
    if not rows:
        return [f"table {table.name} does not exist"]
    live = {name: (_normalize(type_name), not_null) for name, type_name, not_null in rows}
    problems = []
    for column in table.columns:
        if column.name not in live:
            problems.append(f"{table.name}.{column.name}: no such column in the database")
            continue
        live_type, live_not_null = live[column.name]
        mapped_type = _normalize(column.type.compile(dialect=postgresql.dialect()))
        if mapped_type != live_type:
            problems.append(f"{table.name}.{column.name}: mapped {mapped_type}, database {live_type}")
        if (not column.nullable) != live_not_null:
            problems.append(
                f"{table.name}.{column.name}: mapped nullable={column.nullable}, "
                f"database nullable={not live_not_null}"
            )
    if exhaustive:
        for name in sorted(live.keys() - {c.name for c in table.columns}):
            problems.append(f"{table.name}.{name}: in the database, not in the mapping")
    return problems


def assert_mapping_matches_schema(conn: Connection, table: Table, *, exhaustive: bool = True) -> None:
    problems = mapping_problems(conn, table, exhaustive=exhaustive)
    assert not problems, "mapping disagrees with the live schema:\n" + "\n".join(problems)
