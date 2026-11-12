"use client";

// Ported from frontend/src/pages/AdminDashboard.tsx (S01-13, S01-19, S01-21). The Accounts and Corpus counts registers, the
// ingestion connectors and runs, the clustering runs, review queue and Story merge, and the Publisher register are the
// reference's, unchanged. Every other register needs routes that are not on FastAPI yet (the Entity resolution queues), so it
// keeps its place and heading and says which ticket brings it. The payload still carries their data: GET /dashboard/admin is ported whole.
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { ANALYSIS_TEXT_MODES, getAdminDashboard, USER_ROLES, type CorpusCounts } from "@/api/client";
import {
  CountPlates,
  DashboardOnward,
  DashboardPage,
  DashboardRegister,
  RegisterRow,
} from "@/components/dashboardArchetype";
import { EntryList, NoticeState } from "@/components/uiStates";
import DashboardShell from "./DashboardShell";
import { ClusteringReviewRegister, ClusteringRunsRegister, StoryMergeRegister } from "./ClusteringRegisters";
import { IngestionConnectorsRegister, IngestionRunsRegister } from "./IngestionRegisters";
import PromptVersionsRegister from "./PromptVersionsRegister";
import PublisherRegister from "./PublisherRegister";

// Chapter 07 item 8: the corpus as counts, in the console's own register vocabulary — plates for standing totals, rows
// for the analysis-mode ladder and the assignment split. Not a stats tile: the numbers exist to be read against each
// other, which is what a register is for.
//
// The two counts that explain a surprise are labelled as answers: how many articles can never cluster (the firehose's
// `metadata_only` rows), and how many Stories sit outside the clustering recency window.
function CorpusCountsRegister({ counts }: { counts: CorpusCounts }) {
  const neverClusters = counts.analysisModes
    .filter((row) => row.mode === "metadata_only")
    .reduce((sum, row) => sum + row.articleCount, 0);
  const outsideWindow = counts.stories.total - counts.stories.insideRecencyWindow;
  return (
    <DashboardRegister
      heading="Corpus counts"
      folio={`as the database stands · recency window ${counts.recencyWindowHours}h`}
    >
      <p className="record-prose">
        {neverClusters.toLocaleString()} Article{neverClusters === 1 ? "" : "s"} hold metadata only and can never
        cluster — they are GDELT graph fuel, not reader fuel. {outsideWindow.toLocaleString()} of{" "}
        {counts.stories.total.toLocaleString()} Stories sit outside the {counts.recencyWindowHours}-hour recency window
        and cannot accept another article until reporting moves them.
      </p>
      <EntryList>
        {counts.analysisModes.map((row) => (
          <RegisterRow
            key={row.mode}
            name={ANALYSIS_TEXT_MODES[row.mode].label}
            meta={[
              { term: "Articles", value: row.articleCount.toLocaleString() },
              { term: "Clustered", value: row.clusteredCount.toLocaleString() },
            ]}
          />
        ))}
        <RegisterRow
          name="Stories"
          meta={[
            { term: "Total", value: counts.stories.total.toLocaleString() },
            { term: "Curated", value: counts.stories.curated.toLocaleString() },
            { term: "In window", value: counts.stories.insideRecencyWindow.toLocaleString() },
          ]}
        />
        <RegisterRow
          name="Story assignments"
          meta={[
            { term: "Auto-accepted", value: counts.assignments.autoAccepted.toLocaleString() },
            { term: "Pending review", value: counts.assignments.pendingReview.toLocaleString() },
            { term: "Unassigned", value: counts.assignments.unassigned.toLocaleString() },
          ]}
        />
        {counts.users.map((users) => (
          <RegisterRow
            key={users.role}
            name={`${users.role} accounts`}
            meta={[
              { term: "Active", value: users.active.toLocaleString() },
              { term: "Inactive", value: users.inactive.toLocaleString() },
            ]}
          />
        ))}
      </EntryList>
      <CountPlates
        counts={[
          { term: "Publishers", value: counts.publishers },
          { term: "Entities", value: counts.entities },
          { term: "Entity edges", value: counts.entityEdges },
          { term: "Merge proposals", value: counts.mergeProposalsOutstanding },
        ]}
      />
    </DashboardRegister>
  );
}

// A register whose routes belong to a later stage 01 ticket: it holds its place in the reference's order, so the page
// reads as the finished console will, and names the ticket that fills it (the parity map lists the same owners).
function PlaceholderRegister({ heading, ticket }: { heading: string; ticket: string }) {
  return (
    <DashboardRegister heading={heading} folio="not on the new stack yet">
      <NoticeState>This register arrives with {ticket}.</NoticeState>
    </DashboardRegister>
  );
}

// The Admin surface (#36, #39, #49, #50, #52, #57, #66, #67): operator registers in four shapes, so they are told apart
// before they are read — standing totals as plates, the connector fleet and the two review queues as registers an
// operator acts on, ingestion, clustering and resolution history as ledgers of runs, the Story merge and prompt tuning
// as command forms, publishers as a coverage register.
export default function AdminDashboard() {
  const query = useQuery({ queryKey: ["dashboard", "admin"], queryFn: getAdminDashboard });

  return (
    <DashboardShell query={query}>
      {(data) => (
        <DashboardPage
          role="admin"
          folio="Admin dashboard"
          title="Operator console"
          dek="Accounts, ingestion connectors and their run history, and the publishers behind the corpus."
        >
          <DashboardRegister
            heading="Accounts"
            folio={`${USER_ROLES.length} roles`}
            command={
              <Link className="index-action" href="/admin/users">
                Manage users
              </Link>
            }
          >
            {/* Plates come from the role list, so a fourth role needs no edit here. */}
            <CountPlates counts={USER_ROLES.map((role) => ({ term: role, value: data.userCounts[role] }))} />
          </DashboardRegister>

          <CorpusCountsRegister counts={data.corpusCounts} />

          <IngestionConnectorsRegister connectors={data.connectors} />
          <IngestionRunsRegister runs={data.ingestionRuns} />
          <ClusteringRunsRegister runs={data.clusteringRuns} />
          <PlaceholderRegister heading="Entity resolution runs" ticket="S01-22 (#141)" />
          <ClusteringReviewRegister />
          <PlaceholderRegister heading="Entity merge review" ticket="S01-22 (#141)" />
          <StoryMergeRegister />
          <PromptVersionsRegister templates={data.promptTemplates} claimCountRange={data.promptClaimCountRange} />

          <PublisherRegister />

          <DashboardOnward
            links={[
              { to: "/stories", label: "Browse Stories" },
              { to: "/search", label: "Search the corpus" },
            ]}
          />
        </DashboardPage>
      )}
    </DashboardShell>
  );
}
