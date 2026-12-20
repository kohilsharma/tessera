"""`tessera embedding-calibrate` (PV-22, ADR-0045): what the four similarity knobs should be under a new embedding model.

Read-only over two clones of one snapshot: `--old` holds the vectors as stored, `--new` the same corpus after `tessera re-embed
--apply`. Each knob maps by quantile matching: the share of observations at or beyond its value under the old model is the share
the new value keeps under the new one. It proposes values in `DIR/report.md` and changes no setting.
"""

import argparse
import itertools
import random
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import ArgumentError
from sqlalchemy.engine import Engine

from tessera.clustering.config import review_threshold, similarity_threshold
from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import REFERENCE_DATABASE, Refused, refuse_reference_database
from tessera.embeddings.reembed import counts_by_model
from tessera.generation.config import NEAR_DUPLICATE_SIMILARITY
from tessera.lib.story_membership import accepted_membership_sql
from tessera.settings import Settings

SEARCH_PAIRS = 20_000
PAIR_SEED = 215  # fixed, so both clones are scored on the same pairs on every run
BAND_TOLERANCE = 0.02  # a band drifting further than this from `review_threshold`'s fixed width needs the founder
THRESHOLD_BOUNDS = (0.5, 0.98)  # outside these the founder decides (#215)


class Undefined(ValueError):
    """A share of 0 or 1 (or no observations) has no matching value: the knob sits outside what the corpus shows."""


@dataclass(frozen=True)
class Mapped:
    old_value: float
    new_value: float
    old_count: int  # observations at or beyond old_value, under the old model
    old_total: int
    new_count: int  # at or beyond new_value under the new model; more than the target when the new side ties
    new_total: int

    @property
    def old_share(self) -> float:
        return self.old_count / self.old_total

    @property
    def new_share(self) -> float:
        return self.new_count / self.new_total


