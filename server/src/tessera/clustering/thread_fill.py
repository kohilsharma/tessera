"""`tessera fill-threads` (S05-02, #275): short headlines, Grave marks and Threads for the Stories that were there before the pass made them.

Oldest first, so that Threads grow in order. Each Story is stored as it is answered, so a run that stops, at its cap or by hand, goes on from
there the next time. It costs money: one naming call per Story without a Grave mark, and one to three for its Thread. No Story is renamed.
"""

import sys

from sqlalchemy import Row, create_engine, text
from sqlalchemy.engine import Engine

from tessera.clustering.naming import ask_for_name, parse_label, write_label
from tessera.clustering.threads import DatedStory, ask_and_join, askable_story_sql, curated_story_sql, earlier_stories, listings
from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import Refused, refuse_reference_database
from tessera.lib.story_membership import accepted_membership_sql
from tessera.settings import Settings
from tessera.synthesis.capped import CallCapReached, CountedSynthesis, named_synthesis

# So many failures in a row mean the provider is down, and each one can take its whole timeout.
GIVE_UP_AFTER = 5
# What a pick can need (`listings`). It is stored whole or not at all, so a smaller cap could spend on one Story again and again.
CALLS_PER_PICK = 3


def unfinished(engine: Engine) -> list[Row]:
    with engine.connect() as conn:
        return list(conn.execute(text(
            'SELECT * FROM (SELECT s."id", s."title", s."firstSeenAt", m.headlines, '
            f's."grave" IS NULL AND cardinality(m.headlines) > 0 AND NOT {curated_story_sql("s")} AS unlabelled, COALESCE({askable_story_sql("s")}, false) AS unasked '
            'FROM "stories" s CROSS JOIN LATERAL (SELECT ARRAY(SELECT a."title" FROM "articles" a '
            f'WHERE a."storyId" = s."id" AND {accepted_membership_sql("a")} ORDER BY a."publishedAt", a."id") AS headlines) m) story '
            'WHERE unlabelled OR unasked ORDER BY "firstSeenAt", "id"')))


def calls_at_most(engine: Engine, stories: list[Row]) -> int:
    offered = [earlier_stories(engine, s.id) for s in stories if s.unasked]
    return sum(1 for s in stories if s.unlabelled) + sum(len(listings(candidates)) for candidates in offered if candidates)


def fill(engine: Engine, model: CountedSynthesis, stories: list[Row]) -> tuple[int, Exception | None]:
    """How many answers failed, and the last failure if so many came in a row that it gave up. `CallCapReached` is the caller's."""
    failed = in_a_row = 0

    def label(story: Row) -> None:
        answer = ask_for_name(model, story.headlines)
        with engine.begin() as conn:
            write_label(conn, story.id, parse_label(answer, story.headlines))

    for story in stories:
        steps = [lambda: label(story)] if story.unlabelled else []
        if story.unasked:
            steps.append(lambda: ask_and_join(engine, model, DatedStory(story.id, story.title, story.firstSeenAt)))
        for step in steps:
            calls = model.calls
            try:
                step()
                if model.calls > calls:  # a Story without an earlier one near it is answered without the provider
                    in_a_row = 0
            except Exception as problem:  # noqa: BLE001  the Story stays open for the next run
                failed, in_a_row = failed + 1, in_a_row + 1
                if in_a_row == GIVE_UP_AFTER:
                    return failed, problem
    return failed, None


def run_command(args, settings: Settings | None = None) -> int:
    try:
        settings = settings or Settings()  # type: ignore[call-arg]
        url = to_sqlalchemy_url(settings.database_url)
        refuse_reference_database(url)
        if 0 < args.max_calls < CALLS_PER_PICK:
            raise Refused(f"--max-calls must be 0 or at least {CALLS_PER_PICK}: one Story can need that many")
        provider, identity, _ = named_synthesis(settings, args.max_calls)
    except (Refused, ValueError) as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    engine = create_engine(url)
    try:
        stories = unfinished(engine)
        print(f"{len(stories)} Stories to fill, {calls_at_most(engine, stories)} calls at most to {identity.model} at {identity.provider}")
        if args.max_calls == 0:
            return 0
        model = CountedSynthesis(provider, args.max_calls)
        failed, gave_up, capped = 0, None, False
        try:
            failed, gave_up = fill(engine, model, stories)
        except CallCapReached:
            capped = True
        left = len(unfinished(engine))
        print(f"{model.calls} calls{', stopped at the cap' if capped else f', {failed} failed'}; {left} Stories left" + (". Run it again to go on." if left else "."))
        if gave_up is not None:
            print(f"stopped: {GIVE_UP_AFTER} failures in a row, the last one: {gave_up}", file=sys.stderr)
            return 1
        return 0
    finally:
        engine.dispose()
