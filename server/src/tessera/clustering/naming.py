"""Port of `backend/src/clustering/naming.ts` (#51): a step that isn't deterministic and is allowed to fail quietly, like the Thread pick (`threads.py`).

Re-running a pass reproduces membership but not titles: a model names each *new* Story once. Naming never runs for a Story that
already exists, so nothing an operator is looking at is renamed underneath them. A cluster with a medoid title is a worse-labelled
Story, not a broken one, so every failure lands back on the medoid title and the default category.

The same answer carries the Story's label (S05-02): a short headline, and whether the Story is Grave. Each is judged apart from the title.
"""

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from tessera.clustering.config import SHORT_HEADLINE_MAX_LENGTH, SHORT_HEADLINE_WORDS, STORY_NAME_MAX_LENGTH, STORY_NAMING_TIMEOUT_MS
from tessera.lib.encoding import utf16_len
from tessera.lib.list_query import JS_WHITESPACE, JS_WS_RUN
from tessera.lib.model_json import parse_model_object
from tessera.lib.story_read import STORY_CATEGORIES
from tessera.synthesis import SynthesisProvider, SynthesisRequest

log = logging.getLogger("tessera.clustering")

# Only headlines go to the provider: Article bodies are internal-only (ADR-0018) and naming does not need them. Eight of them: past
# that a cluster's extra headlines restate the same event and only cost tokens.
MAX_HEADLINES = 8
# The prompt asks for 90; naming *accepts* up to STORY_NAME_MAX_LENGTH, because refusing a good 95-character title in favour of the
# medoid's makes the Story worse to serve a rule nobody reads.
ASKED_TITLE_LENGTH = 90

SYSTEM = "You name clusters of news reporting for a news analysis system. Answer with a JSON object only."


# Any of these in an accepted headline makes a Story Grave, whatever the model says. Words that usually mean something else in the news
# (a price crash, a labour strike, a senator who blasts a bill) are left to the model.
GRAVE_WORDS = re.compile(
    r"\b(?:kill(?:s|ed|ing|ings)?|dead|deadly|deaths?|die[sd]?|dying|fatal(?:ly|ity|ities)?|casualt(?:y|ies)|bod(?:y|ies) found|mourn(?:s|ed|ing|ers)?|funerals?|"
    r"murder(?:s|ed|er|ers)?|homicides?|manslaughter|massacres?|genocide|assassinat(?:e[sd]?|ion|ions)|execut(?:ed|ions?)|suicides?|"
    r"attack(?:s|ed|er|ers|ing)?|terror(?:ism|ists?)?|shootings?|shot|gunm[ae]n|stabb(?:ed|ings?)|hostages?|kidnap\w*|abduct\w*|rap(?:ed|ists?)|"
    r"(?<!trade )(?<!price )(?<!tariff )wars?|warfare|invasion|invade[sd]?|air ?strikes?|(?:drone|missile) strikes?|missiles?|bomb(?:s|ed|er|ers|ing|ings)?|shelling|"
    r"explosions?|explode[sd]?|blast|disasters?|catastroph(?:e|ic)|earthquakes?|quakes?|tsunamis?|hurricanes?|typhoons?|cyclones?|tornado(?:es)?|"
    r"flood(?:s|ed|ing)?|landslides?|avalanches?|wildfires?|shipwrecks?|derail(?:s|ed|ment)|famines?)\b", re.IGNORECASE)

