"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ApiError, ANALYSIS_TEXT_MODES, getArticle, type AnalysisTextMode, type TermsClass } from "@/api/client";
import { RecordMasthead, RecordSection } from "@/components/recordArchetype";
import { Rail } from "@/components/rail";
import { EmptyState, PendingState, RefusedState, RetryableError } from "@/components/uiStates";
import { Leaning, LeaningAttribution } from "@/components/primitives";
import leaningStyles from "@/components/primitives.module.css";

// A mode the backend has and this page has not is a fact about the record, so it
// is shown, not swallowed: a page that throws states nothing at all.
function describeMode(mode: string) {
  return ANALYSIS_TEXT_MODES[mode as AnalysisTextMode] ?? { label: mode };
}

// Chapter 04 item 9: what Tessera holds, said per rung with the Publisher named
// and the origin of the text stated — supplied by the feed, read off the page by
// Extraction, or not held at all. A static sentence per branch is what read as a
// placeholder; these say what the record actually says.
function heldSentence(mode: string, publisherName: string) {
  switch (mode as AnalysisTextMode) {
    case "feed_excerpt":
      return `Tessera holds the headline and excerpt ${publisherName}'s feed supplied.`;
    case "api_content":
      return `Tessera holds the article body its extraction read from ${publisherName}'s own page, because the feed carried only an excerpt.`;
    case "licensed_full_text":
      return `Tessera holds the full article text ${publisherName} supplied under licence.`;
    case "manual_fixture":
      return `Tessera holds seeded demonstration text, not live coverage of this Story.`;
    case "metadata_only":
      return `Tessera holds no article text for this — only the title, Publisher, date, and link.`;
    default:
      return `Tessera holds text under a mode this page does not yet describe (${describeMode(mode).label}).`;
  }
}

// CONTEXT.md "Terms Class": the class in reader's words, so the rights copy can
// name the rule that governed what this page serves.
const TERMS_CLASS_LABELS: Record<TermsClass, string> = {
  licensed: "licensed",
  syndicated_excerpt: "syndicated excerpt",
  internal_only: "internal only",
  open_metadata: "open metadata",
};

