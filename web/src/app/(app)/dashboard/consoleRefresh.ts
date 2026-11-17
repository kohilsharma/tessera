"use client";

import { useQueryClient } from "@tanstack/react-query";

// Refetches the console payload, which carries every register's rows and counts. The promise is
// returned, so a command whose onSuccess is this stays pending until the console has refetched.
export function useConsoleRefresh() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["dashboard", "admin"] });
}
