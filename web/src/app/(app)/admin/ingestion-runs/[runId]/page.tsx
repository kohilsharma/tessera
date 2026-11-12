"use client";

// Ported from frontend/src/pages/AdminIngestionRun.tsx (S01-19). The run drill-down: one ingestion run's articles, the Inserted rows
// it created or the Enriched rows its sightings contributed something to, reached from the console's clickable counts. Its own
// admin route rather than a filter on /articles, because a count lands on exactly the rows it counted: most of a run's rows are
// unclustered, and the reader index's membership join (correctly) hides them.
//
// URL params, unlike the console's local register state: this page is a route a count links into, so its kind and page are
// shareable and back/forward works.
import { Suspense } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { ANALYSIS_TEXT_MODES, getIngestionRunArticles, type IngestionRunSummary } from "@/api/client";
import { DateStamp, Entry, IndexPage } from "@/components/indexArchetype";
import { Pagination } from "@/components/listControls";
import { EmptyState, EntryList, PendingState, RetryableError } from "@/components/uiStates";

const KIND_LABEL = { inserted: "Inserted", enriched: "Enriched" } as const;

// The header that states what is being read: the connector, when it ran, and the counter the page is answerable to, the same
// numbers the console row showed, so the landing page and the link never disagree.
function RunHeader({ run, kind, total }: { run: IngestionRunSummary; kind: "inserted" | "enriched"; total: number }) {
  const counted = kind === "inserted" ? run.inserted : run.enriched;
  return (
    <p className="record-prose">
      {run.connectorName} · {new Date(run.startedAt).toLocaleString()} · {KIND_LABEL[kind]} {counted}
      {total !== counted &&
        // A GDELT run's firehose rows are pruned on a rolling window, so an old run can hold fewer rows than it counted: stated
        // here rather than letting the pagination's total read as the whole story.
        ` — ${total} still held, the rest left with retention`}
    </p>
  );
}

export default function AdminIngestionRunPage() {
  return (
    <Suspense fallback={<main><PendingState>Loading this run's articles…</PendingState></main>}>
      <AdminIngestionRun />
    </Suspense>
  );
}

function AdminIngestionRun() {
  const { runId } = useParams<{ runId: string }>();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const kind = params.get("kind") === "enriched" ? "enriched" : "inserted";
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);

  const query = useQuery({
    queryKey: ["admin", "ingestion-run", runId, kind, page],
    queryFn: () => getIngestionRunArticles(runId, kind, page),
  });

  const go = (next: { kind?: string; page?: string }) => {
    const updated = new URLSearchParams(params.toString());
    for (const [key, value] of Object.entries(next)) {
      if (value) updated.set(key, value);
      else updated.delete(key);
    }
    // A kind switch is a new list: it starts from its first page.
    if (next.kind) updated.delete("page");
    router.push(updated.size > 0 ? `${pathname}?${updated}` : pathname);
  };

  return (
    <IndexPage
      title="Ingestion run"
      action={
        // The two halves of the drill-down, offered as the index's own switch rather than a filter: they are two readings of one
        // run, not ways of narrowing it.
        <nav className="index-switches" aria-label="Which count this run's articles are read by">
          {(["inserted", "enriched"] as const).map((option) => (
            <Link key={option} href={`?kind=${option}`} className="index-switch" aria-current={option === kind ? "page" : undefined}>
              {KIND_LABEL[option]}
            </Link>
          ))}
        </nav>
      }
      rail={query.isSuccess && query.data.items.length > 0 ? <Pagination envelope={query.data} onGoToPage={(next) => go({ page: String(next) })} /> : undefined}
    >
      {query.isPending && <PendingState>Loading this run's articles…</PendingState>}
      {query.isError && (
        <RetryableError
          message={`Could not load this run's articles: ${query.error.message}`}
          onRetry={() => query.refetch()}
          retrying={query.isFetching}
        />
      )}
      {query.isSuccess && (
        <>
          <RunHeader run={query.data.run} kind={kind} total={query.data.total} />
          {query.data.items.length === 0 ? (
            <EmptyState>
              {/* The count this page was opened from is on the header line above, so the empty state can say which of the two
                  honest empties this is: nothing was ever attributed, or there was nothing to show. */}
              <p>
                {query.data.total === 0 && (kind === "inserted" ? query.data.run.inserted : query.data.run.enriched) > 0
                  ? "This run's articles are unattributable — runs before the article linkage recorded no per-run rows."
                  : `This run ${kind === "inserted" ? "inserted" : "enriched"} nothing.`}
              </p>
            </EmptyState>
          ) : (
            <EntryList total={query.data.total}>
              {query.data.items.map((article) => (
                <Entry
                  key={article.id}
                  // Membership is a label here, never a filter: an accepted member opens its record; the rest are firehose rows
                  // with no record, so the original at its publisher is the only place to read them.
                  to={article.story ? `/articles/${article.id}` : article.url}
                  title={article.title}
                  meta={[
                    { term: "Publisher", value: article.publisher.name },
                    { term: "Published", value: <DateStamp iso={article.publishedAt} /> },
                    { term: "Text", value: ANALYSIS_TEXT_MODES[article.analysisTextMode]?.label ?? article.analysisTextMode },
                    ...(article.story ? [{ term: "Story", value: article.story.title }] : []),
                  ]}
                />
              ))}
            </EntryList>
          )}
        </>
      )}
    </IndexPage>
  );
}
