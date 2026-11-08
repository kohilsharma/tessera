import { act, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import RouteTransition from "./RouteTransition";

const animation = vi.hoisted(() => ({ then: vi.fn(), stop: vi.fn() }));
vi.mock("motion/react", () => ({
  animate: () => animation,
  motion: { div: ({ children, ...props }: React.HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div> },
}));

describe("route transitions", () => {
  it("mounts the next route immediately while the old page exits without controls or credentials", () => {
    const exit = { exit: { opacity: 0, y: 4, transition: { duration: 0.18 } } };
    const { container, rerender } = render(
      <RouteTransition pathname="/account" enter={{}} exit={exit}>
        <h1 id="old">Account</h1><input type="password" defaultValue="secret" />
      </RouteTransition>,
    );
    rerender(<RouteTransition pathname="/dashboard" enter={{}} exit={exit}><h1>Dashboard</h1></RouteTransition>);
    expect(screen.getByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Account" })).not.toBeInTheDocument();
    const departing = container.querySelector('[aria-hidden="true"]')!;
    expect(departing).toHaveAttribute("inert");
    expect(departing.querySelector("[id]")).toBeNull();
    expect(departing.querySelector("input")).toHaveValue("");
    act(() => animation.then.mock.calls.at(-1)![0]());
    expect(container.querySelector('[aria-hidden="true"]')).toBeNull();
  });

  it("does not retain a departing page under reduced motion", () => {
    const exit = { exit: { opacity: 1, transition: { duration: 0 } } };
    const { container, rerender } = render(<RouteTransition pathname="/account" enter={{}} exit={exit}>Account</RouteTransition>);
    rerender(<RouteTransition pathname="/dashboard" enter={{}} exit={exit}>Dashboard</RouteTransition>);
    expect(container.querySelector('[aria-hidden="true"]')).toBeNull();
  });
});
