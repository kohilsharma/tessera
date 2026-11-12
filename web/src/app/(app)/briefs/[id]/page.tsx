"use client";

// Ported from frontend/src/pages/BriefDetail.tsx (S01-17). Unchanged except for the router.
import { useMutation, useQuery, useQueryClient, type UseMutationResult } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { ApiError, deleteBrief, getBrief, uploadBriefCoverImage, COVER_IMAGE_ACCEPT, type BriefSummary } from "@/api/client";
import { useBriefCoverImage } from "@/components/coverImage";
import { AnalysisRegister } from "@/components/analysisRegister";
import { Rail } from "@/components/rail";
import { RecordMasthead, RecordSection } from "@/components/recordArchetype";
import { CoverageAttribution, CoverageSpectrum, RefusedState } from "@/components/primitives";
import { EmptyState, ErrorState, PendingState, RetryableError } from "@/components/uiStates";

// The Brief's cover: the plate beside its identity, and the control that puts an
// image on it. The plate is always drawn, at a fixed ratio, so the mast holds the
// same two columns whether an image landed, is in flight, or was never added —
// the same reason the index draws its thumbnail plate unconditionally (#32). The
// token-and-object-URL dance itself is shared with that thumbnail
// (components/coverImage.tsx).
function BriefCover({
  url,
  cacheKey,
  upload,
}: {
  url: string | null;
  cacheKey: string | null;
  upload: UseMutationResult<BriefSummary, Error, File>;
}) {
  const { src, failed } = useBriefCoverImage(url, cacheKey);

  return (
    <div className="record-cover">
      {/* alt="" because the Brief's title, right beside it, names what this is a
          cover of — a cover image states nothing the record does not. */}
      <div className="record-plate">{src && <img src={src} alt="" />}</div>
      {failed && <ErrorState>Could not load the cover image.</ErrorState>}
      {url && !src && !failed && <PendingState>Loading cover image…</PendingState>}
      <label className="record-cover-control">
        {url ? "Replace cover image" : "Add a cover image"}
        <input
          type="file"
          accept={COVER_IMAGE_ACCEPT}
          disabled={upload.isPending}
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) upload.mutate(file);
            // Cleared so re-picking the same file still fires a change event.
            e.target.value = "";
          }}
        />
      </label>
      {upload.isPending && <PendingState>Uploading…</PendingState>}
      {upload.isError && <ErrorState>Could not upload this cover image: {upload.error.message}</ErrorState>}
    </div>
  );
}

