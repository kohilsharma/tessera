r"""Case files: one TOML file per route family under `parity/cases/`.

```toml
[[case]]
id = "health-ok"
method = "GET"
path = "/api/v1/health"
writes = false          # a write case gets fresh clones; read-only cases share one pair
session = "none"        # none | student | investor | admin | inactive (when the data has one)
expect_status = 429     # optional: both stacks must answer this status (a probe cannot pass by both missing it)
repeat = 1              # send the request this many times; the last response is compared (rate-limit probes)
tables = []             # tables whose row-level effects are compared
headers = ["content-type", "x-request-id"]   # extra headers to compare (these two always are)
request_headers = { "If-None-Match" = "*" }  # sent to both stacks
raw_body = "{bad"       # a literal body; omit `body` when this is set
setup = ["UPDATE users SET ..."]  # SQL run on both clones before the request (use with writes = true)
setup = ["UPDATE articles SET embedding = '{mock_vector:some text}' ..."]   # the Mock's vector for that text
files = [{ field = "coverImage", name = "cover.png", mime = "image/png", base64 = "iVBOR...", pad_to = 3000000 }]   # a multipart upload;
                        # `text = "..."` instead of `base64`; `pad_to` zero-pads to that many bytes (no 2 MB of base64 in a TOML)
form = { note = "x" }   # text fields beside the files
uploads = true          # compare the files each stack added to or removed from its uploads directory (names normalised, bytes hashed)
body = { generationRunId = "{sql:SELECT id FROM generation_runs LIMIT 1}" }   # {user:..} and {sql:..} work inside any body string too
path = "/api/v1/admin/users/{user:student}"   # {user:<session kind>} is that session's user id, the same on both clones
path = "/api/v1/stories/{sql:SELECT id FROM stories ORDER BY id LIMIT 1}"   # first column of the first row, read after `setup`
pending = "S01-06: ..." # optional: not runnable yet, reported as pending

[[case.ignore]]
path = "$.timestamp"    # JSONPath-lite: $.a.b, $.a[0].b, $.a[*].b
reason = "wall clock"   # required
pattern = '^\d{4}...Z$' # optional: both sides must still match it
```
"""

import base64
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
    repeat: int = 1
    expect_status: int | None = None
    writes: bool = False
    tables: list[str] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    request_headers: dict[str, str] = field(default_factory=dict)
    raw_body: str | None = None
    ignore: list[Ignore] = field(default_factory=list)
    pending: str | None = None
    setup: list[str] = field(default_factory=list)
    files: list[dict[str, Any]] = field(default_factory=list)
    form: dict[str, str] = field(default_factory=dict)
    uploads: bool = False

    @property
    def compared_headers(self) -> list[str]:
        return [*ALWAYS_COMPARED, *(h.lower() for h in self.headers if h.lower() not in ALWAYS_COMPARED)]


def file_parts(specs: list[dict[str, Any]]) -> list[tuple[str, tuple[str, bytes, str]]]:
    """httpx `files=` entries for a case's `files`: the same bytes go to both stacks."""
    parts = []
    for spec in specs:
        content = base64.b64decode(spec["base64"]) if "base64" in spec else spec.get("text", "").encode()
        content += b"\0" * max(0, spec.get("pad_to", 0) - len(content))
        parts.append((spec.get("field", "coverImage"), (spec.get("name", "cover.png"), content, spec.get("mime", "image/png"))))
    return parts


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
