"""Port of `backend/src/ingestion/decodeEntities.ts`: the handful of entities real feeds carry, and nothing else.

An unknown named entity, or a numeric one naming nothing storable (past U+10FFFF, a lone surrogate, NUL), stays as written.
"""

import re

NAMED_ENTITIES = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'", "nbsp": " "}

# ASCII digits and letters only, as in JavaScript: Python's `\d` would also take other scripts' digits.
_DECIMAL = re.compile(r"&#([0-9]+);", re.ASCII)
_HEX = re.compile(r"&#x([0-9a-f]+);", re.ASCII | re.IGNORECASE)
_NAMED = re.compile(r"&([a-z]+);", re.ASCII | re.IGNORECASE)


def _code_point(code: int, whole: str) -> str:
    if code <= 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        return whole
    return chr(code)


def decode_entities(text: str) -> str:
    # `&amp;` is only ever replaced by the last pass, over a string the first two have already finished with.
    text = _DECIMAL.sub(lambda m: _code_point(int(m.group(1)), m.group(0)), text)
    text = _HEX.sub(lambda m: _code_point(int(m.group(1), 16), m.group(0)), text)
    return _NAMED.sub(lambda m: NAMED_ENTITIES.get(m.group(1).lower(), m.group(0)), text)
