import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Pagination } from "./listControls";

// The paging control on its own, not inside an EntryRegister: chapters 05 and
// 07 consume it from lists that are not registers, so it has to stand alone —
// this is that contract, independent of any list's markup around it.
describe("Pagination", () => {
  const envelope = (page: number) => ({ page, pageSize: 20, total: 95, totalPages: 5 });

  it("states the reader's position in the result set", () => {
    render(<Pagination envelope={envelope(2)} onGoToPage={() => {}} />);

    expect(screen.getByText("Entries 21–40 of 95 · Page 2 of 5")).toBeInTheDocument();
  });

  it("moves one page at a time through the goToPage callback", async () => {
    const onGoToPage = vi.fn();
    render(<Pagination envelope={envelope(2)} onGoToPage={onGoToPage} />);

    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await userEvent.click(screen.getByRole("button", { name: "Next" }));

    expect(onGoToPage).toHaveBeenNthCalledWith(1, 1);
    expect(onGoToPage).toHaveBeenNthCalledWith(2, 3);
  });

  it("disables the directions that do not exist", () => {
    const { rerender } = render(<Pagination envelope={envelope(1)} onGoToPage={() => {}} />);
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Next" })).toBeEnabled();

    rerender(<Pagination envelope={envelope(5)} onGoToPage={() => {}} />);
    expect(screen.getByRole("button", { name: "Previous" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
  });

  it("keeps its arithmetic honest on a partial last page", () => {
    render(<Pagination envelope={{ page: 5, pageSize: 20, total: 95, totalPages: 5 }} onGoToPage={() => {}} />);
    expect(screen.getByText("Entries 81–95 of 95 · Page 5 of 5")).toBeInTheDocument();
  });
});
