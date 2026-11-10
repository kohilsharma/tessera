// Ported from frontend/src/components/timelineRegister.test.tsx (S01-11).
import { nav } from "@/test/navigation";
import { describe, expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TimelineRegister, TimelineTooltip } from "@/components/timelineRegister";
import type { Timeline } from "@/api/client";
import { renderWithProviders as renderBase } from "@/test/renderWithProviders";
import { useSearchParams } from "next/navigation";
import type { ReactElement } from "react";

// The reference's MemoryRouter route, on the mocked next/navigation: the address is set before the render.
function renderWithProviders(ui: ReactElement, { route = "/" }: { route?: string; path?: string } = {}) {
  const url = new URL(route, "https://tessera.test");
  nav.pathname = url.pathname;
  nav.search = url.search.slice(1);
  return renderBase(ui);
}

function useLocationSearch(): string {
  const search = useSearchParams().toString();
  return search ? `?${search}` : "";
}

// Chapter 05 item 1's own checks, on the component both views draw. jsdom cannot
// measure a Recharts bar (no canvas, no ResizeObserver — the chart draws nothing),
// so what is held to account is everything around the drawing: the tooltip as real
// text, the hidden radios that are the keyboard way in, and what picking a period
// does to the list and the URL beneath.

const publisher = { id: "p1", name: "Meridian Wire", domain: "meridianwire.example" };

const point = (id: string, title: string, publishedAt: string) => ({
  id,
  title,
  url: `https://meridianwire.example/${id}`,
  publishedAt,
  analysisTextMode: "feed_excerpt" as const,
  publisher,
  storyId: "s1",
});

const timeline: Timeline = {
  from: "2026-01-05T00:00:00Z",
  to: "2026-01-19T00:00:00Z",
  granularity: "week",
  points: [
    point("a1", "Alliance moves to fabrication", "2026-01-05T00:00:00Z"),
    point("a2", "Second fab site shortlisted", "2026-01-12T00:00:00Z"),
    point("a3", "Tariff schedule published", "2026-01-13T00:00:00Z"),
  ],
  events: [],
  volume: [
    { periodStart: "2026-01-05T00:00:00Z", count: 1 },
    { periodStart: "2026-01-12T00:00:00Z", count: 2 },
  ],
};

// Where the address bar is, rendered beside the register it is asserted against: the
// period rides in the URL, so a narrowed timeline is a link and the back button
// steps out of it — which is only checkable as a route that was reached.
const Location = () => <p>at {useLocationSearch()}</p>;

function render(t: Timeline = timeline) {
  return renderWithProviders(
    <>
      <TimelineRegister timeline={t} />
      <Location />
    </>,
    { route: "/stories/s1", path: "/stories/:id" },
  );
}

const periods = () => within(screen.getByRole("radiogroup")).getAllByRole("radio");

describe("the shared timeline chart — counts, not just bar heights", () => {
  // #96's complaint, held to account: the counts were in the payload and rendered
  // nowhere but an aria-label. The tooltip is the one place they become text a
  // sighted reader reads off the chart.
  it("names the period and its count in the tooltip, as real text", () => {
    renderWithProviders(
      <TimelineTooltip
        active
        payload={[{ payload: { periodStart: "2026-01-05T00:00:00Z", count: 3 } }]}
        granularity="week"
      />,
    );

    expect(screen.getByText(/^Week of .+: 3 reports$/)).toBeInTheDocument();
  });

  it("says nothing when there is no period under the pointer", () => {
    const { container } = renderWithProviders(
      <TimelineTooltip active={false} payload={[]} granularity="week" />,
    );

    expect(container.textContent).toBe("");
  });
});

describe("the shared timeline chart — picking a period", () => {
  it("narrows the register to the picked period and carries the period in the URL", async () => {
    render();

    await userEvent.click(periods()[1]);

    // The list narrows to the second week's reporting, and only that week's.
    expect(screen.getAllByRole("listitem").map((row) => row.textContent)).toHaveLength(2);
    expect(screen.queryByText("Alliance moves to fabrication")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Second fab site shortlisted" })).toBeInTheDocument();
    // The URL carries the period, so the narrowed reading is a link.
    expect(screen.getByText(/^at/)).toHaveTextContent("at ?period=2026-01-12T00%3A00%3A00Z");
    // And the way out is stated, because a radio cannot be un-picked by picking it again.
    expect(screen.getByRole("status")).toHaveTextContent(/Narrowed to Week of .+: 2 of 3 reports/);
  });

  it("gives every period back, and the URL with it", async () => {
    render();

    await userEvent.click(periods()[1]);
    await userEvent.click(screen.getByRole("button", { name: "Show every period" }));

    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
    expect(screen.getByText(/^at/).textContent).not.toContain("period");
  });

  // A stale hand-written link heals to no selection rather than to whichever bucket
  // is nearby — the register's own knowledge (periodSpan), asserted at the page.
  it("selects nothing for a period the drawn axis does not have", () => {
    renderWithProviders(
      <>
        <TimelineRegister timeline={timeline} />
        <Location />
      </>,
      { route: "/stories/s1?period=2020-06-01T00:00:00.000Z", path: "/stories/:id" },
    );

    expect(periods().every((bar) => !(bar as HTMLInputElement).checked)).toBe(true);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });
});

describe("the story view's own controls", () => {
  // The axis' own filter: it narrows what is drawn and what is listed, not just the
  // rows — a range that cut the second week out has no second-week bar to pick.
  it("narrows the axis itself by the from date", async () => {
    render();

    await userEvent.type(screen.getByLabelText("From"), "2026-01-12");

    expect(periods()).toHaveLength(1);
    expect(screen.getAllByRole("listitem").map((row) => row.textContent)).toHaveLength(2);
    expect(screen.queryByText("Alliance moves to fabrication")).not.toBeInTheDocument();
  });

  it("narrows the register by title and by publisher, without touching the axis", async () => {
    render();

    await userEvent.type(screen.getByLabelText("Search"), "tariff");

    expect(periods()).toHaveLength(2);
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByRole("link", { name: "Tariff schedule published" })).toBeInTheDocument();
  });

  // The analytical events stay on the axis when a range cuts the reporting out from
  // under them — the merge case records.test.tsx covers at the page level, asserted
  // here on the component the page draws.
  it("keeps the events in the register when a range excludes the reporting", async () => {
    const withEvents: Timeline = {
      ...timeline,
      points: [],
      events: [
        { kind: "evidence_frozen", id: "ev1", at: "2026-01-06T00:00:00Z", articleCount: 4 },
        { kind: "analysis_completed", id: "ev2", at: "2026-01-13T00:00:00Z", lens: "student_context" },
      ],
    };

    render(withEvents);

    expect(screen.getByText("Evidence frozen")).toBeInTheDocument();
    expect(screen.getByText("Analysis completed")).toBeInTheDocument();
    // And the marks those rows hang off are stated in the chart's own words.
    expect(screen.getByText(/Dashed rules mark the analysis/)).toBeInTheDocument();
  });
});
