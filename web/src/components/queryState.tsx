"use client";

import type { ReactElement, ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { ApiError } from "@/api/client";
import { EmptyState, PendingState, RefusedState, RetryableError } from "@/components/uiStates";

// The ladder a page climbs before it has rows to draw: pending, then a failure (a 403 as a refusal,
// anything else with a retry), then nothing here. The words are
// the page's; the order and the treatments are this module's. Kept apart from the archetypes, which
// leave the states to the page (recordArchetype.tsx, indexArchetype.tsx).
//
// A disabled query reads as pending (TanStack v5), so a page with a "not asked yet" state gates the
// ladder itself.
type Copy = {
  pending: ReactNode;
  // What failed, in the page's words; the error's own message follows it.
  failure?: string;
};

// The fetch layer falls back to the page's own words when an error body is unreadable, so a
// message equal to the prefix is said once rather than twice.
function failureSentence(failure: string | undefined, message: string) {
  return !failure || message === failure ? message : `${failure}: ${message}`;
}

// The ladder's first rungs, for a page or section that draws its own "nothing here". Null once answered.
export function unreadyState<T>(query: UseQueryResult<T, Error>, { pending, failure }: Copy): ReactElement | null {
  if (query.isPending) return <PendingState>{pending}</PendingState>;
  if (!query.isError) return null;
  // A 403 is a refusal, not a failure, so it offers no retry.
  if (query.error instanceof ApiError && query.error.status === 403)
    return <RefusedState>{query.error.message}</RefusedState>;
  return (
    <RetryableError
      message={failureSentence(failure, query.error.message)}
      onRetry={() => query.refetch()}
      retrying={query.isFetching}
    />
  );
}

// A record page's ladder, ending at a 404's null (`getJsonOrNull`; a fetch that never answers null
// needs no `notFound`). A function rather than a
// component, so the page keeps its own outer element: some return a state bare, one wraps it in
// <main> while its record is a <main className="record">.
export function queryState<T>(
  query: UseQueryResult<T, Error>,
  { notFound, ...copy }: Copy & { notFound?: ReactNode },
): { ready: true; data: NonNullable<T> } | { ready: false; state: ReactElement } {
  const state = unreadyState(query, copy);
  if (state) return { ready: false, state };
  if (query.data == null) return { ready: false, state: <EmptyState>{notFound}</EmptyState> };
  return { ready: true, data: query.data };
}

// An index page's ladder, ending at an empty page of results. Renders nothing once there are rows:
// the page draws those itself, because its rail's pagination reads the same envelope.
export function IndexState<T extends { items: unknown[] }>({
  query,
  empty,
  ...copy
}: Copy & { query: UseQueryResult<T, Error>; empty: ReactNode }) {
  const state = unreadyState(query, copy);
  if (state) return state;
  if (query.data?.items.length === 0) return <EmptyState>{empty}</EmptyState>;
  return null;
}
