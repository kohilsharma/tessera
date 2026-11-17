"use client";

import { useEffect, useState, type ComponentProps, type ReactNode } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import type { ListEnvelope } from "@/api/client";
import { DashboardRegister, RegisterRow } from "@/components/dashboardArchetype";
import { Pagination } from "@/components/listControls";
import { EmptyState, EntryList, ErrorState, PendingState, RetryableError } from "@/components/uiStates";

// A band beneath a threshold, as a queue rather than a ledger: every row is a decision only a
// person can make. Its own request, so it states its own loading, failure, empty and populated
// treatments inside the register.
//
// The queue paginates, because the header's "31 awaiting a decision" against ten rows with no way
// to reach the rest reads as lost data. Local page state rather than a URL param: the register lives
// inside the Admin console, not at a route of its own, so there is no address to share and no
// back/forward to honour.
//
// What a decision refetches is the caller's (`onDecided`, passed through as the mutation's
// onSuccess): a Story Assignment changes the console's counts, a merge proposal changes only the
// graph, which nothing on the console states.
export function ReviewQueueRegister<Page extends ListEnvelope<{ id: string }>, Decision>({
  heading,
  idleFolio,
  queryKey,
  fetchPage,
  decide,
  onDecided,
  decisions,
  pending,
  empty,
  above,
  row,
}: {
  heading: string;
  idleFolio: string;
  queryKey: readonly string[];
  fetchPage: (page: number) => Promise<Page>;
  decide: (id: string, decision: Decision) => Promise<unknown>;
  onDecided: () => unknown;
  decisions: readonly (readonly [label: string, decision: Decision])[];
  pending: ReactNode;
  empty: ReactNode;
  // Stated above the queue whenever it has loaded, the empty queue included.
  above?: (page: Page) => ReactNode;
  row: (item: Page["items"][number]) => Omit<ComponentProps<typeof RegisterRow>, "action">;
}) {
  const [page, setPage] = useState(1);
  const review = useQuery({
    queryKey: [...queryKey, page],
    queryFn: () => fetchPage(page),
  });
  const decision = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: Decision }) => decide(id, decision),
    onSuccess: onDecided,
  });
  // A decision removes its row, so the last page can shrink to nothing under the page the
  // register is on — clamped here rather than inside Pagination, because it is the queue that
  // changed, not the reader's position in it. An effect rather than a render-time setPage, which
  // would flip state mid-render.
  useEffect(() => {
    if (review.data && page > review.data.totalPages) setPage(review.data.totalPages);
  }, [review.data, page]);

  return (
    <DashboardRegister
      heading={heading}
      folio={review.data ? `${review.data.total} awaiting a decision` : idleFolio}
    >
      {review.isPending && <PendingState>{pending}</PendingState>}
      {review.isError && (
        <RetryableError
          message={review.error.message}
          onRetry={() => void review.refetch()}
          retrying={review.isFetching}
        />
      )}
      {decision.error && <ErrorState>{decision.error.message}</ErrorState>}
      {review.data && above?.(review.data)}
      {review.data &&
        (review.data.items.length === 0 ? (
          <EmptyState>{empty}</EmptyState>
        ) : (
          <>
            <EntryList total={review.data.total}>
              {review.data.items.map((item) => {
                const deciding = decision.isPending && decision.variables?.id === item.id;
                return (
                  <RegisterRow
                    key={item.id}
                    {...row(item)}
                    action={
                      <>
                        {decisions.map(([label, value]) => (
                          <button
                            key={label}
                            type="button"
                            disabled={deciding}
                            onClick={() => decision.mutate({ id: item.id, decision: value })}
                          >
                            {label}
                          </button>
                        ))}
                      </>
                    }
                  />
                );
              })}
            </EntryList>
            <Pagination envelope={review.data} onGoToPage={setPage} />
          </>
        ))}
    </DashboardRegister>
  );
}
