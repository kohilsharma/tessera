import { isServer, QueryClient } from "@tanstack/react-query";

// One QueryClient per browser tab, created once and kept at module level so the API
// layer can clear it when the identity behind it changes (the reference's
// queryClient.ts does, and S01-06's sign-out will). On the server a fresh client per call: a module-level
// one would be shared across requests and leak one visitor's cache into the next.
let browserClient: QueryClient | undefined;

export function getQueryClient(): QueryClient {
  if (isServer) return new QueryClient();
  return (browserClient ??= new QueryClient());
}