def map_by_quantile(old: list[float], new: list[float], value: float, *, at_or_above: bool = True) -> Mapped:
    """The new value is the k-th most extreme new observation, k = ceil(old share x new count), so it admits at least the old share
    (exactly it when the lists are the same size and the new side has no ties). `at_or_above=False` is for a distance."""
    sign = 1 if at_or_above else -1
    old_signed, new_signed = sorted((sign * x for x in old), reverse=True), sorted((sign * x for x in new), reverse=True)
    count = sum(1 for x in old_signed if x >= sign * value)
    if not old_signed or not new_signed or count in (0, len(old_signed)):
        raise Undefined(f"{count} of {len(old_signed)} observations at or {'above' if at_or_above else 'below'} {value:g}; "
                        f"{len(new_signed)} under the new model")
    k = -(-count * len(new_signed) // len(old_signed))  # integer ceil: no float rounding at the boundary
    target = new_signed[k - 1]
    new_count = sum(1 for x in new_signed if x >= target)
    if new_count == len(new_signed):  # ties or a short new list admit every new observation: share 1 is undefined too
        raise Undefined(f"the {value:g} share {count} of {len(old_signed)} maps to every one of {len(new_signed)} new observations")
    return Mapped(value, sign * target, count, len(old_signed), new_count, len(new_signed))


# --- the observations -----------------------------------------------------------------------------------------------------

def best_centroid_similarities(engine: Engine) -> list[float]:
    """Each Article's highest similarity to any Story centroid: every Story, no recency filter, no index (an exact scan)."""
    with engine.connect() as conn:
        return list(conn.execute(text(
            'SELECT max(1 - (a.embedding <=> s.embedding)) FROM articles a CROSS JOIN stories s '
            'WHERE a.embedding IS NOT NULL AND s.embedding IS NOT NULL GROUP BY a.id'
        )).scalars())


def member_pair_similarities(engine: Engine) -> list[float]:
    """Every pair of accepted members of one Story, the pairs `near_duplicate_pairs` compares."""
    with engine.connect() as conn:
        return list(conn.execute(text(
            f'SELECT 1 - (a.embedding <=> b.embedding) FROM articles a JOIN articles b ON b."storyId" = a."storyId" AND b.id > a.id '
            f'WHERE {accepted_membership_sql("a")} AND {accepted_membership_sql("b")} '
            f'AND a.embedding IS NOT NULL AND b.embedding IS NOT NULL'
        )).scalars())


def embedded_ids(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        return {str(i) for i in conn.execute(text("SELECT id FROM articles WHERE embedding IS NOT NULL")).scalars()}


def draw_pairs(ids: list[str], count: int, seed: int) -> list[tuple[str, str]]:
    """Distinct unordered pairs of distinct Articles; all of them when there are no more than `count`."""
    if len(ids) * (len(ids) - 1) // 2 <= count:
        return list(itertools.combinations(ids, 2))
    rng, pairs = random.Random(seed), set()
    while len(pairs) < count:
        i, j = sorted(rng.sample(range(len(ids)), 2))
        pairs.add((ids[i], ids[j]))
    return sorted(pairs)


def pair_distances(engine: Engine, pairs: list[tuple[str, str]]) -> list[float]:
    with engine.connect() as conn:
        return list(conn.execute(text(
            'SELECT a.embedding <=> b.embedding FROM unnest(CAST(:l AS uuid[]), CAST(:r AS uuid[])) AS p(l, r) '
            'JOIN articles a ON a.id = p.l JOIN articles b ON b.id = p.r'
        ), {"l": [left for left, _ in pairs], "r": [right for _, right in pairs]}).scalars())


def one_model(engine: Engine, label: str) -> str:
    """A clone's single embedding model, refusing a partial re-embed: a mixed corpus gives a mixed distribution and no error."""
    articles = counts_by_model(engine)
    with engine.connect() as conn:
        centroids = set(conn.execute(text(
            'SELECT COALESCE("embeddingModel", \'unrecorded\') FROM stories WHERE embedding IS NOT NULL')).scalars())
    if len(articles) != 1 or not centroids <= set(articles):
        raise Refused(f"the {label} clone must hold one embedding model; Article vectors {articles}, Story centroids {sorted(centroids)} "
                      f"(finish `tessera re-embed --apply`, which recomputes the centroids)")
    return next(iter(articles))


# --- the calibration ------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Knob:
    name: str
    label: str
    where: str
    old_value: float
    mapped: Mapped | None  # None when undefined, with the reason in `undefined`
    undefined: str = ""


@dataclass(frozen=True)
class Calibration:
    old_model: str
    new_model: str
    knobs: list[Knob]
    distributions: dict[str, tuple[list[float], list[float]]]  # name -> (old, new)
    pairs_drawn: int
    flags: list[str]


def _knob(name: str, label: str, where: str, old: list[float], new: list[float], value: float, at_or_above: bool = True) -> Knob:
    try:
        return Knob(name, label, where, value, map_by_quantile(old, new, value, at_or_above=at_or_above))
    except Undefined as undefined:
        return Knob(name, label, where, value, None, str(undefined))


def calibrate(old: Engine, new: Engine) -> Calibration:
    old_model, new_model = one_model(old, "old"), one_model(new, "new")
    if old_model == new_model:
        raise Refused(f"both clones hold {old_model}: re-embed the new one with the chosen model first")
    threshold = similarity_threshold("")  # the code default: the live stack sets no CLUSTERING_SIMILARITY_THRESHOLD
    band_width = threshold - review_threshold(threshold)
    best = best_centroid_similarities(old), best_centroid_similarities(new)
    members = member_pair_similarities(old), member_pair_similarities(new)
    pairs = draw_pairs(sorted(embedded_ids(old) & embedded_ids(new)), SEARCH_PAIRS, PAIR_SEED)
    distances = pair_distances(old, pairs), pair_distances(new, pairs)
    knobs = [
        _knob("threshold", "Clustering similarity threshold", "`CLUSTERING_SIMILARITY_THRESHOLD`", *best, threshold),
        _knob("review_floor", "Pending-review floor", "`review_threshold()`", *best, review_threshold(threshold)),
        _knob("near_duplicate", "Near-duplicate floor", "`EVIDENCE_NEAR_DUPLICATE_SIMILARITY`", *members, NEAR_DUPLICATE_SIMILARITY),
        _knob("search_cutoff", "Semantic search cutoff (distance)", "`SEARCH_SEMANTIC_MAX_DISTANCE`", *distances, Settings.model_fields["search_semantic_max_distance"].default,
              at_or_above=False),
    ]
    by_name = {k.name: k.mapped for k in knobs}
    flags = []
    if (t := by_name["threshold"]) and not THRESHOLD_BOUNDS[0] <= t.new_value <= THRESHOLD_BOUNDS[1]:
        flags.append(f"the threshold maps to {t.new_value:.4f}, outside {THRESHOLD_BOUNDS[0]} to {THRESHOLD_BOUNDS[1]}: founder decision")
    if t and (f := by_name["review_floor"]) and abs(t.new_value - f.new_value - band_width) > BAND_TOLERANCE:
        flags.append(f"the review band maps to {t.new_value - f.new_value:.4f} wide, more than {BAND_TOLERANCE} off the fixed "
                     f"{band_width:g}: `review_threshold()` needs a founder decision")
    distributions = {"Highest similarity to a Story centroid": best, "Accepted member pair similarity": members,
                     "Sampled Article pair distance": distances}
    return Calibration(old_model, new_model, knobs, distributions, len(pairs), flags)


# --- the report -----------------------------------------------------------------------------------------------------------

def _deciles(values: list[float]) -> list[float]:
    """min, the nine deciles, max."""
    if len(values) < 2:
        return values * 11  # one value is every decile; none leaves the cells empty
    return [min(values), *statistics.quantiles(values, n=10, method="inclusive"), max(values)]


def render_report(result: Calibration, old_name: str, new_name: str) -> str:
    lines = [
        "# Embedding calibration", "",
        f"Old: `{old_name}` ({result.old_model}). New: `{new_name}` ({result.new_model}). Quantile matching: the share of observations "
        "at or beyond the old value under the old model is the share kept under the new one; the new value is the k-th most extreme "
        "new observation, k = ceil(old share x new count). Search pairs: "
        f"{result.pairs_drawn:,} distinct Article pairs, seed {PAIR_SEED}, the same in both clones.", "",
        "| Knob | Where | Old | New | Old: at or beyond / n | New: at or beyond / n |", "|---|---|---|---|---|---|",
    ]
    for k in result.knobs:
        if k.mapped is None:
            lines.append(f"| {k.label} | {k.where} | {k.old_value:g} | **undefined** | {k.undefined} | |")
            continue
        m = k.mapped
        lines.append(f"| {k.label} | {k.where} | {k.old_value:g} | **{m.new_value:.4f}** | {m.old_count:,} / {m.old_total:,} "
                     f"({m.old_share:.2%}) | {m.new_count:,} / {m.new_total:,} ({m.new_share:.2%}) |")
    lines += ["", "## Flags", ""] + ([f"- {flag}" for flag in result.flags] or ["None."])
    lines += ["", "## Deciles", "", "| Distribution | Model | n | min | " + " | ".join(f"p{p}" for p in range(10, 100, 10)) + " | max |",
              "|---|---|---|" + "---|" * 11]
    for name, (old, new) in result.distributions.items():
        for model, values in ((result.old_model, old), (result.new_model, new)):
            cells = [f"{v:.4f}" for v in _deciles(values)] or ["-"] * 11
            lines.append(f"| {name} | {model} | {len(values):,} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def _clone_url(raw: str):
    url = to_sqlalchemy_url(raw)
    refuse_reference_database(url)
    if url.database == REFERENCE_DATABASE:  # read-only, but the method is defined on clones: no override
        raise Refused(f"refusing the database named '{REFERENCE_DATABASE}': calibrate two restored clones")
    return url


def run_command(args: argparse.Namespace) -> int:
    try:
        old_url, new_url = _clone_url(args.old), _clone_url(args.new)
    except (Refused, ArgumentError) as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    old, new = create_engine(old_url), create_engine(new_url)
    try:
        result = calibrate(old, new)
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    finally:
        old.dispose()
        new.dispose()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(render_report(result, old_url.database, new_url.database))
    for k in result.knobs:
        print(f"{k.name}: " + (f"{k.old_value:g} -> {k.mapped.new_value:.4f}" if k.mapped else f"undefined ({k.undefined})"))
    for flag in result.flags:
        print(f"flag: {flag}")
    print(f"wrote {out / 'report.md'}")
    undefined = [k.name for k in result.knobs if k.mapped is None]
    if undefined:
        print(f"stopped: no mapping for {', '.join(undefined)}; the report says why", file=sys.stderr)
        return 1
    return 0
