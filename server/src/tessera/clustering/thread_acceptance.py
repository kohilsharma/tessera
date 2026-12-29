"""`tessera thread-acceptance` (S05-01, #274; ADR-0047): does the configured model find the earlier Story a new one continues?

It asks about every real Story on a clone through `earlier_stories` and `pick_earlier_story`, the path the clustering pass will use, and
holds the answers against affairs marked by hand. The connection is read only.
"""

import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import Engine, create_engine, text

from tessera.clustering.threads import DatedStory, EarlierStory, UnusablePick, curated_story_sql, earlier_stories, listings, pick_earlier_story
from tessera.db.guards import Refused
from tessera.generation.acceptance import clone_url, named_synthesis, write_report
from tessera.settings import Settings
from tessera.synthesis import SynthesisProvider, SynthesisRequest

MARKS_VERSION = 2
REPORT_VERSION = 2
# The list says which part each Story is in. Once a `bar` run's answers have been read, its Stories are `tuning` ones.
PARTS = {"bar": "Counted for the bar: Stories no prompt was tried on", "tuning": "Open to work on the prompt"}
WORKERS = 8


def read_marks(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    if not isinstance(doc, dict) or doc.get("version") != MARKS_VERSION or not isinstance(doc.get("stories"), list):
        raise Refused(f"{path}: not a version {MARKS_VERSION} list of marked Stories")
    return doc


def _marked_stories(engine: Engine, marks: dict) -> list[tuple[DatedStory, dict]]:
    """Every real Story on the database with its row on the list, oldest first. By id, else by title: a restored corpus may have new ids."""
    with engine.connect() as conn:
        stories = [DatedStory(r.id, r.title, r.firstSeenAt) for r in conn.execute(text(
            f'SELECT s."id", s."title", s."firstSeenAt" FROM "stories" s WHERE NOT {curated_story_sql("s")} ORDER BY s."firstSeenAt", s."id"'))]
    by_id = {row["id"]: row for row in marks["stories"]}
    by_title = {row["title"]: row for row in marks["stories"]}
    found = [(story, by_id.get(str(story.id)) or by_title.get(story.title)) for story in stories]
    unmarked = [story.title for story, row in found if row is None]
    gone = {row["title"] for row in marks["stories"]} - {row["title"] for _, row in found if row}
    if unmarked or gone:
        raise Refused(f"the list doesn't fit this database: {len(unmarked)} Stories without a mark {unmarked[:3]}, {len(gone)} marks without a Story {sorted(gone)[:3]}")
    return found


class _CapReached(Exception):
    pass


class _Capped:
    """The model behind a hard cap. It counts calls, not picks: a pick is one to three."""

    def __init__(self, model: SynthesisProvider, limit: int) -> None:
        self.model, self.limit, self.calls, self.lock = model, limit, 0, threading.Lock()

    def complete(self, request: SynthesisRequest) -> str:
        with self.lock:
            if self.calls >= self.limit:
                raise _CapReached
            self.calls += 1
        return self.model.complete(request)


def _ask(model: SynthesisProvider, story: DatedStory, candidates: list[EarlierStory]) -> dict:
    try:
        picked = pick_earlier_story(model, story, candidates)
    except _CapReached:
        return {"outcome": "notAsked", "picked": None, "error": None}
    except UnusablePick as problem:
        return {"outcome": "unusable", "picked": None, "error": str(problem)}
    except Exception as problem:  # noqa: BLE001  one failed call is a row in the report, not the end of the run
        return {"outcome": "failed", "picked": None, "error": str(problem)[:200]}
    return {"outcome": "picked" if picked else "none", "picked": picked and str(picked.id), "error": None}


def _tally(rows: list[dict]) -> dict:
    count = {outcome: sum(1 for r in rows if r["outcome"] == outcome) for outcome in ("picked", "unusable", "failed", "notAsked")}
    right = sum(1 for r in rows if r["right"])
    continuing = [r for r in rows if r["continues"]]
    out_of_reach = sum(1 for r in continuing if not r["reachable"])
    if count["failed"] or count["notAsked"]:
        verdict = "incomplete"
    else:  # nine of ten picks right, and at least half of the marked ones found
        verdict = "met" if count["picked"] and right * 10 >= count["picked"] * 9 and right * 2 >= len(continuing) else "not met"
    return {
        "stories": len(rows), "picks": count["picked"], "right": right, "wrong": count["picked"] - right, "continuing": len(continuing), "found": right,
        "missed": len(continuing) - right - out_of_reach, "outOfReach": out_of_reach,
        "unusable": count["unusable"], "failed": count["failed"], "notAsked": count["notAsked"], "verdict": verdict,
    }


def measure(engine: Engine, model: SynthesisProvider, marks: dict, max_calls: int, part: str = "all") -> dict:
    marked = _marked_stories(engine, marks)
    affair_of = {str(story.id): mark["affair"] for story, mark in marked}
    asked: list[tuple[DatedStory, list[EarlierStory]]] = []
    rows = []
    for story, mark in marked:
        affair, in_part = mark["affair"], mark["part"]
        if part not in ("all", in_part):
            continue
        candidates = earlier_stories(engine, story.id)
        continues = [str(s.id) for s, m in marked if affair and m["affair"] == affair and s.firstSeenAt < story.firstSeenAt]
        near = {str(c.id) for c in candidates}
        rows.append({
            "id": str(story.id), "title": story.title, "firstSeen": f"{story.firstSeenAt:%Y-%m-%d}", "part": in_part, "affair": affair,
            "candidates": [{"id": str(c.id), "title": c.title, "similarity": round(c.similarity, 4)} for c in candidates],
            "continues": continues, "reachable": [i for i in continues if i in near], "outcome": "none", "picked": None, "error": None,
        })
        if candidates:
            asked.append((story, candidates))
    if not rows:
        raise Refused(f"no Story on the list is in part {part}")
    capped = _Capped(model, max_calls)
    with ThreadPoolExecutor(WORKERS) as pool:
        answers = list(pool.map(lambda pair: _ask(capped, *pair), asked))
    by_id = {row["id"]: row for row in rows}
    for (story, _), answer in zip(asked, answers):
        by_id[str(story.id)].update(answer)
    for row in rows:
        row["right"] = row["picked"] is not None and row["affair"] is not None and affair_of[row["picked"]] == row["affair"]
    return {
        "version": REPORT_VERSION, "maxCalls": max_calls, "callsAtMost": sum(len(listings(candidates)) for _, candidates in asked), "calls": capped.calls,
        "titles": {str(s.id): f"{s.title} ({s.firstSeenAt:%Y-%m-%d})" for s, _ in marked},
        "parts": {name: _tally(of_part) for name in PARTS if (of_part := [r for r in rows if r["part"] == name])}, "stories": rows,
    }


def render(report: dict) -> str:
    def link(row: dict, earlier: str) -> str:
        return f"- {report['titles'][row['id']]} -> {report['titles'][earlier]}"

    lines = [
        "# Thread acceptance", "",
        f"Provider `{report['provider']}`, model `{report['model']}`, extra body `{json.dumps(report['extraBody'], sort_keys=True)}`.", "",
        f"Calls: {report['calls']}, under a cap of {report['maxCalls']}. These Stories need {report['callsAtMost']} at most: one to three each, none without a candidate.",
    ]
    for name, t in report["parts"].items():
        rows = [r for r in report["stories"] if r["part"] == name]
        picked = [r for r in rows if r["picked"]]
        lines += [
            "", f"## {PARTS[name]}", "",
            f"- {t['stories']} Stories. The model connected {t['picks']}: {t['right']} right, {t['wrong']} wrong.",
            f"- {t['continuing']} are marked as continuing an earlier one: {t['found']} found, {t['missed']} missed, {t['outOfReach']} with none of its affair among the candidates.",
            f"- Unusable answers {t['unusable']}, failed calls {t['failed']}, not asked {t['notAsked']}.",
            f"- Nine of ten right and half found: **{t['verdict']}**. That rests on {t['picks']} picks and {t['continuing']} marked Stories, so one Story moves it a lot.",
        ]
        for title, links in (
            ("Right", [link(r, r["picked"]) for r in picked if r["right"]]),
            ("Wrong", [link(r, r["picked"]) for r in picked if not r["right"]]),
            ("Missed (the newest marked candidate is shown)", [link(r, r["reachable"][-1]) for r in rows if r["reachable"] and not r["right"]]),
            ("Not among the candidates (no model can find these)", [link(r, r["continues"][-1]) for r in rows if r["continues"] and not r["reachable"]]),
            ("Unusable or failed", [f"- {report['titles'][r['id']]}: {r['error']}" for r in rows if r["error"]]),
        ):
            lines += ["", f"### {title}", "", *(links or ["None."])]
    return "\n".join(lines) + "\n"


def run_command(args, settings: Settings | None = None) -> int:
    try:
        settings = settings or Settings()  # type: ignore[call-arg]
        url = clone_url(settings)
        model, identity, extra_body = named_synthesis(settings, args.max_calls)
        marks = read_marks(args.marks)
        engine = create_engine(url, connect_args={"options": "-c default_transaction_read_only=on"})
        try:
            report = {"provider": identity.provider, "model": identity.model, "extraBody": extra_body, **measure(engine, model, marks, args.max_calls, args.part)}
        finally:
            engine.dispose()
        write_report(args.out, report, render(report))
        for name, t in report["parts"].items():
            print(f"{name}: {t['picks']} picks, {t['right']} right; {t['found']} of {t['continuing']} found; {t['verdict']}")
        print(f"{report['calls']} calls, {report['callsAtMost']} at most without the cap; wrote {args.out}/report.md and report.json")
        return 0
    except (Refused, ValueError, OSError) as problem:
        print(f"refused: {problem}" if isinstance(problem, Refused) else f"failed: {problem}", file=sys.stderr)
        return 1
