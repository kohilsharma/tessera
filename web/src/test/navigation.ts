import { vi } from "vitest";
import type { ReactElement } from "react";
import { useSearchParams } from "next/navigation";
import { renderWithProviders } from "./renderWithProviders";

// A push changes the address bar and notifies the hooks subscribed to it.
const nav = vi.hoisted(() => ({ pathname: "", search: "", listeners: new Set<() => void>() }));
export { nav };
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const push = (url: string) => {
    const next = new URL(url, "https://tessera.test");
    nav.pathname = next.pathname;
    nav.search = next.search.slice(1);
    nav.listeners.forEach((listener) => listener());
  };
  return {
    useRouter: () => ({ push, replace: push }),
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
export function renderWithNavigation(ui: ReactElement, { route = "/" }: { route?: string } = {}) {
  const url = new URL(route, "https://tessera.test");
  nav.pathname = url.pathname;
  nav.search = url.search.slice(1);
  return renderWithProviders(ui);
}

export function useLocationSearch(): string {
  const search = useSearchParams().toString();
  return search ? `?${search}` : "";
}
