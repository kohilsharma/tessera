"""Port of `backend/src/ingestion/rss.ts`: RSS 2.0 and Atom 1.0 into feed items. RSS 1.0/RDF stays unsupported.

Tags are matched on the text after the last `:` of their name and never on a namespace URI, as the reference does, so a
`media:content` inside an Atom entry answers to `content` there and here.
"""

import re
from dataclasses import dataclass
from datetime import datetime

from tessera.ingestion.canonical_url import parse_url
from tessera.ingestion.decode_entities import decode_entities
from tessera.ingestion.xml_tree import Element, compress, parse
from tessera.lib.list_query import JS_WS_RUN, js_trim, parse_date

_SCRIPT_OR_STYLE = re.compile(r"<(script|style)\b[^>]*>[\s\S]*?</\1>", re.ASCII | re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")
_MARKUP_KEY = re.compile(r"^(?:[^:]+:)?(?:script|style)$", re.ASCII | re.IGNORECASE)


@dataclass(frozen=True)
class FeedItem:
    title: str
    link: str | None  # not yet canonicalized: that is the run's job
    published_at: datetime | None
    text: str | None  # markup stripped; None when the item carries no text at all


@dataclass(frozen=True)
class ParsedFeed:
    channel_title: str | None
    last_build_date: str | None  # RSS lastBuildDate or Atom updated, recorded as the run cursor
    items: list[FeedItem]


def text_of(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    trimmed = js_trim(value)
    return trimmed or None


def strip_html(html: str) -> str:
    """Tags out, then the entities that survive CDATA, then whitespace collapsed."""
    without_tags = _TAG.sub(" ", _SCRIPT_OR_STYLE.sub(" ", html))
    return js_trim(JS_WS_RUN.sub(" ", decode_entities(without_tags)))


def _parse_date(value: object) -> datetime | None:
    raw = text_of(value)
    return parse_date(raw) if raw else None


def _local(tag: str) -> str:
    return tag.split(":")[-1]


def _children(node: Element, name: str) -> list[Element]:
    return [child for child in node.children if isinstance(child, Element) and _local(child.tag) == name]


def _atom_text(node: Element | str, skip_markup: bool = False) -> str:
    if isinstance(node, str):
        return node
    parts = []
    for child in node.children:
        if skip_markup and isinstance(child, Element) and _MARKUP_KEY.match(child.tag):
            continue
        part = _atom_text(child, skip_markup)
        if part:
            parts.append(part)
    return " ".join(parts)


def _attr(node: Element, name: str) -> object:
    return (node.attrs or {}).get("@_" + name)


def _atom_value(node: Element | None) -> str | None:
    if node is None:
        return None
    kind = text_of(_attr(node, "type"))
    raw = _atom_text(node, kind == "xhtml")
    if not js_trim(raw):
        return None
    if kind in ("html", "text/html"):
        return strip_html(raw) or None
    return js_trim(JS_WS_RUN.sub(" ", raw))


def _atom_base(node: Element) -> str | None:
    attrs = node.attrs or {}
    return text_of(attrs.get("@_xml:base") if attrs.get("@_xml:base") is not None else attrs.get("@_base"))


def _resolve(href: str, base: str | None) -> str:
    if not base:
        return href
    url = parse_url(href, base)
    return url.href if url else href


def _parse_atom(xml: str, base_url: str | None) -> ParsedFeed:
    feed = next((node for node in parse(xml, attributes=True) if isinstance(node, Element) and _local(node.tag) == "feed"), None)
    if feed is None:
        raise ValueError("Not an RSS 2.0 or Atom 1.0 feed: no rss > channel or feed element")

    feed_base = _resolve(_atom_base(feed), base_url) if _atom_base(feed) else base_url
    items = []
    for entry in _children(feed, "entry"):
        entry_base = _resolve(_atom_base(entry), feed_base) if _atom_base(entry) else feed_base
        link = next((c for c in _children(entry, "link") if _is_alternate_html(c)), None)
        href = text_of(_attr(link, "href")) if link else None
        if href:
            link_base = _resolve(_atom_base(link), entry_base) if _atom_base(link) else entry_base
            resolved: str | None = _resolve(href, link_base)
        else:
            resolved = None
        content = _atom_value(next(iter(_children(entry, "content")), None))
        summary = _atom_value(next(iter(_children(entry, "summary")), None))
        published = _parse_date(_atom_value(next(iter(_children(entry, "published")), None)))
        if published is None:
            published = _parse_date(_atom_value(next(iter(_children(entry, "updated")), None)))
        items.append(FeedItem(
            title=_atom_value(next(iter(_children(entry, "title")), None)) or "",
            link=resolved,
            published_at=published,
            text=content if content is not None else summary,
        ))
    return ParsedFeed(
        channel_title=_atom_value(next(iter(_children(feed, "title")), None)),
        last_build_date=_atom_value(next(iter(_children(feed, "updated")), None)),
        items=items,
    )


def _is_alternate_html(link: Element) -> bool:
    rel = text_of(_attr(link, "rel"))
    declared = text_of(_attr(link, "type"))
    kind = js_trim(declared.split(";")[0]).lower() if declared is not None else None
    return (rel is None or rel == "alternate") and text_of(_attr(link, "href")) is not None and (
        kind is None or kind in ("text/html", "application/xhtml+xml")
    )


def parse_rss_feed(xml: str, base_url: str | None = None) -> ParsedFeed:
    document = compress(parse(xml, attributes=False))
    rss = document.get("rss")
    channel = rss.get("channel") if isinstance(rss, dict) else None
    if channel is None or channel == "":
        return _parse_atom(xml, base_url)
    channel_fields = channel if isinstance(channel, dict) else {}  # a text-only or repeated <channel> has no fields to read

    raw_items = channel_fields.get("item")
    items = []
    for raw in [] if raw_items is None else raw_items if isinstance(raw_items, list) else [raw_items]:
        item = raw if isinstance(raw, dict) else {}
        encoded, description = text_of(item.get("content:encoded")), text_of(item.get("description"))
        body = encoded if encoded is not None else description
        items.append(FeedItem(
            title=text_of(item.get("title")) or "",
            link=text_of(item.get("link")) or text_of(item.get("guid")),
            published_at=_parse_date(item.get("pubDate")) or _parse_date(item.get("dc:date")),
            text=None if body is None else strip_html(body) or None,
        ))
    return ParsedFeed(
        channel_title=text_of(channel_fields.get("title")),
        last_build_date=text_of(channel_fields.get("lastBuildDate")),
        items=items,
    )
