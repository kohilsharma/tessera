"""ADR-0018's fourth surface: the body of a page an RSS feed only teased, read by Mozilla Readability.

The extraction itself runs in `server/extract/readability.mjs` (the pinned `@mozilla/readability` and `linkedom` of the
reference), so its output is the reference's output byte for byte; this module only speaks the stdin/stdout JSON protocol.
Node has to be installed anyway for Next. One process per page: a run reads at most `MAX_EXTRACTION_ATTEMPTS` of them.
"""

import json
import subprocess
from pathlib import Path

CLI = Path(__file__).resolve().parents[3] / "extract" / "readability.mjs"
CLI_TIMEOUT_SECONDS = 60  # a 4 MB page parses in well under a second; this only bounds a hung process


class ExtractionError(Exception):
    """Readability could not read the page at all (the reference's `extractArticleText` throws); the message is Node's."""


def extract_article_text(html: str, url: str) -> str | None:
    """The page's article text, or None where it is shorter than the floor (a consent wall, a paywall stub, a nav skeleton)."""
    if not (CLI.parent / "node_modules").is_dir():
        raise RuntimeError(f"{CLI.parent}/node_modules is missing: run `npm ci` in server/extract")
    done = subprocess.run(
        ["node", str(CLI)], input=json.dumps({"html": html, "url": url}).encode(), capture_output=True,
        timeout=CLI_TIMEOUT_SECONDS, check=False,
    )
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        raise RuntimeError(f"readability CLI exited {done.returncode}: {done.stderr.decode(errors='replace')[:500]}") from None
    if "error" in answer:
        raise ExtractionError(answer["error"])
    return answer["text"]
