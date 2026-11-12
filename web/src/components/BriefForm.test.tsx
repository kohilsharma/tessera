// First, so the next/navigation stub is registered before the form imports it.
import { renderWithNavigation } from "@/test/navigation";
import { describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BriefForm } from "./BriefForm";
import type { ReactElement } from "react";
import { jsonResponse, listEnvelope } from "@/test/renderWithProviders";

// Create is /briefs/new (no id); edit is /briefs/:id/edit. The address is what the form reads `id` from.
const renderWithProviders = (ui: ReactElement, options: { route?: string; path?: string } = {}) =>
  renderWithNavigation(ui, { route: "/briefs/new", path: "/briefs/new", ...options });

const story = {
  id: "s1",
  slug: "semiconductor-alliance",
  title: "Semiconductor alliance moves to fabrication",
  summary: null,
  category: "technology" as const,
  firstSeenAt: "2026-01-02T00:00:00Z",
  lastSeenAt: "2026-01-09T00:00:00Z",
  lastUpdatedAt: "2026-01-08T00:00:00Z",
  articleCount: 2,
  coverageSpectrum: { left: 1, centre: 1, right: 0, unrated: 0, total: 2, blindspot: null },
};

const existingBrief = {
  id: "b1",
  title: "Supply chain watch",
  note: "Tracking packaging capacity.",
  category: "technology" as const,
  articleCapacityLimit: 12,
  coverImageKey: null,
  coverImageUrl: null,
  ownerId: "u1",
  story,
  articleCount: 0,
  createdAt: "2026-01-02T00:00:00Z",
  updatedAt: "2026-01-02T00:00:00Z",
};

// Create is /briefs/new (no :id); edit is /briefs/:id/edit.
const editRoute = { route: "/briefs/b1/edit", path: "/briefs/:id/edit" };

describe("BriefForm — validation", () => {
  it("blocks submission and names the empty required fields, without calling the API", async () => {
    renderWithProviders(<BriefForm />);

    await userEvent.click(screen.getByRole("button", { name: "Create Brief" }));

    expect(await screen.findByText("Title is required")).toBeInTheDocument();
    expect(screen.getByText("A Story is required")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Story" })).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("combobox", { name: "Story" })).toHaveAccessibleDescription("A Story is required");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("rejects a non-positive evidence capacity", async () => {
    renderWithProviders(<BriefForm />);

    await userEvent.type(screen.getByLabelText("Title"), "A Brief");
    await userEvent.clear(screen.getByLabelText("Evidence capacity"));
    await userEvent.type(screen.getByLabelText("Evidence capacity"), "0");
    await userEvent.click(screen.getByRole("button", { name: "Create Brief" }));

    expect(await screen.findByText("Must be a positive integer")).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("clears a field's error as soon as the field is edited", async () => {
    renderWithProviders(<BriefForm />);

    await userEvent.click(screen.getByRole("button", { name: "Create Brief" }));
    expect(await screen.findByText("Title is required")).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Title"), "A");

    // The Story is still empty, so its error stays; the edited field's clears.
    expect(screen.queryByText("Title is required")).not.toBeInTheDocument();
    expect(screen.getByText("A Story is required")).toBeInTheDocument();
  });
});

describe("BriefForm — the Story picker (chapter 04 item 5)", () => {
  it("reaches another page of ten Story suggestions and preserves the selected Story link", async () => {
    const older = { ...story, id: "s-old", title: "Older fabrication Story" };
    vi.mocked(fetch).mockImplementation(async (input) => {
      const params = new URL(String(input), "https://brief.test").searchParams;
      expect(params.get("pageSize")).toBe("10");
      return jsonResponse(listEnvelope(params.get("page") === "2" ? [older] : [story], { page: Number(params.get("page")), totalPages: 2 }));
    });
    renderWithProviders(<BriefForm />);
    await userEvent.type(screen.getByRole("combobox", { name: "Story" }), "fabrication");
    await screen.findByRole("option", { name: /Semiconductor alliance/ });
    await userEvent.click(screen.getByRole("button", { name: /More/ }));
    await userEvent.click(await screen.findByRole("option", { name: /Older fabrication Story/ }));
    expect(screen.getByLabelText("Story")).toHaveValue(older.title);
    expect(screen.getByRole("link", { name: "view" })).toHaveAttribute("href", "/stories/s-old");
  });

  it("searches Stories by title as you type and states the one you pick", async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).includes("/stories?") ? jsonResponse(listEnvelope([story])) : jsonResponse(existingBrief, 201),
    );

    renderWithProviders(<BriefForm />);
    await userEvent.type(screen.getByLabelText("Story"), "semiconductor");

    // Debounced, so the suggestion list arrives a beat after the last keystroke.
    const option = await screen.findByRole("option", { name: /Semiconductor alliance moves to fabrication/ });
    await userEvent.click(option);

    expect(await screen.findByDisplayValue("Semiconductor alliance moves to fabrication")).toBeInTheDocument();
    expect(screen.getByLabelText("Story")).toHaveAccessibleDescription("Type a Story title; the Brief is built on the one you pick.");
    // A picked Story can be put back, because nothing is saved yet.
    expect(screen.getByRole("button", { name: /clear/ })).toBeInTheDocument();
  });

  it("keeps the Story editable until the Brief exists, and then never", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(existingBrief));

    renderWithProviders(<BriefForm />, editRoute);

    // Edit mode: the Story is part of what the Brief is — stated, linked, and
    // fixed, because PATCH refuses a storyId.
    expect(await screen.findByDisplayValue("Semiconductor alliance moves to fabrication")).toBeInTheDocument();
    expect(screen.getByLabelText("Story")).toHaveAccessibleDescription("A Brief's Story is fixed when it is made.");
    expect(screen.queryByRole("button", { name: /clear/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "view" })).toHaveAttribute("href", "/stories/s1");
  });
});

