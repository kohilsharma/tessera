import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { nav } from "@/test/navigation";
import TimelineMoved from "./page";

// #96 moved the timeline's address. What is worth a check is that the query survives the trip exactly as sent:
// repeated keys, their order, and the encoding, none of it reparsed.
describe("/search/timeline", () => {
  it("replaces itself with /timeline, carrying the raw query string", () => {
    const raw = "?q=fab%20line&q=second&category=technology&x=%2F%3D";
    window.history.replaceState(null, "", `/search/timeline${raw}`);

    render(<TimelineMoved />);

    expect(`${nav.pathname}?${nav.search}`).toBe(`/timeline${raw}`);
  });

  it("forwards a bare address with no query", () => {
    window.history.replaceState(null, "", "/search/timeline");
    render(<TimelineMoved />);
    expect([nav.pathname, nav.search]).toEqual(["/timeline", ""]);
  });
});
