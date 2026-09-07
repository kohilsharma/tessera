import type { ReactNode } from "react";

// The rail DESIGN.md §6 specifies and nothing had built: above 1050px the page
// is content at roughly two-thirds and a rail at one-third; at 1050px and below
// the rail stacks after the content it supports. Document order is main-then-
// rail at every width — the grid places the columns, so the stacked order a
// narrow screen reads is the order a screen reader already got, and nothing
// re-renders to move between the two.
//
// The rail is page content, not chrome: what it holds differs per page (filters
// and paging on an index, the coverage spectrum on a Story), so it arrives with
// its page rather than persisting across navigations the way the header does.
// That is also why it carries no motion of its own — the route owns the
// transition, and the rail enters with the content it supports.
export function Rail({ aside, children }: { aside: ReactNode; children: ReactNode }) {
  return (
    <div className="page-rail">
      <div className="rail-main">{children}</div>
      <aside className="rail-aside">{aside}</aside>
    </div>
  );
}