describe("BriefForm — submission", () => {
  it("disables the submit button and shows progress while the request is in flight", async () => {
    let resolve: (res: Response) => void = () => {};
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).includes("/stories?")
        ? jsonResponse(listEnvelope([story]))
        : new Promise<Response>((r) => (resolve = r)),
    );

    renderWithProviders(<BriefForm />);
    await userEvent.type(screen.getByLabelText("Title"), "A Brief");
    await userEvent.type(screen.getByLabelText("Story"), "semiconductor");
    await userEvent.click(await screen.findByRole("option", { name: /Semiconductor alliance/ }));
    await userEvent.click(screen.getByRole("button", { name: "Create Brief" }));

    const button = await screen.findByRole("button", { name: "Saving…" });
    expect(button).toBeDisabled();

    resolve(jsonResponse(existingBrief, 201));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Saving…" })).not.toBeInTheDocument());
  });

  it("posts every field, the picked Story included, and re-enables after a failure", async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).includes("/stories?") ? jsonResponse(listEnvelope([story])) : jsonResponse({ error: "Brief violates a database constraint" }, 422),
    );

    renderWithProviders(<BriefForm />);
    await userEvent.type(screen.getByLabelText("Title"), "A Brief");
    await userEvent.type(screen.getByLabelText("Note"), "Some context");
    await userEvent.selectOptions(screen.getByLabelText("Category"), "science");
    await userEvent.type(screen.getByLabelText("Story"), "semiconductor");
    await userEvent.click(await screen.findByRole("option", { name: /Semiconductor alliance/ }));
    await userEvent.click(screen.getByRole("button", { name: "Create Brief" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Brief violates a database constraint");
    expect(screen.getByRole("button", { name: "Create Brief" })).toBeEnabled();

    const [, init] = vi.mocked(fetch).mock.calls.find(([url]) => url === "/api/v1/briefs")! as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({
      title: "A Brief",
      note: "Some context",
      category: "science",
      storyId: "s1",
      articleCapacityLimit: 20,
    });
  });
});

describe("BriefForm — edit mode UI states", () => {
  it("shows a loading state while the existing Brief is fetched", () => {
    vi.mocked(fetch).mockReturnValue(new Promise(() => {}));

    renderWithProviders(<BriefForm />, editRoute);

    expect(screen.getByRole("status")).toHaveTextContent("Loading Brief…");
  });

  it("shows an error state with a working retry when the Brief will not load", async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ error: "Database unavailable" }, 500))
      .mockResolvedValueOnce(jsonResponse(existingBrief));

    renderWithProviders(<BriefForm />, editRoute);

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load this Brief: Database unavailable");

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByLabelText("Title")).toHaveValue("Supply chain watch");
  });

  it("populates every field from the loaded Brief and PATCHes the change without a storyId", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(existingBrief));

    renderWithProviders(<BriefForm />, editRoute);

    expect(await screen.findByLabelText("Title")).toHaveValue("Supply chain watch");
    expect(screen.getByLabelText("Note")).toHaveValue("Tracking packaging capacity.");
    expect(screen.getByLabelText("Category")).toHaveValue("technology");
    expect(screen.getByLabelText("Evidence capacity")).toHaveValue(12);

    await userEvent.clear(screen.getByLabelText("Title"));
    await userEvent.type(screen.getByLabelText("Title"), "Renamed Brief");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      const [url, init] = vi.mocked(fetch).mock.calls.at(-1)! as [string, RequestInit];
      expect(url).toBe("/api/v1/briefs/b1");
      expect(init.method).toBe("PATCH");
      const body = JSON.parse(init.body as string);
      expect(body.title).toBe("Renamed Brief");
      // The Story is fixed when the Brief is made; the edit never re-sends it.
      expect(body).not.toHaveProperty("storyId");
    });
  });
});


