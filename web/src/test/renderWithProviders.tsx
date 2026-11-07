import type { ReactElement } from "react";
import { render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// A fresh QueryClient per test: the app's shared one would carry cached data
// between tests and make a "loading" assertion pass or fail by test order.
// Retries off so an error state is reached on the first rejection.
export function renderWithProviders(ui: ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>);
}

// The shape api/client.ts's fetch wrapper expects back.
export function jsonResponse(body: unknown, status = 200): Response {
  const response = {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    blob: async () => new Blob(),
    clone: () => response,
  } as Response;
  return response;
}
