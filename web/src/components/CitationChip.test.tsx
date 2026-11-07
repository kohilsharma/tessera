import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { render, screen } from "@testing-library/react";
import { CitationChip, citationLabel } from "@/components/CitationChip";

describe("CitationChip", () => {
  it("labels with the publisher and the day, never the evidence id", () => {
    render(<CitationChip evidenceId="A7" publisher="Reuters" publishedAt="2026-09-04T08:00:00Z" href="/x" />);
    const chip = screen.getByRole("link");
    expect(chip).toHaveTextContent(/^Reuters · 4 Sept?$/);
    expect(chip).not.toHaveTextContent("A7");
    expect(chip).toHaveAttribute("data-evidence-id", "A7");
  });

  it("renders the server pass in UTC, so the server's zone cannot mismatch the browser's", () => {
    const html = renderToString(
      <CitationChip evidenceId="A2" publisher="BBC News" publishedAt="2026-09-03T23:30:00Z" href="/x" />,
    );
    expect(html).toMatch(/BBC News · 3 Sept?</);
  });

  it("formats in the zone it is given", () => {
    // en-GB spells September "Sept" under newer ICU and "Sep" under older; the reference
    // does the same, so the month is matched loosely and the day exactly.
    expect(citationLabel("BBC", "2026-09-03T23:30:00Z", "Asia/Kolkata")).toMatch(/^BBC · 4 Sept?$/);
    expect(citationLabel("BBC", "2026-09-03T23:30:00Z", "UTC")).toMatch(/^BBC · 3 Sept?$/);
  });
});
