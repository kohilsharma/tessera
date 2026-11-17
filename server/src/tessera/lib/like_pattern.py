"""A reader's text as a literal LIKE substring pattern: `%`, `_` and `\\` in the term lose their meaning (#183).

SQLAlchemy callers use `ilike_contains`, which carries the escape with the pattern. Raw SQL states it itself:
`LIKE :like ESCAPE '\\'` (Postgres reads that as one backslash, `standard_conforming_strings` being on).
"""

from typing import Any

LIKE_ESCAPE = "\\"


def like_contains(term: str) -> str:
    escaped = term.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2).replace("%", LIKE_ESCAPE + "%").replace("_", LIKE_ESCAPE + "_")
    return f"%{escaped}%"


def ilike_contains(column: Any, term: str) -> Any:
    """`column ILIKE %term%` with the term literal; the pattern never travels without its escape."""
    return column.ilike(like_contains(term), escape=LIKE_ESCAPE)