// The one behaviour #35 adds rather than restyles: the Brief form's own cover
// control. Everything else in the Form archetype is presentation, which jsdom
// cannot judge — see #28's testing decisions.
describe("BriefForm — the cover image control", () => {
  // jsdom implements neither, and the preview and the owner-only existing cover
  // both arrive as object URLs — the same stubs the record pages' test needs.
  function stubObjectUrls(url: string) {
    URL.createObjectURL = () => url;
    URL.revokeObjectURL = () => {};
  }

  const file = () => new File(["bytes"], "cover.png", { type: "image/png" });

  it("shows the file the owner picked, and uploads it once the Brief is saved", async () => {
    stubObjectUrls("blob:selected");
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).includes("/stories?") ? jsonResponse(listEnvelope([story])) : jsonResponse(existingBrief, 201),
    );

    renderWithProviders(<BriefForm />);
    await userEvent.type(screen.getByLabelText("Title"), "A Brief");
    await userEvent.type(screen.getByLabelText("Story"), "semiconductor");
    await userEvent.click(await screen.findByRole("option", { name: /Semiconductor alliance/ }));
    await userEvent.upload(screen.getByLabelText("Cover image"), file());

    // The image itself is decorative (alt=""), so the note beside it is what
    // states which image is about to be saved.
    expect(screen.getByText(/cover\.png/)).toBeInTheDocument();
    expect(document.querySelector("img")).toHaveAttribute("src", "blob:selected");

    await userEvent.click(screen.getByRole("button", { name: "Create Brief" }));

    await waitFor(() => {
      const [url, init] = vi.mocked(fetch).mock.calls.at(-1)! as [string, RequestInit];
      expect(url).toBe("/api/v1/briefs/b1/cover-image");
      expect(init.method).toBe("POST");
      expect((init.body as FormData).get("coverImage")).toBeInstanceOf(File);
    });
  });

  it("shows the existing cover in edit mode until a new file replaces it", async () => {
    stubObjectUrls("blob:existing");
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({
        ...existingBrief,
        coverImageKey: "briefs/b1/cover.png",
        coverImageUrl: "/api/v1/briefs/b1/cover-image",
      }),
    );

    renderWithProviders(<BriefForm />, editRoute);

    expect(await screen.findByText("Current cover")).toBeInTheDocument();
    await waitFor(() => expect(document.querySelector("img")).toBeInTheDocument());

    await userEvent.upload(screen.getByLabelText("Cover image"), file());
    expect(screen.getByText(/cover\.png/)).toBeInTheDocument();
  });

  it("reports a failed upload without creating a second Brief on retry", async () => {
    stubObjectUrls("blob:selected");
    let coverUploads = 0;
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/stories?")) return jsonResponse(listEnvelope([story]));
      if (url === "/api/v1/briefs/b1/cover-image") {
        coverUploads += 1;
        if (coverUploads === 1) return jsonResponse({ error: "Cover image must be an image" }, 415);
        return jsonResponse(existingBrief);
      }
      return jsonResponse(existingBrief, 201);
    });

    renderWithProviders(<BriefForm />);
    await userEvent.type(screen.getByLabelText("Title"), "A Brief");
    await userEvent.type(screen.getByLabelText("Story"), "semiconductor");
    await userEvent.click(await screen.findByRole("option", { name: /Semiconductor alliance/ }));
    await userEvent.upload(screen.getByLabelText("Cover image"), file());
    await userEvent.click(screen.getByRole("button", { name: "Create Brief" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Cover image must be an image");

    await userEvent.click(screen.getByRole("button", { name: "Create Brief" }));

    // The Brief already exists, so the retry updates it rather than POSTing a
    // duplicate.
    await waitFor(() => {
      const patched = vi.mocked(fetch).mock.calls.find(([, init]) => (init as RequestInit)?.method === "PATCH");
      expect(patched?.[0]).toBe("/api/v1/briefs/b1");
    });
    const creates = vi
      .mocked(fetch)
      .mock.calls.filter(([url, init]) => url === "/api/v1/briefs" && (init as RequestInit)?.method === "POST");
    expect(creates).toHaveLength(1);
  });
});
