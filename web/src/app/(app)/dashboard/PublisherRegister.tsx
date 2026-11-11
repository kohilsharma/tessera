"use client";

// Ported from frontend/src/pages/PublisherRegister.tsx (S01-13); empty-state setup points at a restored clone.
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getAdminPublishers, type TermsClass } from "@/api/client";
import { DashboardRegister, RegisterRow } from "@/components/dashboardArchetype";
import { Pagination, useDebounced } from "@/components/listControls";
import { Leaning, LeaningAttribution } from "@/components/primitives";
import { EmptyState, EntryList, PendingState, RetryableError } from "@/components/uiStates";

// A Terms Class read as an operator reads it: what this publisher's text is cleared for, not the enum spelling (#40).
const TERMS_CLASS_LABEL: Record<TermsClass, string> = {
  open_metadata: "Metadata only",
  syndicated_excerpt: "Excerpt cleared",
  internal_only: "Internal only",
  licensed: "Licensed",
};

function PublisherSearch({ value, onChange }: { value: string; onChange: (next: string) => void }) {
  return (
    <label className="filter-field">
      Search{" "}
      <input type="search" value={value} placeholder="Publisher name…" onChange={(event) => onChange(event.target.value)} />
    </label>
  );
}

export default function PublisherRegister() {
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebounced(search);
  const [params, setParams] = useState({ q: "", page: 1 });
  useEffect(() => {
    setParams({ q: debouncedSearch, page: 1 });
  }, [debouncedSearch]);
  const query = useQuery({
    queryKey: ["admin", "publishers", params.q, params.page],
    queryFn: () => getAdminPublishers(params),
  });
  return (
    <DashboardRegister
      heading="Publishers"
      folio={query.data ? `${query.data.total} listed` : ""}
      command={<PublisherSearch value={search} onChange={setSearch} />}
    >
      {query.isPending ? (
        <PendingState>Loading Publishers...</PendingState>
      ) : query.isError ? (
        <RetryableError message={query.error.message} retrying={query.isFetching} onRetry={() => void query.refetch()} />
      ) : query.data.items.length === 0 ? (
        <EmptyState>
          <p>{query.data.q ? "No publisher matches that name." : "No publishers. Restore and adopt a corpus clone using server/README.md."}</p>
        </EmptyState>
      ) : (
        <>
          <EntryList total={query.data.total}>
            {query.data.items.map((publisher) => (
              <RegisterRow
                key={publisher.id}
                name={publisher.name}
                // Sized against the corpus-wide max the payload carries, not this page's own widest row: a bar's length
                // means the same thing on every page (chapter 07 item 5).
                measure={publisher.articleCount / Math.max(1, query.data.corpusWidestArticleCount)}
                meta={[
                  { term: "Domain", value: <code>{publisher.domain}</code> },
                  { term: "Terms", value: TERMS_CLASS_LABEL[publisher.termsClass] },
                  // #85: the second classification axis, and the first that is somebody else's judgement rather than
                  // ours. Beside Terms because an operator reads both as facts about the source.
                  { term: "Leaning", value: <Leaning leaning={publisher.leaning} /> },
                  { term: "Articles", value: publisher.articleCount },
                ]}
              />
            ))}
          </EntryList>
          {query.data.totalPages > 1 && (
            <Pagination envelope={query.data} onGoToPage={(page) => setParams((current) => ({ ...current, page }))} />
          )}
        </>
      )}
      {/* One credit for the whole register rather than one per row: every rating here is a cited claim, and the licence
          asks for the rater named where the ratings are. Renders nothing when no row on this page carried a rating
          (ADR-0035). */}
      <LeaningAttribution
        sources={(query.data?.items ?? []).flatMap((publisher) => (publisher.leaning ? [publisher.leaning.source] : []))}
      />
    </DashboardRegister>
  );
}
