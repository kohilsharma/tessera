// First, so the next/navigation stub is registered before listControls imports it.
import { nav, renderWithNavigation } from "@/test/navigation";
import { describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Pagination, useClientPage, useListQueryParams } from "./listControls";
import { SearchablePicker } from "./listControls";
import { useState } from "react";
import { listEnvelope, renderWithProviders } from "@/test/renderWithProviders";

describe("SearchablePicker", () => {
  it("selects server results by keyboard, clears and selects again by pointer", async () => {
    const items = [{ id: "one", title: "A title unlike the typed fragment" }, { id: "two", title: "Second title" }];
    function Picker() {
      const [selected, setSelected] = useState<(typeof items)[number] | null>(null);
      return <SearchablePicker label="Story" lookupKey="test-stories" selected={selected} onSelected={setSelected}
        fetchPage={async () => listEnvelope(items)} describe={(item) => item.title} />;
    }
    renderWithProviders(<Picker />);
    const input = screen.getByRole("combobox", { name: "Story" });
    await userEvent.type(input, "fragment");
    await screen.findByRole("option", { name: items[1].title });
    await userEvent.keyboard("{ArrowDown}{ArrowDown}{Enter}");
    expect(screen.getByRole("button", { name: /Second title - clear/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Second title - clear/ })).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: /clear/ }));
    expect(screen.getByRole("combobox", { name: "Story" })).toHaveFocus();
    await userEvent.type(screen.getByRole("combobox"), "fragment");
    await userEvent.click(await screen.findByRole("option", { name: items[0].title }));
    expect(screen.getByRole("button", { name: /A title unlike the typed fragment - clear/ })).toBeInTheDocument();
  });

  it("closes with Escape and lets Tab leave the picker", async () => {
    renderWithProviders(<><SearchablePicker label="Story" lookupKey="escape-stories" selected={null} onSelected={() => {}}
      fetchPage={async () => listEnvelope([{ id: "one", title: "One" }])} describe={(item) => item.title} />
      <button type="button">Next field</button></>);
    const input = screen.getByRole("combobox", { name: "Story" });
    await userEvent.click(input);
    await screen.findByRole("option", { name: "One" });
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(input).toHaveAttribute("aria-expanded", "false"));
    expect(input).toHaveFocus();
    await userEvent.click(input);
    await screen.findByRole("option", { name: "One" });
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "Next field" })).toHaveFocus();
    await waitFor(() => expect(input).toHaveAttribute("aria-expanded", "false"));
  });

  it("states pending, failure with Retry, and an empty response separately", async () => {
    let reject: (error: Error) => void = () => {};
    const fetchPage = vi.fn().mockImplementationOnce(() => new Promise((_resolve, fail) => { reject = fail; }))
      .mockResolvedValueOnce(listEnvelope([]));
    renderWithProviders(<SearchablePicker label="Story" lookupKey="request-stories" selected={null} onSelected={() => {}}
      fetchPage={fetchPage} describe={(item: { id: string; title: string }) => item.title} />);
    await userEvent.click(screen.getByRole("combobox"));
    expect(await screen.findByRole("status")).toHaveTextContent("Loading results");
    await act(async () => reject(new Error("Lookup unavailable")));
    expect(await screen.findByRole("alert")).toHaveTextContent("Lookup unavailable");
    expect(screen.queryByText("No matches.")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("status")).toHaveTextContent("No matches.");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("starts a changed term on page one and ignores an older response", async () => {
    let finishOld: (page: ReturnType<typeof listEnvelope<{ id: string; title: string }>>) => void = () => {};
    const fetchPage = vi.fn(async (q: string, page: number) => {
      if (q === "old") return new Promise<ReturnType<typeof listEnvelope<{ id: string; title: string }>>>((resolve) => { finishOld = resolve; });
      return listEnvelope([{ id: `${q}-${page}`, title: `${q || "Initial"} page ${page}` }], { page, totalPages: 2, total: 2 });
    });
    renderWithProviders(<SearchablePicker label="Story" lookupKey="paged-stories" selected={null} onSelected={() => {}}
      fetchPage={fetchPage} describe={(item) => item.title} />);
    const input = screen.getByRole("combobox");
    await userEvent.click(input);
    await screen.findByRole("option", { name: "Initial page 1" });
    await userEvent.click(screen.getByRole("button", { name: /More/ }));
    await screen.findByRole("option", { name: "Initial page 2" });
    await userEvent.type(input, "old");
    await waitFor(() => expect(fetchPage).toHaveBeenCalledWith("old", 1));
    expect(fetchPage).not.toHaveBeenCalledWith("old", 2);
    await userEvent.clear(input);
    await userEvent.type(input, "new");
    await screen.findByRole("option", { name: "new page 1" });
    await act(async () => finishOld(listEnvelope([{ id: "old", title: "Outdated result" }])));
    expect(screen.getByRole("option", { name: "new page 1" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Outdated result" })).not.toBeInTheDocument();
    expect(fetchPage).not.toHaveBeenCalledWith("new", 2);
    await userEvent.clear(input);
    await screen.findByRole("option", { name: "Initial page 1" });
    expect(screen.queryByRole("option", { name: "Initial page 2" })).not.toBeInTheDocument();
  });

  it("keeps keyboard selection available while the next page loads", async () => {
    const first = { id: "first", title: "First page Story" };
    const second = { id: "second", title: "Second page Story" };
    let finishNext: (value: ReturnType<typeof listEnvelope<typeof second>>) => void = () => {};
    const fetchPage = vi.fn(async (_q: string, page: number) => page === 1
      ? listEnvelope([first], { total: 2, totalPages: 2 })
      : new Promise<ReturnType<typeof listEnvelope<typeof second>>>((resolve) => { finishNext = resolve; }));
    function Picker() {
      const [selected, setSelected] = useState<typeof second | null>(null);
      return <SearchablePicker label="Story" lookupKey="keyboard-paged-stories" selected={selected} onSelected={setSelected}
        fetchPage={fetchPage} describe={(item) => item.title} />;
    }
    renderWithProviders(<Picker />);
    const input = screen.getByRole("combobox", { name: "Story" });
    await userEvent.click(input);
    await screen.findByRole("option", { name: first.title });
    await userEvent.tab();
    expect(screen.getByRole("button", { name: /More/ })).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByRole("status")).toHaveTextContent("Loading results");
    expect(input).toHaveFocus();
    await act(async () => finishNext(listEnvelope([second], { page: 2, total: 2, totalPages: 2 })));
    await screen.findByRole("option", { name: second.title });
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(screen.getByRole("button", { name: "Story: Second page Story - clear" })).toHaveFocus();
  });

  it("keeps lookups with the same label separate", async () => {
    const first = { id: "first", title: "First corpus result" };
    const second = { id: "second", title: "Second corpus result" };
    renderWithProviders(<>
      <SearchablePicker label="Story" lookupKey="first-corpus" selected={null} onSelected={() => {}}
        fetchPage={async () => listEnvelope([first])} describe={(item) => item.title} />
      <SearchablePicker label="Story" lookupKey="second-corpus" selected={null} onSelected={() => {}}
        fetchPage={async () => listEnvelope([second])} describe={(item) => item.title} />
    </>);
    const inputs = screen.getAllByRole("combobox", { name: "Story" });
    await userEvent.click(inputs[0]);
    await screen.findByRole("option", { name: first.title });
    await userEvent.keyboard("{Escape}");
    await userEvent.click(inputs[1]);
    await screen.findByRole("option", { name: second.title });
    expect(screen.queryByRole("option", { name: first.title })).not.toBeInTheDocument();
  });
});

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

describe("useListQueryParams — the address bar as list state", () => {
  function List({ navigation }: { navigation?: { replace?: boolean; scroll?: false } }) {
    const list = useListQueryParams();
    return (
      <>
        <p>Page {list.page}</p>
        <button type="button" onClick={() => list.updateFilter("category", "health", navigation)}>Filter</button>
        <button type="button" onClick={() => list.updateFilter("category", "", navigation)}>Unfilter</button>
        <button type="button" onClick={() => list.goToPage(3)}>Page three</button>
      </>
    );
  }

  it("pushes a filter change from the first page, and the bare path once nothing is left", async () => {
    renderWithNavigation(<List />, { route: "/stories?page=2" });
    await userEvent.click(screen.getByRole("button", { name: "Filter" }));
    await userEvent.click(screen.getByRole("button", { name: "Unfilter" }));
    expect(nav.navigations).toEqual([
      ["push", "/stories?category=health"],
      ["push", "/stories"],
    ]);
  });

  it("keeps the scroll, and replaces rather than pushes, only when the write says so", async () => {
    const { unmount } = renderWithNavigation(<List navigation={{ scroll: false }} />, { route: "/stories/s1" });
    await userEvent.click(screen.getByRole("button", { name: "Filter" }));
    expect(nav.navigations).toEqual([["push", "/stories/s1?category=health", { scroll: false }]]);
    unmount();

    renderWithNavigation(<List navigation={{ replace: true, scroll: false }} />, { route: "/graph/entities/e1" });
    await userEvent.click(screen.getByRole("button", { name: "Filter" }));
    expect(nav.navigations).toEqual([["replace", "/graph/entities/e1?category=health", { scroll: false }]]);
  });

  it("pages through the address, and reads a page below one as the first", async () => {
    renderWithNavigation(<List />, { route: "/admin/users?q=ab&page=-3" });
    expect(screen.getByText("Page 1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Page three" }));
    expect(nav.navigations).toEqual([["push", "/admin/users?q=ab&page=3"]]);
    expect(screen.getByText("Page 3")).toBeInTheDocument();
  });
});

describe("useClientPage — a page over a list already held", () => {
  function Names({ names, resetKey }: { names: string[]; resetKey: string }) {
    const { items, envelope, setPage } = useClientPage(names, resetKey);
    return (
      <>
        <ul aria-label="Names">
          {items.map((name) => (
            <li key={name}>{name}</li>
          ))}
        </ul>
        <Pagination envelope={envelope} onGoToPage={setPage} />
      </>
    );
  }
  const names = (count: number) => Array.from({ length: count }, (_, i) => `Name ${i + 1}`);

  it("draws one page, clamps a list that shrank under it, and starts over on a new key", async () => {
    const { rerender } = render(<Names names={names(45)} resetKey="" />);
    expect(screen.getByText("Entries 1–20 of 45 · Page 1 of 3")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("list", { name: "Names" }).children).toHaveLength(5);

    rerender(<Names names={names(30)} resetKey="" />);
    expect(screen.getByText("Entries 21–30 of 30 · Page 2 of 2")).toBeInTheDocument();

    rerender(<Names names={names(30)} resetKey="typed" />);
    expect(await screen.findByText("Entries 1–20 of 30 · Page 1 of 2")).toBeInTheDocument();
  });
});
