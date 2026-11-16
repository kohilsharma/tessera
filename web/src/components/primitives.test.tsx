import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CoverageSpectrum, Leaning, LeaningAttribution } from "./primitives";

describe("shared primitives", () => {
  it("labels spectrum bands and an overwhelming rated side", () => {
    render(<CoverageSpectrum spectrum={{ left: 4, centre: 0, right: 0, unrated: 1, total: 5, blindspot: "left" }} />);

    expect(screen.getByRole("img", { name: /4 left, 0 centre, 0 right; 1 unrated/i })).toBeInTheDocument();
    expect(screen.getByText(/Blindspot: overwhelmingly left-leaning coverage/)).toBeInTheDocument();
    // The attribution is lifted out of the spectrum (chapter 04 item 7): a page states it once.
    expect(screen.queryByText(/AllSides Media Bias Ratings/)).not.toBeInTheDocument();
  });

  it("says an all-unrated Story has no rated coverage rather than drawing an empty bar", () => {
    render(<CoverageSpectrum spectrum={{ left: 0, centre: 0, right: 0, unrated: 3, total: 3, blindspot: null }} />);
    expect(screen.getByText("No rated coverage yet (3 Articles)")).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("never shows a rating without its rater, and states no licence for an unrated Publisher", () => {
    const source = { name: "AllSides", attribution: "AllSides Media Bias Ratings™.", url: "https://a.example", licence: "CC BY-NC 4.0", licenceUrl: "https://l.example" };
    const { unmount } = render(
      <>
        <Leaning leaning={{ rating: "lean_left", label: "Lean Left", band: "left", source }} />
        <LeaningAttribution sources={[source, source]} />
      </>,
    );
    expect(screen.getByText("Lean Left")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "AllSides media bias ratings" })).toHaveAttribute("href", "https://a.example");
    expect(screen.getAllByRole("link", { name: "CC BY-NC 4.0" })).toHaveLength(1); // two sources, one credit
    unmount();
    render(<><Leaning leaning={null} /><LeaningAttribution sources={[]} /></>);
    expect(screen.getByText("No published rating")).toBeInTheDocument();
    expect(screen.queryByText(/CC BY-NC/)).not.toBeInTheDocument();
  });
});

it("opens the full rating credit without adding it to the Article row", async () => {
  const { default: userEvent } = await import("@testing-library/user-event");
  const source = { name: "AllSides", attribution: "AllSides Media Bias Ratings credit", url: "https://a.example", licence: "CC BY-NC 4.0", licenceUrl: "https://l.example" };
  render(<Leaning leaning={{ rating: "lean_left", label: "Lean Left", band: "left", source }} credit />);
  expect(screen.queryByText(source.attribution)).not.toBeInTheDocument();
  const trigger = screen.getByRole("button", { name: "AllSides media bias ratings" });
  expect(trigger).not.toHaveAttribute("href");
  trigger.focus();
  await userEvent.keyboard(" ");
  expect(await screen.findByText(source.attribution)).toBeVisible();
  expect(screen.getByRole("link", { name: source.licence })).toHaveAttribute("href", source.licenceUrl);
});