# A run of letters and digits, with the dots, apostrophes and thousands commas inside it: `U.S`, `Trump's`, `1,200`, `3.5`.
_TOKEN = re.compile(r"[^\W_]+(?:[.'][^\W_]+|(?<=\d),(?=\d)[^\W_]+)*")
_NUMBER_WORDS = {word: str(n) for n, word in enumerate((
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split(), 1)}
_NUMBER_WORDS |= {word: str(n * 10) for n, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_AMOUNTS = {"dozen", "dozens", "hundred", "hundreds", "thousand", "thousands", "million", "millions", "billion", "billions", "trillion", "trillions", "k", "m", "mn", "bn", "tn", "trn"}


@dataclass(frozen=True)
class StoryName:
    title: str
    category: str


@dataclass(frozen=True)
class StoryLabel:
    shortHeadline: str | None
    grave: bool


def story_slug(title: str, medoid_id: uuid.UUID | str) -> str:
    stem = unicodedata.normalize("NFKD", title.lower())
    stem = re.sub(r"[^a-z0-9]+", "-", stem)
    stem = re.sub(r"^-+|-+$", "", stem)[:60]
    stem = re.sub(r"-+$", "", stem)
    # The medoid's id keeps the slug unique whatever the model answers, and no two Stories share a medoid Article.
    return f"{stem or 'story'}-{str(medoid_id)[:8]}"


def prompt_for(headlines: list[str]) -> str:
    return "\n".join([
        "These headlines all report the same event:",
        *[f"- {headline}" for headline in headlines[:MAX_HEADLINES]],
        "",
        'Answer with {"title": string, "category": string, "shortHeadline": string, "grave": boolean}.',
        f"title: a neutral headline naming the event itself, at most {ASKED_TITLE_LENGTH} characters, no publisher name and no opinion.",
        f"category: exactly one of {', '.join(STORY_CATEGORIES)}.",
        f"shortHeadline: the event in {SHORT_HEADLINE_WORDS[0]} to {SHORT_HEADLINE_WORDS[-1]} words, at most {SHORT_HEADLINE_MAX_LENGTH} characters, with capitals only "
        "for the first word and for names. Its first word, every name and every number must stand in the headlines above, spelled the same way.",
        "grave: true if the event is about deaths, attacks, war or a disaster, otherwise false.",
    ])


def parse_name(answer: str) -> StoryName | None:
    parsed = parse_model_object(answer)
    if not parsed:
        return None
    title, category = parsed.get("title"), parsed.get("category")
    trimmed = JS_WS_RUN.sub(" ", title).strip(JS_WHITESPACE) if isinstance(title, str) else ""
    if trimmed == "" or utf16_len(trimmed) > STORY_NAME_MAX_LENGTH:
        return None
    # The vocabulary is closed (stories_category_check). An invented category is not repaired into a neighbour: the whole answer goes
    # back and a Story is never half a model's judgement and half ours.
    if not isinstance(category, str) or category not in STORY_CATEGORIES:
        return None
    return StoryName(trimmed, category)


def _tokens(text: str) -> list[str]:
    """The words two spellings share: `U.S.` is `US`, `Trump's` is `Trump`, `1,200` is `1200`, `three` is `3`."""
    found = []
    for token in _TOKEN.findall(unicodedata.normalize("NFKC", text).replace("\u2019", "'")):
        token = re.sub(r"'s$", "", token, flags=re.IGNORECASE).replace(",", "")
        if not any(c.isdigit() for c in token):
            token = _NUMBER_WORDS.get(token.lower(), token.replace(".", ""))
        found.append(token)
    return found


def _is_supported(short: str, headlines: list[str]) -> bool:
    """Whether each capitalised word and number of `short` stands in one of the headlines, and with a capital there too: "may" doesn't say May.
    The first word has its capital from standing first, so it and a number stand in any case. `US` and `WHO` have to stand in capitals: neither
    "told us" nor "Who won?" names them. From four letters on one capital is enough, as British papers write Nato."""
    theirs = {token for headline in headlines for token in _tokens(headline)}
    spelled, capitalised = {t.casefold() for t in theirs}, {t.casefold() for t in theirs if t != t.lower()}

    def stands(n: int, token: str) -> bool:
        if len(token) > 1 and token.isupper():
            return token in theirs or (len(token) > 3 and token.casefold() in capitalised)
        any_case = n == 0 or len(token) == 1 or token == token.lower() or any(c.isdigit() for c in token)
        return token.casefold() in (spelled if any_case else capitalised)

    return all(stands(n, t) for n, t in enumerate(_tokens(short)) if t != t.lower() or any(c.isdigit() for c in t) or t in _AMOUNTS)


def parse_label(answer: str, headlines: list[str]) -> StoryLabel:
    """`headlines` are the Story's accepted ones. A short headline that breaks a rule is empty; anything but a plain `false` is Grave."""
    parsed = parse_model_object(answer) or {}
    raw = parsed.get("shortHeadline")
    short = JS_WS_RUN.sub(" ", raw).strip(JS_WHITESPACE) if isinstance(raw, str) else ""
    usable = len(short.split(" ")) in SHORT_HEADLINE_WORDS and utf16_len(short) <= SHORT_HEADLINE_MAX_LENGTH and _is_supported(short, headlines)
    grave = parsed.get("grave") is not False or any(GRAVE_WORDS.search(headline) for headline in headlines)
    return StoryLabel(short if usable else None, grave)


def ask_for_name(namer: SynthesisProvider, headlines: list[str]) -> str:
    return namer.complete(SynthesisRequest(
        task="story_name", system=SYSTEM, prompt=prompt_for(headlines), json=True, max_tokens=200, timeout_ms=STORY_NAMING_TIMEOUT_MS,
        repeatable=True,  # no pass asks a second time: the Story keeps its medoid title
    ))


def write_label(conn: Connection, story_id: uuid.UUID, label: StoryLabel) -> None:
    conn.execute(text('UPDATE "stories" SET "shortHeadline" = :short, "grave" = :grave WHERE "id" = :id'),
                 {"id": story_id, "short": label.shortHeadline, "grave": label.grave})


def name_new_story(engine: Engine, namer: SynthesisProvider, story_id: uuid.UUID, medoid_id: uuid.UUID, headlines: list[str]) -> StoryName | None:
    """One call per newly created Story, made after its transaction has committed: a model call inside the seeding transaction would
    hold row locks on every member for the length of a network round trip. A failed call leaves the label empty, which reads as Grave."""
    try:
        answer = ask_for_name(namer, headlines)
        named = parse_name(answer)
        with engine.begin() as conn:
            write_label(conn, story_id, parse_label(answer, headlines))
            if named is not None:
                conn.execute(
                    text('UPDATE "stories" SET "title" = :title, "slug" = :slug, "category" = :category WHERE "id" = :id'),
                    {"id": story_id, "title": named.title, "slug": story_slug(named.title, medoid_id), "category": named.category},
                )
        if named is None:
            log.warning("[clustering] story %s keeps its medoid title: unusable naming answer", story_id)
        return named
    except Exception as exc:  # noqa: BLE001  includes the timeout: any failure keeps the medoid title
        log.warning("[clustering] story %s keeps its medoid title: %s", story_id, exc)
        return None
