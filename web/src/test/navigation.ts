import { vi } from "vitest";
import type { ReactElement } from "react";
import { useSearchParams } from "next/navigation";
import { renderWithProviders } from "./renderWithProviders";

// A push or a replace changes the address bar and notifies the hooks subscribed to it; each is recorded with
// the arguments it was given, so a test can tell a replace from a push and see a `{ scroll: false }`.
const nav = vi.hoisted(() => ({
  pathname: "",
  search: "",
  pattern: "",
  listeners: new Set<() => void>(),
  navigations: [] as unknown[][],
}));
export { nav };
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const navigate = (method: "push" | "replace") => (url: string, ...options: unknown[]) => {
    nav.navigations.push([method, url, ...options]);
    const next = new URL(url, "https://tessera.test");
    nav.pathname = next.pathname;
    nav.search = next.search.slice(1);
    nav.listeners.forEach((listener) => listener());
  };
  // The route's dynamic segments, read from the address against the pattern the test rendered the page at
  // (`/graph/entities/:entityId`), so a navigation to another record changes the params as the router's would.
  const subscribe = (listener: () => void) => {
    nav.listeners.add(listener);
    return () => nav.listeners.delete(listener);
  };
  const params = (): Record<string, string> => {
    const names: string[] = [];
    const source = nav.pattern.replace(/:(\w+)/g, (_, name) => (names.push(name), "([^/]+)"));
    const match = new RegExp(`^${source}$`).exec(nav.pathname);
    return Object.fromEntries(names.map((name, i) => [name, match?.[i + 1] ?? ""]));
  };
  return {
    useParams: () => {
      useSyncExternalStore(subscribe, () => nav.pathname);
      return params();
    },
    useRouter: () => ({ push: navigate("push"), replace: navigate("replace") }),
    usePathname: () => nav.pathname,
    useSearchParams: () => {
      const search = useSyncExternalStore(
        (listener) => {
          nav.listeners.add(listener);
          return () => nav.listeners.delete(listener);
        },
        () => nav.search,
      );
      return new URLSearchParams(search);
    },
  };
});

// Set the reference's MemoryRouter address before rendering the ported page.
export function renderWithNavigation(ui: ReactElement, { route = "/", path = "" }: { route?: string; path?: string } = {}) {
  nav.pattern = path;
  nav.navigations = [];
  const url = new URL(route, "https://tessera.test");
  nav.pathname = url.pathname;
  nav.search = url.search.slice(1);
  return renderWithProviders(ui);
}

export function useLocationSearch(): string {
  const search = useSearchParams().toString();
  return search ? `?${search}` : "";
}
