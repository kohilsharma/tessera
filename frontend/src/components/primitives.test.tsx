import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CitationChip, CoverageSpectrum, RefusedState } from "./primitives";

describe("shared primitives", () => {
  it("renders the refused state and a citation chip", () => {
    render(
      <>
        <RefusedState role="Admin" />
        <CitationChip evidenceId="A1" publisher="Example" publishedAt="2026-09-04T00:00:00Z" href="/articles/1" />
      </>,
    );

    expect(screen.getByRole("alert", { name: /restricted/i })).toBeInTheDocument();
    // DESIGN.md §8: the label is `Publisher · 4 Sep`, and the evidence id rides in
    // the attribute rather than the visible text.
    const chip = screen.getByRole("link", { name: /Example · 4 Sep/ });
    expect(chip).toHaveAttribute("href", "/articles/1");
    expect(chip).toHaveAttribute("data-evidence-id", "A1");
  });

  it("states the visible and total rows in a bounded list", async () => {
    const { EntryList } = await import("./uiStates");
    render(
      <EntryList total={31}>
        <li>One</li>
        <li>Two</li>
        <li>Three</li>
        <li>Four</li>
        <li>Five</li>
      </EntryList>,
    );

    expect(screen.getByText("Showing 5 of 31")).toBeInTheDocument();
    expect(screen.getByRole("list")).toBeInTheDocument();
  });

  it("labels spectrum bands and an overwhelming rated side", () => {
    render(<CoverageSpectrum spectrum={{ left: 4, centre: 0, right: 0, unrated: 1, total: 5, blindspot: "left" }} />);

    expect(screen.getByRole("img", { name: /4 left, 0 centre, 0 right; 1 unrated/i })).toBeInTheDocument();
    expect(screen.getByText(/Blindspot: overwhelmingly left-leaning coverage/)).toBeInTheDocument();
    // The attribution is lifted out of the spectrum (chapter 04 item 7): a page
    // states it once, so the component itself no longer carries it.
    expect(screen.queryByText(/AllSides Media Bias Ratings/)).not.toBeInTheDocument();
  });
});
