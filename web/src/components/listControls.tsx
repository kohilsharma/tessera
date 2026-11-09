import type { ListEnvelope } from "@/api/client";

// Ported from frontend/src/components/listControls.tsx (S01-08). Only the paging control a ported page
// reads is here; the filters and URL-param hooks arrive with the list pages that use them.
export type PaginationEnvelope = Omit<ListEnvelope<unknown>, "items">;

export function Pagination({
  envelope: { page, pageSize, total, totalPages },
  onGoToPage,
}: {
  envelope: PaginationEnvelope;
  onGoToPage: (page: number) => void;
}) {
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, total);

  return (
    <div className="pagination">
      <p>
        Entries {first}–{last} of {total} · Page {page} of {totalPages}
      </p>
      <button type="button" disabled={page <= 1} onClick={() => onGoToPage(page - 1)}>
        Previous
      </button>{" "}
      <button type="button" disabled={page >= totalPages} onClick={() => onGoToPage(page + 1)}>
        Next
      </button>
    </div>
  );
}
