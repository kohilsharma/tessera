import { describe, expect, it } from "vitest";
import { buildCoverageSpectrum, buildCoverageSpectrumFromCounts } from "../src/lib/coverageSpectrum";

const article = (leaning: "left" | "lean_left" | "center" | "lean_right" | "right" | null) => ({
  publisher: { leaning },
});

describe("coverage spectrum", () => {
  it("keeps grouped Article counts weighted without expanding reporting rows", () => {
    expect(buildCoverageSpectrumFromCounts([
      { leaning: "left", count: 800_000 },
      { leaning: "lean_left", count: 100_000 },
      { leaning: "center", count: 100_000 },
      { leaning: null, count: 1_000_000 },
    ])).toEqual({ left: 900_000, centre: 100_000, right: 0, unrated: 1_000_000, total: 2_000_000, blindspot: "left" });
  });

  it("counts accepted Articles by the collapsed leaning band and keeps unrated coverage visible", () => {
    expect(
      buildCoverageSpectrum([
        article("left"),
        article("lean_left"),
        article("center"),
        article("lean_right"),
        article("right"),
        article(null),
      ]),
    ).toEqual({ left: 2, centre: 1, right: 2, unrated: 1, total: 6, blindspot: null });
    expect(buildCoverageSpectrumFromCounts([
      { leaning: "left", count: 1 }, { leaning: "lean_left", count: 1 },
      { leaning: "center", count: 1 }, { leaning: "lean_right", count: 1 },
      { leaning: "right", count: 1 }, { leaning: null, count: 1 },
    ])).toEqual({ left: 2, centre: 1, right: 2, unrated: 1, total: 6, blindspot: null });
  });

  it("keeps empty and fully unrated grouped reporting explicit", () => {
    expect(buildCoverageSpectrumFromCounts([])).toEqual({ left: 0, centre: 0, right: 0, unrated: 0, total: 0, blindspot: null });
    expect(buildCoverageSpectrum([])).toEqual({ left: 0, centre: 0, right: 0, unrated: 0, total: 0, blindspot: null });
    expect(buildCoverageSpectrumFromCounts([{ leaning: null, count: 7 }])).toEqual({ left: 0, centre: 0, right: 0, unrated: 7, total: 7, blindspot: null });
  });

  it("keeps the 80% dominance and 50% rated-share boundaries inclusive", () => {
    expect(buildCoverageSpectrumFromCounts([
      { leaning: "right", count: 8 }, { leaning: "left", count: 2 }, { leaning: null, count: 10 },
    ])).toEqual({ left: 2, centre: 0, right: 8, unrated: 10, total: 20, blindspot: "right" });
    expect(buildCoverageSpectrumFromCounts([
      { leaning: "right", count: 8 }, { leaning: "left", count: 2 }, { leaning: null, count: 11 },
    ]).blindspot).toBeNull();
    expect(buildCoverageSpectrumFromCounts([
      { leaning: "right", count: 7 }, { leaning: "left", count: 3 },
    ]).blindspot).toBeNull();
    expect(buildCoverageSpectrumFromCounts([
      { leaning: "center", count: 8 }, { leaning: "left", count: 2 },
    ]).blindspot).toBeNull();
    expect(buildCoverageSpectrumFromCounts([{ leaning: "left", count: 1 }]).blindspot).toBeNull();
  });

  it("calls out a one-sided rated corpus", () => {
    expect(buildCoverageSpectrum([article("left"), article("lean_left"), article("left"), article(null)])).toMatchObject({
      left: 3,
      unrated: 1,
      total: 4,
      blindspot: "left",
    });
  });

  it("does not turn a mostly-unrated corpus into a political finding", () => {
    expect(buildCoverageSpectrum([article("left"), article(null), article(null), article(null)])).toMatchObject({
      blindspot: null,
    });
  });

  it("does not call unrated coverage a blindspot", () => {
    expect(buildCoverageSpectrum([article(null), article(null)])).toMatchObject({
      unrated: 2,
      blindspot: null,
    });
  });

  it("does not call centre-heavy coverage a blindspot", () => {
    expect(buildCoverageSpectrum([article("center"), article("center"), article("center")])).toMatchObject({
      blindspot: null,
    });
  });
});