export default function ArticleDetailPage() {
  const { id } = useParams<{ id: string }>();
  const query = useQuery({ queryKey: ["article", id], queryFn: () => getArticle(id) });

  if (query.isPending) return <PendingState>Loading Article…</PendingState>;
  if (query.isError && query.error instanceof ApiError && query.error.status === 403)
    return <RefusedState>{query.error.message}</RefusedState>;
  if (query.isError)
    return (
      <RetryableError
        message={`Could not load Article: ${(query.error as Error).message}`}
        onRetry={() => query.refetch()}
        retrying={query.isFetching}
      />
    );

  if (!query.data) return <EmptyState><p>Article not found.</p><Link href="/articles">Browse Articles</Link></EmptyState>;

  const article = query.data;
  const mode = describeMode(article.analysisTextMode);
  const termsLabel = TERMS_CLASS_LABELS[article.publisher.termsClass] ?? article.publisher.termsClass;

  return (
    <main>
      <RecordMasthead
        folio="Article"
        // An Article's parent list is its Story, not the Stories index: that is
        // where the reader came from and where its siblings are.
        back={{ to: `/stories/${article.story.id}`, label: `Back to ${article.story.title}` }}
        title={article.title}
        ledger={[
          { term: "Publisher", value: article.publisher.name },
          {
            term: "Published",
            value: <time dateTime={article.publishedAt}>{new Date(article.publishedAt).toLocaleDateString()}</time>,
          },
          // Stated in the ledger, not buried in the body: what text Tessera
          // holds is a fact about the record, and it governs how much of the
          // section below is even there to read.
          { term: "Analysis Text Mode", value: mode.label },
        ]}
      />

      {/* The rail (chapter 02's content list): rights and provenance, the
          publisher card with its leaning and attribution, and related stories —
          a register of facts about the source, not a part of the article
          itself. */}
      <Rail
        aside={
          <>
            {/* ADR-0032, as a part of the record rather than a footnote under it: what
                Tessera holds, whether this Publisher's Terms Class lets the reader read
                it, and where the original is. Item 9's rule: every branch names the
                actual values — the rung, the Publisher, the class, the origin — so the
                copy cannot read as boilerplate whatever the record says. */}
            <RecordSection heading="Rights and provenance">
              <dl className="record-note">
                <div>
                  <dt>Text held</dt>
                  <dd>{heldSentence(article.analysisTextMode, article.publisher.name)}</dd>
                </div>
                <div>
                  <dt>Terms Class</dt>
                  <dd>
                    {/* The class is Tessera's classification over a default, said as
                        that — never a licence claim in the Publisher's mouth. */}
                    {article.analysisText
                      ? `${article.publisher.name} is classed ${termsLabel} in Tessera's records, which clears this text to show: the body beside it is the reporting as Tessera holds it.`
                      : article.analysisTextMode === "metadata_only"
                        ? `${article.publisher.name} is classed ${termsLabel} in Tessera's records. No article body is held to show either way; Publisher, title, date, and link are open metadata.`
                        : `${article.publisher.name} is classed ${termsLabel} in Tessera's records, which does not clear this text to show. The body stays inside Tessera for analysis and appears on no page; Publisher, title, date, and link are open metadata.`}
                  </dd>
                </div>
                <div>
                  <dt>Source</dt>
                  <dd>
                    <a href={article.url} target="_blank" rel="noreferrer">
                      Read the original at {article.publisher.domain}
                    </a>
                  </dd>
                </div>
              </dl>
            </RecordSection>

            {/* The publisher card: who is speaking, with the leaning a third party
                published about them. CONTEXT.md "Publisher Leaning" (#85): the rating
                is reproduced, never computed — which is what lets a product built on
                "no claim without a citation" show one at all. */}
            <RecordSection heading="Publisher">
              <p className="record-prose">
                {article.publisher.name} · {article.publisher.domain}
              </p>
              <Leaning leaning={article.publisherLeaning} />
              <p className={leaningStyles.leaningNote}>
                {article.publisherLeaning
                  ? `Published by ${article.publisherLeaning.source.name} and shown in their words. Tessera reproduces third-party ratings and rates no publisher itself.`
                  : `No third-party rating has been published for ${article.publisher.name}. Tessera reproduces ratings rather than making them, so it states none here instead of inferring one.`}
              </p>
              <LeaningAttribution
                sources={article.publisherLeaning ? [article.publisherLeaning.source] : []}
              />
            </RecordSection>

            {/* Item 9: "related" is a real relationship — the other accepted
                Stories this Publisher also covers, most recently reported first. */}
            <RecordSection heading="Related stories">
              {article.relatedStories.length > 0 ? (
                <ul>
                  {article.relatedStories.map((related) => (
                    <li key={related.id}>
                      <Link href={`/stories/${related.id}`}>{related.title}</Link>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="record-prose">
                  No other Story carries this Publisher's accepted reporting yet.
                </p>
              )}
            </RecordSection>
          </>
        }
      >
      <RecordSection heading="Analysis text">
        {article.analysisText ? (
          <>
            <p className="record-prose">{article.analysisText}</p>
            {/* Item 9: the one fact a reader cannot check for themselves — an
                "analysis text" on a page full of generated analysis reads as
                generated, and it never is. */}
            <p className="record-prose">
              This is {article.publisher.name}'s own reporting as Tessera holds it ({mode.label}). Tessera
              generates the analysis that cites it, never the article text itself.
            </p>
          </>
        ) : article.analysisTextMode === "metadata_only" ? (
          <p className="record-prose">
            No article text exists here to read. Tessera holds the title, Publisher, date, and link;
            the reporting itself is at the original source beside this.
          </p>
        ) : (
          <p className="record-prose">
            Tessera holds this Article's text, but {article.publisher.name}'s terms class ({termsLabel})
            does not clear it to show. It stays inside Tessera for analysis. Read it at the original
            source beside this.
          </p>
        )}
      </RecordSection>
      </Rail>
    </main>
  );
}
