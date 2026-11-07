import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { EmptyState, EntryList, ErrorState, NoticeState, PendingState, RetryableError } from "@/components/uiStates";

// The four shared states and their live-region semantics, which are part of the
// treatment: a restyle must not silently stop announcing a state change.

describe("the shared UI states", () => {
  it("pending is a status, with its own class", () => {
    render(<PendingState>Loading…</PendingState>);
    expect(screen.getByRole("status")).toHaveClass("state-pending");
  });

  it("empty is not a live region and is not an error", () => {
    const { container } = render(<EmptyState>Nothing here yet.</EmptyState>);
    expect(container.querySelector(".state-empty")).toHaveTextContent("Nothing here yet.");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("error is an alert", () => {
    render(<ErrorState>Broke</ErrorState>);
    expect(screen.getByRole("alert")).toHaveClass("state-error");
  });

  it("a finished action's notice is a status that does not wear the pending treatment", () => {
    render(<NoticeState>Saved</NoticeState>);
    expect(screen.getByRole("status")).toHaveClass("state-notice");
    expect(screen.getByRole("status")).not.toHaveClass("state-pending");
  });

  it("a retryable error offers Retry, and disables it while retrying", async () => {
    const onRetry = vi.fn();
    const { rerender } = render(<RetryableError message="Could not load" onRetry={onRetry} retrying={false} />);
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
    rerender(<RetryableError message="Could not load" onRetry={onRetry} retrying />);
    expect(screen.getByRole("button", { name: "Retrying…" })).toBeDisabled();
  });

  it("the populated frame says how many of how many it shows", () => {
    render(<EntryList total={7}><li>a</li><li>b</li></EntryList>);
    expect(screen.getByText("Showing 2 of 7")).toBeInTheDocument();
  });
});