// The Record archetype's owned registration (#34): same masthead and sections as
// a Story or an Article, on the bench stock rather than the corpus' ink sheet —
// because a Brief is yours and they are not. Ownership is stated in words too
// (the ledger's Owner cell), so the distinction survives greyscale.
//
// Since chapter 04 item 5 the record is one Story plus the generation it froze:
// the Story opens as its own record, the frozen analysis renders through the
// same register a live one does, and the rail carries the coverage spectrum and
// the ledger facts the way the plan's rail list says a record's facts travel.
export default function BriefDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const queryClient = useQueryClient();

  const query = useQuery({ queryKey: ["brief", id], queryFn: () => getBrief(id!), enabled: !!id });

  const remove = useMutation({
    mutationFn: () => deleteBrief(id!),
    onSuccess: () => router.push("/briefs"),
  });

  const uploadCover = useMutation({
    mutationFn: (file: File) => uploadBriefCoverImage(id!, file),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["brief", id] }),
  });

  if (query.isPending) return <PendingState>Loading Brief…</PendingState>;
  if (query.isError && query.error instanceof ApiError && query.error.status === 403)
    return <RefusedState>{query.error.message}</RefusedState>;
  if (query.isError)
    return (
      <RetryableError
        message={`Could not load this Brief: ${(query.error as Error).message}`}
        onRetry={() => query.refetch()}
        retrying={query.isFetching}
      />
    );

  if (!query.data) return <EmptyState><p>Brief not found.</p><Link href="/briefs">Back to My Briefs</Link></EmptyState>;

  const brief = query.data;
  const atCapacity = brief.articleCount >= brief.articleCapacityLimit;

  return (
    <main>
      <RecordMasthead
        owned
        folio="Intelligence Brief"
        back={{ to: "/briefs", label: "Back to My Briefs" }}
        title={brief.title}
        dek={brief.note}
        plate={<BriefCover url={brief.coverImageUrl} cacheKey={brief.coverImageKey} upload={uploadCover} />}
      />

      {/* What can be done to the artefact itself, on the artefact: the edit is the
          page's one command (DESIGN.md's command button), the delete a plain
          ruled control — the inks name source layers and validation states, and a
          destructive action is neither. */}
      <div className="record-actions">
        <Link className="record-command" href={`/briefs/${brief.id}/edit`}>
          Edit Brief
        </Link>
        <button type="button" onClick={() => remove.mutate()} disabled={remove.isPending}>
          {remove.isPending ? "Deleting…" : "Delete Brief"}
        </button>
      </div>
      {remove.isError && (
        <ErrorState>Could not delete this Brief: {(remove.error as Error).message}</ErrorState>
      )}

      <Rail
        aside={
          <>
            {/* The ledger facts, in the rail per chapter 02's content list: the
                mast carries the Brief's identity and its cover, and the facts
                about it travel beside the reading. The endpoint is owner-only
                (403 otherwise), so a Brief on screen is the reader's own — which
                is what the mast's stock says, said in words here as well. */}
            <RecordSection heading="Ledger">
              <dl className="record-note">
                <div>
                  <dt>Owner</dt>
                  <dd>You</dd>
                </div>
                <div>
                  <dt>Category</dt>
                  <dd>{brief.category}</dd>
                </div>
                <div>
                  <dt>Capacity</dt>
                  <dd>
                    {brief.articleCount}/{brief.articleCapacityLimit} evidence row
                    {brief.articleCapacityLimit === 1 ? "" : "s"}
                    {atCapacity ? " · full" : ""}
                  </dd>
                </div>
                <div>
                  <dt>Created</dt>
                  <dd>
                    <time dateTime={brief.createdAt}>{new Date(brief.createdAt).toLocaleDateString()}</time>
                  </dd>
                </div>
                <div>
                  <dt>Updated</dt>
                  <dd>
                    <time dateTime={brief.updatedAt}>{new Date(brief.updatedAt).toLocaleDateString()}</time>
                  </dd>
                </div>
              </dl>
            </RecordSection>
            <RecordSection heading="Coverage spectrum">
              <CoverageSpectrum spectrum={brief.story.coverageSpectrum} />
              {/* The credit the rating travels with, stated once for the one
                  spectrum this record draws. */}
              <CoverageAttribution />
            </RecordSection>
          </>
        }
      >
        {/* The half of the composition the join table used to bury: which Story
            this Brief is. Opened as its own record, because the Story is where
            the live coverage and the current analysis live — this Brief holds
            what was frozen, the Story holds what has happened since. */}
        <RecordSection heading="Story">
          <p className="record-prose">
            <Link href={`/stories/${brief.story.id}`}>{brief.story.title}</Link> ·{" "}
            {brief.story.articleCount} article{brief.story.articleCount === 1 ? "" : "s"} ·{" "}
            <Link href={`/stories/${brief.story.id}`}>read its record</Link>.
          </p>
          {brief.story.summary && <p className="record-prose">{brief.story.summary}</p>}
        </RecordSection>

        {/* The other half: the frozen generation and its citations, read by the
            same loader Story detail serves a fresh run through (#53), so a saved
            analysis renders identically to the one that was saved — and keeps
            rendering that way after its Story has been analysed again. */}
        <RecordSection heading="Saved analysis">
          {brief.analysis ? (
            <>
              <AnalysisRegister analysis={brief.analysis} />
              <p className="record-prose">
                Saved from its Story on{" "}
                <time dateTime={brief.analysis.completedAt}>
                  {new Date(brief.analysis.completedAt).toLocaleDateString()}
                </time>
                . These claims stay as they are while the reporting develops — the Story goes on being analysed
                again, and this Brief keeps what it froze.
              </p>
            </>
          ) : (
            <p className="record-prose">
              This Brief holds no saved analysis. Open its{" "}
              <Link href={`/stories/${brief.story.id}`}>Story</Link> and request one; saving it there can freeze it
              into this Brief.
            </p>
          )}
        </RecordSection>
      </Rail>
    </main>
  );
}
