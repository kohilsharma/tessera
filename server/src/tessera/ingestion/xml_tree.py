"""The slice of fast-xml-parser 4.5.7 that `backend/src/ingestion/rss.ts` depends on, as a scanner.

A feed is untrusted input and the reference reads it with a lenient scanner, not an XML parser: it never checks that a closing
tag matches, replaces entities with regexes after trimming, joins a CDATA block to the text beside it with no separator, and
leaves an entity it does not know exactly as written. A real parser (expat, lxml) would disagree on all four, so the scanner is
ported rule for rule. Differences kept on purpose: a DOCTYPE is skipped (its entity declarations are never expanded), and a
stray closing tag followed by more markup raises where the reference throws a TypeError.

Options the reference sets: `trimValues`, `parseTagValue: false`, `htmlEntities`, entity limits at fast-xml-parser's documented
defaults, `ignoreAttributes` (RSS) or `preserveOrder` with attributes (Atom).
"""

import re
from dataclasses import dataclass, field

from tessera.lib.list_query import JS_WHITESPACE, JS_WS, js_trim

MAX_NESTED_TAGS = 100
MAX_TOTAL_EXPANSIONS = 100_000

_WS = re.escape(JS_WHITESPACE)
_ATTRIBUTE = re.compile(rf"([^{_WS}=]+)[{_WS}]*(=[{_WS}]*(['\"])([\s\S]*?)\3)?")
_LAST_ENTITIES = [
    (re.compile(r"&(apos|#39|#x27);"), "'"),
    (re.compile(r"&(gt|#62|#x3E);"), ">"),
    (re.compile(r"&(lt|#60|#x3C);"), "<"),
    (re.compile(r"&(quot|#34|#x22);"), '"'),
]
_HTML_ENTITIES = [
    (re.compile(r"&(nbsp|#160);"), " "),
    (re.compile(r"&(cent|#162);"), "¢"),
    (re.compile(r"&(pound|#163);"), "£"),
    (re.compile(r"&(yen|#165);"), "¥"),
    (re.compile(r"&(euro|#8364);"), "€"),
    (re.compile(r"&(copy|#169);"), "©"),
    (re.compile(r"&(reg|#174);"), "®"),
    (re.compile(r"&(inr|#8377);"), "₹"),
]
_NUM_DEC = re.compile(r"&#([0-9]{1,7});")
_NUM_HEX = re.compile(r"&#x([0-9a-fA-F]{1,6});")
_AMP = re.compile(r"&(amp|#38|#x26);")


class XmlError(ValueError):
    """A document the reference's scanner also refuses."""


@dataclass
class Element:
    tag: str
    attrs: dict[str, str] | None = None
    children: list["Element | str"] = field(default_factory=list)


class _State:
    def __init__(self) -> None:
        self.expansions = 0


def _code_point(digits: str, base: int, prefix: str) -> str:
    value = int(digits, base)
    # A lone surrogate is kept, as `String.fromCodePoint` keeps it; whatever stores the text scrubs it (Node's driver would).
    return chr(value) if 0 <= value <= 0x10FFFF else f"{prefix}{digits};"


def _replace_entities(value: str, state: _State) -> str:
    if "&" not in value:
        return value
    for pattern, replacement in _LAST_ENTITIES:
        state.expansions += len(pattern.findall(value))
        value = pattern.sub(replacement, value)
    for pattern, replacement in _HTML_ENTITIES:
        state.expansions += len(pattern.findall(value))
        value = pattern.sub(replacement, value)
    state.expansions += len(_NUM_DEC.findall(value)) + len(_NUM_HEX.findall(value))
    if state.expansions > MAX_TOTAL_EXPANSIONS:
        raise XmlError(f"Entity expansion limit exceeded: {state.expansions} > {MAX_TOTAL_EXPANSIONS}")
    value = _NUM_DEC.sub(lambda m: _code_point(m.group(1), 10, "&#"), value)
    value = _NUM_HEX.sub(lambda m: _code_point(m.group(1), 16, "&#x"), value)
    return _AMP.sub("&", value)


def _tag_exp(xml: str, start: int, closing: str = ">") -> tuple[str, int] | None:
    """`tagExpWithClosingIndex`: the text up to the first unquoted closing character, with tabs turned into spaces."""
    boundary = ""
    out: list[str] = []
    for index in range(start, len(xml)):
        ch = xml[index]
        if boundary:
            if ch == boundary:
                boundary = ""
        elif ch in "\"'":
            boundary = ch
        elif ch == closing[0]:
            if len(closing) == 1 or xml[index + 1 : index + 2] == closing[1]:
                return "".join(out), index
        elif ch == "\t":
            ch = " "
        out.append(ch)
    return None


