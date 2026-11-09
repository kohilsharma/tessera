"""The public shapes of a Story and an Article: ports of `storyView.ts`, `articleView.ts` and `mayServeText`.

The article projection leaves out `analysisText` on purpose: only the Article detail serves body text, and
only through the Publisher's Terms Class (`may_serve_text`).
"""

from typing import Any

from tessera.db.models import Article, Publisher, Story


def to_public_story(story: Story, article_count: int, coverage_spectrum: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": story.id,
        "slug": story.slug,
        "title": story.title,
        "summary": story.summary,
        "category": story.category,
        "firstSeenAt": story.firstSeenAt,
        "lastSeenAt": story.lastSeenAt,
        # When membership last changed, beside firstSeenAt (when coverage began): two different clocks.
        "lastUpdatedAt": story.lastUpdatedAt,
        "articleCount": article_count,
        "coverageSpectrum": coverage_spectrum,
    }


def to_public_article(article: Article, publisher: Publisher) -> dict[str, Any]:
    return {
        "id": article.id,
        "title": article.title,
        "url": article.url,
        "publishedAt": article.publishedAt,
        "analysisTextMode": article.analysisTextMode,
        "publisher": {"id": publisher.id, "name": publisher.name, "domain": publisher.domain},
    }


def may_serve_text(terms_class: str, mode: str) -> bool:
    """CONTEXT.md "Terms Class": `licensed` clears every rung, `syndicated_excerpt` the feed excerpt alone, the rest nothing."""
    return terms_class == "licensed" or (terms_class == "syndicated_excerpt" and mode == "feed_excerpt")
