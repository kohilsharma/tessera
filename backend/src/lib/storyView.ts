import type { Story } from "../entities/Story";
import type { CoverageSpectrum } from "./coverageSpectrum";

// The one public shape of a Story, shared by the Story routes and by Brief
// detail (chapter 04 item 5: a Brief is one Story plus the generation it
// froze, so its record says which Story). Kept beside the coverage spectrum it
// carries rather than inside either route that serves it.
export function toPublicStory(story: Story, articleCount: number, coverageSpectrum: CoverageSpectrum) {
  return {
    id: story.id,
    slug: story.slug,
    title: story.title,
    summary: story.summary,
    category: story.category,
    firstSeenAt: story.firstSeenAt,
    lastSeenAt: story.lastSeenAt,
    // When membership last changed, beside firstSeenAt (when coverage began):
    // two clocks that mean different things, so a reader can find what is new.
    lastUpdatedAt: story.lastUpdatedAt,
    articleCount,
    coverageSpectrum,
  };
}