def _read_tag(xml: str, i: int) -> tuple[str, str, int]:
    found = _tag_exp(xml, i + 1)
    if found is None:
        raise XmlError("Cannot read properties of undefined (reading 'tagName')")
    exp, close = found
    separator = re.search(JS_WS, exp)
    name = exp
    if separator:
        name = exp[: separator.start()]
        exp = exp[separator.end() :].lstrip(JS_WHITESPACE)
    return name, exp, close


def _find_closing(xml: str, needle: str, start: int, message: str) -> int:
    index = xml.find(needle, start)
    if index == -1:
        raise XmlError(message)
    return index + len(needle) - 1


def _skip_doctype(xml: str, i: int) -> int:
    bracket, end = xml.find("[", i), xml.find(">", i)
    if bracket != -1 and (end == -1 or bracket < end):  # an internal subset: the declaration ends at "]" then ">"
        end = xml.find(">", max(xml.find("]", bracket), bracket))
    if end == -1:
        raise XmlError("Invalid DOCTYPE")
    return end


def _attributes(exp: str, state: _State) -> dict[str, str] | None:
    attrs: dict[str, str] = {}
    for match in _ATTRIBUTE.finditer(exp):
        name, value = match.group(1), match.group(4)
        if value is not None:  # no allowBooleanAttributes: a bare name is dropped
            attrs["@_" + name] = _replace_entities(js_trim(value), state)
    return attrs or None


def parse(xml: str, *, attributes: bool) -> list[Element | str]:
    """The top-level nodes of `xml`: elements, plus text outside any element is dropped as in the reference."""
    xml = re.sub(r"\r\n?", "\n", xml)
    state = _State()
    root = Element("!xml")
    current: Element | None = root
    stack: list[Element | None] = []
    text = ""

    def flush(node: Element | None, chunk: str) -> str:
        if chunk and node is not None:
            value = js_trim(chunk)
            if value:
                node.children.append(_replace_entities(value, state))
        return ""

    def add(node: Element | None, child: Element) -> None:
        if node is None:
            raise XmlError("Cannot read properties of undefined (reading 'addChild')")
        node.children.append(child)

    i = 0
    while i < len(xml):
        ch = xml[i]
        if ch != "<":
            text += ch
            i += 1
            continue
        nxt = xml[i + 1 : i + 2]
        if nxt == "/":
            close = _find_closing(xml, ">", i, "Closing Tag is not closed.")
            text = flush(current, text)
            current = stack.pop() if stack else None
            text = ""
            i = close
        elif nxt == "?":
            found = _tag_exp(xml, i + 1, "?>")
            if found is None:
                raise XmlError("Pi Tag is not closed.")
            exp, close = found
            text = flush(current, text)
            separator = re.search(JS_WS, exp)
            pi = Element(exp[: separator.start()] if separator else exp)
            pi.children.append("")
            add(current, pi)
            i = close + 1
        elif xml.startswith("!--", i + 1):
            i = _find_closing(xml, "-->", i + 4, "Comment is not closed.")
        elif xml.startswith("!D", i + 1):
            # shortcut: the reference reads DOCTYPE entity declarations; here none is expanded. Revisit if a curated feed needs one.
            i = _skip_doctype(xml, i)
        elif xml.startswith("![", i + 1):
            close = _find_closing(xml, "]]>", i, "CDATA is not closed.") - 2
            text = flush(current, text)
            if current is not None:
                current.children.append(xml[i + 9 : close])  # CDATA is neither trimmed nor entity-decoded
            i = close + 2
        else:
            name, exp, close = _read_tag(xml, i)
            if current is not None and text and current.tag != "!xml":
                text = flush(current, text)
            self_closing = len(exp) > 0 and exp.rfind("/") == len(exp) - 1
            if self_closing:
                if name.endswith("/"):
                    name = name[:-1]
                    exp = name
                else:
                    exp = exp[:-1]
            node = Element(name)
            if attributes and name != exp:
                node.attrs = _attributes(exp, state)
            if self_closing:
                add(current, node)
            else:
                if len(stack) > MAX_NESTED_TAGS:
                    raise XmlError("Maximum nested tags exceeded")
                stack.append(current)
                add(current, node)
                current = node
            text = ""
            i = close
        i += 1
    return root.children


def compress(children: list[Element | str]) -> dict[str, object]:
    """fast-xml-parser's non-ordered output: a repeated tag becomes a list, an element with only text becomes a string."""
    obj: dict[str, object] = {}
    joined: str | None = None
    for child in children:
        if isinstance(child, str):
            joined = child if joined is None else joined + child
            continue
        value: object = compress(child.children)
        if isinstance(value, dict):
            if len(value) == 1 and "#text" in value:
                value = value["#text"]
            elif not value:
                value = ""
        if child.tag in obj:
            held = obj[child.tag]
            if not isinstance(held, list):
                held = obj[child.tag] = [held]
            held.append(value)
        else:
            obj[child.tag] = value
    if joined:
        obj["#text"] = joined
    return obj
