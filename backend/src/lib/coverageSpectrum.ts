import type { PublisherLeaning } from "../entities/Publisher";
import { leaningBandFor } from "./publisherLeaning";

export type CoverageBand = "left" | "centre" | "right";

export type CoverageSpectrum = {
  left: number;
  centre: number;
  right: number;
  unrated: number;
  total: number;
  blindspot: CoverageBand | null;
};

const BLINDSPOT_SHARE = 0.8;

export function buildCoverageSpectrum(
  articles: Array<{ publisher: { leaning: PublisherLeaning | null } }>,
): CoverageSpectrum {
  return buildCoverageSpectrumFromCounts(articles.map((article) => ({ leaning: article.publisher.leaning, count: 1 })));
}

export function buildCoverageSpectrumFromCounts(
  rows: Array<{ leaning: PublisherLeaning | null; count: number }>,
): CoverageSpectrum {
  const spectrum = { left: 0, centre: 0, right: 0, unrated: 0 };
  let total = 0;
  for (const { leaning, count } of rows) {
    total += count;
    if (!leaning) spectrum.unrated += count;
    else spectrum[leaningBandFor(leaning)] += count;
  }

  const ratedTotal = spectrum.left + spectrum.centre + spectrum.right;
  const dominant = (["left", "centre", "right"] as const)
    .map((band) => [band, spectrum[band]] as const)
    .sort(([, a], [, b]) => b - a)[0];

  return {
    ...spectrum,
    total,
    // A blindspot needs enough rated reporting to say something about the mix;
    // a mostly-unrated Story is an evidence gap, not a political finding.
    blindspot:
      ratedTotal >= 2 &&
      ratedTotal / total >= 0.5 &&
      (dominant[0] === "left" || dominant[0] === "right") &&
      dominant[1] / ratedTotal >= BLINDSPOT_SHARE
        ? dominant[0]
        : null,
  };
}
