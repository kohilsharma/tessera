"""Compare an Express response (A) with a FastAPI response (B) for one case.

Bodies are compared ordered and exact: object key order counts, and numbers are compared as the
text the server printed, so `1` and `1.0` differ. Only the headers a case names are compared.
"""

import difflib
import json
import re
from dataclasses import dataclass
from typing import Any

from parity.cases import Case, Ignore


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]  # lower-case names
    body: bytes

    @property
    def is_json(self) -> bool:
        return self.headers.get("content-type", "").startswith("application/json")


class Obj(list):
    """A JSON object as its (key, value) pairs, so equality and reporting see key order."""


class Num(str):
    """A JSON number as printed."""


def parse(body: bytes) -> Any:
    return json.loads(body.decode(), object_pairs_hook=Obj, parse_float=Num, parse_int=Num)


def show(value: Any) -> str:
    if isinstance(value, Num):
        return str(value)
    if isinstance(value, Obj):
        return "{" + ", ".join(f"{json.dumps(k)}: {show(v)}" for k, v in value) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(show(v) for v in value) + "]"
    return json.dumps(value)


_TOKEN = re.compile(r"\.([A-Za-z0-9_]+)|\[(\d+|\*)\]")


def _steps(path: str) -> list[str | int]:
    if not path.startswith("$"):
        raise ValueError(f"ignore path must start with $: {path}")
    steps: list[str | int] = []
    rest = path[1:]
    while rest:
        match = _TOKEN.match(rest)
        if not match:
            raise ValueError(f"cannot read ignore path {path!r} at {rest!r}")
        steps.append(match.group(1) or ("*" if match.group(2) == "*" else int(match.group(2))))
        rest = rest[match.end():]
    return steps


def _pull(value: Any, steps: list[str | int], here: str, out: dict[str, Any]) -> None:
    """Remove the value at `steps` from `value` (mutating it); record what was removed by path."""
    if not steps:
        return
    step, tail = steps[0], steps[1:]
    if isinstance(value, Obj) and isinstance(step, str) and step != "*":
        for index, (key, item) in enumerate(value):
            if key == step:
                if tail:
                    _pull(item, tail, f"{here}.{key}", out)
                else:
                    out[f"{here}.{key}"] = item
                    value[index] = (key, MASK)
    elif isinstance(value, list) and not isinstance(value, Obj):
        indexes = range(len(value)) if step == "*" else [step] if isinstance(step, int) and step < len(value) else []
        for i in indexes:
            if tail:
                _pull(value[i], tail, f"{here}[{i}]", out)
            else:
                out[f"{here}[{i}]"] = value[i]
                value[i] = MASK


MASK = "<ignored>"


def _apply_ignores(ignores: list[Ignore], tree: Any) -> dict[str, dict[str, Any]]:
    removed: dict[str, dict[str, Any]] = {}
    for ignore in ignores:
        found: dict[str, Any] = {}
        _pull(tree, _steps(ignore.path), "$", found)
        removed[ignore.path] = found
    return removed


def _check_ignores(case: Case, tree_a: Any, tree_b: Any) -> list[str]:
    diffs: list[str] = []
    ignores = [ignore for ignore in case.ignore if not ignore.path.startswith("db.")]
    a = _apply_ignores(ignores, tree_a)
    b = _apply_ignores(ignores, tree_b)
    for ignore in ignores:
        found_a, found_b = a[ignore.path], b[ignore.path]
        for where in sorted(set(found_a) | set(found_b)):
            if where in found_a and where not in found_b:
                diffs.append(f"body {where}: ignored field present in A, missing in B")
            elif where in found_b and where not in found_a:
                diffs.append(f"body {where}: ignored field present in B, missing in A")
            elif ignore.pattern:
                for side, value in (("A", found_a[where]), ("B", found_b[where])):
                    if not (isinstance(value, str) and re.search(ignore.pattern, value)):
                        diffs.append(
                            f"body {where}: ignored field must match {ignore.pattern} ({ignore.reason}); "
                            f"{side} {show(value)} does not"
                        )
        if not found_a and not found_b:
            diffs.append(f"body {ignore.path}: ignored field absent on both sides")
    return diffs


def walk(a: Any, b: Any, path: str, diffs: list[str]) -> None:
    if isinstance(a, Obj) and isinstance(b, Obj):
        keys_a, keys_b = [k for k, _ in a], [k for k, _ in b]
        map_a, map_b = dict(a), dict(b)
        for key in keys_a:
            if key not in map_b:
                diffs.append(f"body {path}.{key}: only in A ({show(map_a[key])})")
        for key in keys_b:
            if key not in map_a:
                diffs.append(f"body {path}.{key}: only in B ({show(map_b[key])})")
        common_a = [k for k in keys_a if k in map_b]
        if common_a != [k for k in keys_b if k in map_a]:
            diffs.append(f"body {path}: key order differs: A {json.dumps(keys_a)} | B {json.dumps(keys_b)}")
        for key in common_a:
            walk(map_a[key], map_b[key], f"{path}.{key}", diffs)
    elif isinstance(a, list) and isinstance(b, list) and not isinstance(a, Obj) and not isinstance(b, Obj):
        if len(a) != len(b):
            diffs.append(f"body {path}: list length A {len(a)} | B {len(b)}")
        for index, (item_a, item_b) in enumerate(zip(a, b)):
            walk(item_a, item_b, f"{path}[{index}]", diffs)
    elif type(a) is not type(b) or a != b:
        diffs.append(f"body {path}: A {show(a)} | B {show(b)}")


def _header(value: str | None) -> str:
    return "(absent)" if value is None else repr(value)


def compare(case: Case, a: Response, b: Response) -> list[str]:
    """Readable difference lines; empty means the two responses agree for this case."""
    diffs: list[str] = []
    if a.status != b.status:
        diffs.append(f"status: A {a.status} | B {b.status}")
    for name in case.compared_headers:
        value_a, value_b = a.headers.get(name), b.headers.get(name)
        if value_a != value_b:
            diffs.append(f"header {name}: A {_header(value_a)} | B {_header(value_b)}")
    if a.is_json and b.is_json:
        try:
            tree_a, tree_b = parse(a.body), parse(b.body)
        except json.JSONDecodeError as exc:
            if a.body == b.body:
                return diffs
            diffs.append(f"body is not valid JSON: {exc}")
            return diffs
        ignored = _check_ignores(case, tree_a, tree_b)
        walked: list[str] = []
        walk(tree_a, tree_b, "$", walked)
        # A field ignored on one side only is already reported above; the walk would say it twice.
        reported = {line.split(":")[0] for line in ignored if "present in" in line}
        diffs.extend(ignored)
        diffs.extend(line for line in walked if not (line.split(":")[0] in reported and ": only in " in line))
    elif a.body != b.body:
        text_a, text_b = a.body.decode(errors="replace"), b.body.decode(errors="replace")
        lines = difflib.unified_diff(text_a.splitlines(), text_b.splitlines(), "A (Express)", "B (FastAPI)", lineterm="", n=1)
        diffs.append("body (text) differs:\n" + "\n".join(lines))
    return diffs


def format_report(case: Case, diffs: list[str]) -> str:
    if not diffs:
        return f"PASS {case.id} ({case.method} {case.path})"
    count = f"{len(diffs)} difference" + ("" if len(diffs) == 1 else "s")
    body = "\n".join("  " + line.replace("\n", "\n  ") for line in diffs)
    return f"FAIL {case.id} ({case.method} {case.path}): {count}\n{body}"
