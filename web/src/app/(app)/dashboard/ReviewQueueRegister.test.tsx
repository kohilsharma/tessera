import { describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useQueryClient } from "@tanstack/react-query";
import { listEnvelope, renderWithProviders } from "@/test/renderWithProviders";
import { ReviewQueueRegister } from "./ReviewQueueRegister";

// The queue both console review registers share: its slots, its paging and clamp, and how a
// decision is stated. Each register's own test keeps its words, its row and what a decision refetches.

type Item = { id: string; title: string };
type Page = ReturnType<typeof listEnvelope<Item>>;

function Queue({ fetchPage, decide }: { fetchPage: (page: number) => Promise<Page>; decide: (id: string, decision: string) => Promise<unknown> }) {
  const queryClient = useQueryClient();
  return (
    <ReviewQueueRegister
      heading="Test queue"
      idleFolio="Test items"
      queryKey={["test-queue"]}
      fetchPage={fetchPage}
      decide={decide}
      onDecided={() => queryClient.invalidateQueries({ queryKey: ["test-queue"] })}
      decisions={[["Keep", "keep"], ["Drop", "drop"]]}
      pending="Loading the test queue…"
      empty={<p>Nothing to decide.</p>}
      above={(page) => <p>Above {page.total}</p>}
      row={(item) => ({ name: item.title, meta: [] })}
    />
  );
}

const items = (count: number) => Array.from({ length: count }, (_, i) => ({ id: `i${i + 1}`, title: `Item ${i + 1}` }));
const region = () => screen.getByRole("region", { name: "Test queue" });

describe("ReviewQueueRegister", () => {
  it("states pending under its idle folio, then a failure whose Retry recovers the queue", async () => {
    const fetchPage = vi
      .fn<(page: number) => Promise<Page>>()
      .mockReturnValueOnce(new Promise(() => {}))
      .mockRejectedValueOnce(new Error("Queue down"))
      .mockResolvedValue(listEnvelope(items(2)));
    const { unmount } = renderWithProviders(<Queue fetchPage={fetchPage} decide={vi.fn()} />);
    expect(within(region()).getByRole("status")).toHaveTextContent("Loading the test queue…");
    expect(within(region()).getByText("Test items")).toBeInTheDocument();
    unmount();

    renderWithProviders(<Queue fetchPage={fetchPage} decide={vi.fn()} />);
    expect(await within(region()).findByRole("alert")).toHaveTextContent("Queue down");
    await userEvent.click(within(region()).getByRole("button", { name: "Retry" }));
    expect(await within(region()).findByText("Item 2")).toBeInTheDocument();
    expect(within(region()).getByText("2 awaiting a decision")).toBeInTheDocument();
  });

  it("states what sits above the queue when it is empty too", async () => {
    renderWithProviders(<Queue fetchPage={async () => listEnvelope([])} decide={vi.fn()} />);
    expect(await within(region()).findByText("Nothing to decide.")).toBeInTheDocument();
    expect(within(region()).getByText("Above 0")).toBeInTheDocument();
  });

  it("disables only the row being decided, and states a refused decision in the register", async () => {
    let refuse: (error: Error) => void = () => {};
    const decide = vi.fn(() => new Promise((_, reject) => (refuse = reject)));
    renderWithProviders(<Queue fetchPage={async () => listEnvelope(items(2))} decide={decide} />);

    const [first, second] = await within(region()).findAllByRole("listitem");
    await userEvent.click(within(first).getByRole("button", { name: "Drop" }));
    expect(decide).toHaveBeenCalledWith("i1", "drop");
    expect(within(first).getByRole("button", { name: "Keep" })).toBeDisabled();
    expect(within(second).getByRole("button", { name: "Keep" })).toBeEnabled();

    refuse(new Error("Already decided"));
    expect(await within(region()).findByRole("alert")).toHaveTextContent("Already decided");
    expect(within(first).getByRole("button", { name: "Keep" })).toBeEnabled();
  });

  it("turns the page, and steps back when a decision empties the last one", async () => {
    let held = items(11);
    const fetchPage = vi.fn(async (page: number) => {
      const totalPages = Math.max(1, Math.ceil(held.length / 10));
      return listEnvelope(held.slice((page - 1) * 10, page * 10), { page, total: held.length, totalPages });
    });
    const decide = vi.fn(async (id: string) => {
      held = held.filter((item) => item.id !== id);
    });
    renderWithProviders(<Queue fetchPage={fetchPage} decide={decide} />);

    expect(await within(region()).findByText("Entries 1–10 of 11 · Page 1 of 2")).toBeInTheDocument();
    await userEvent.click(within(region()).getByRole("button", { name: "Next" }));
    expect(await within(region()).findByText("Entries 11–11 of 11 · Page 2 of 2")).toBeInTheDocument();
    expect(fetchPage).toHaveBeenLastCalledWith(2);

    await userEvent.click(within(region()).getByRole("button", { name: "Keep" }));
    expect(await within(region()).findByText("Entries 1–10 of 10 · Page 1 of 1")).toBeInTheDocument();
  });
});
