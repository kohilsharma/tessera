"""A reader's text as a literal LIKE substring pattern: `%`, `_` and `\\` in the term lose their meaning (#183).

Every query that uses the result states the escape character itself: `ilike(pattern, escape=LIKE_ESCAPE)` in SQLAlchemy,
`LIKE :like ESCAPE '\\'` in raw SQL (Postgres reads that as one backslash, `standard_conforming_strings` being on).
"""

LIKE_ESCAPE = "\\"


def like_contains(term: str) -> str:
    escaped = term.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2).replace("%", LIKE_ESCAPE + "%").replace("_", LIKE_ESCAPE + "_")
    return f"%{escaped}%"
