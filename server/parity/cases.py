r"""Case files: one TOML file per route family under `parity/cases/`.

```toml
[[case]]
id = "health-ok"
method = "GET"
path = "/api/v1/health"
writes = false          # a write case gets fresh clones; read-only cases share one pair
session = "none"        # S01-06 adds role sessions
tables = []             # tables whose row-level effects are compared
headers = ["content-type", "x-request-id"]   # extra headers to compare (these two always are)
request_headers = { "If-None-Match" = "*" }  # sent to both stacks
raw_body = "{bad"       # a literal body; omit `body` when this is set
pending = "S01-06: ..." # optional: not runnable yet, reported as pending

[[case.ignore]]
path = "$.timestamp"    # JSONPath-lite: $.a.b, $.a[0].b, $.a[*].b
reason = "wall clock"   # required
pattern = '^\d{4}...Z$' # optional: both sides must still match it
```
"""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CASES_DIR = Path(__file__).parent / "cases"
ALWAYS_COMPARED = ("content-type", "x-request-id")


@dataclass(frozen=True)
class Ignore:
    path: str
    reason: str
    pattern: str | None = None


@dataclass(frozen=True)
class Case:
    id: str
    method: str
    path: str
    query: dict[str, str] = field(default_factory=dict)
    body: Any = None
    session: str = "none"
    writes: bool = False
    tables: list[str] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    request_headers: dict[str, str] = field(default_factory=dict)
    raw_body: str | None = None
    ignore: list[Ignore] = field(default_factory=list)
    pending: str | None = None

    @property
    def compared_headers(self) -> list[str]:
        return [*ALWAYS_COMPARED, *(h.lower() for h in self.headers if h.lower() not in ALWAYS_COMPARED)]


def load_file(path: Path) -> list[Case]:
    cases = []
    for raw in tomllib.loads(path.read_text()).get("case", []):
        ignores = []
        for entry in raw.pop("ignore", []):
            if not entry.get("reason", "").strip():
                raise ValueError(f"{path.name}: ignore {entry.get('path')!r} in case {raw.get('id')!r} has no reason")
            ignores.append(Ignore(entry["path"], entry["reason"], entry.get("pattern")))
        cases.append(Case(**raw, ignore=ignores))
    return cases


def load_all(directory: Path = CASES_DIR) -> list[Case]:
    cases = [case for path in sorted(directory.glob("*.toml")) for case in load_file(path)]
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids: " + ", ".join(sorted({i for i in ids if ids.count(i) > 1})))
    return cases
