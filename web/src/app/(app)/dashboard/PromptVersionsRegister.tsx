"use client";

// Ported from frontend/src/pages/adminRegisters.tsx, PromptVersionsRegister (S01-15, #134). Markup, classes and copy are the
// reference's; the empty state no longer points at `npm run migrate`, which the new stack does not have.
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  CORE_CLAIM_TYPES,
  createPromptTemplate,
  setPromptTemplateCurrent,
  type CoreClaimType,
  type PromptTemplateSummary,
} from "@/api/client";
import { DashboardRegister, RegisterRow } from "@/components/dashboardArchetype";
import { EmptyState, EntryList, ErrorState, PendingState } from "@/components/uiStates";

// Creating a version or making one current refetches the console payload, which carries the register's rows.
function useConsoleRefresh() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["dashboard", "admin"] });
}

// #57: what a tuned version asks for, read as an operator reads it — the register's own
// summary of the parameters, so the difference between two versions is visible without
// opening anything. An empty tone or emphasis is stated as the default rather than as a
// blank cell.
function tuningSummary(template: PromptTemplateSummary): string {
  const { tone, lensEmphasis, claimCount, surfacedClaimTypes } = template.params;
  return [
    `${claimCount.min}–${claimCount.max} claims`,
    surfacedClaimTypes.join(", "),
    tone ? `tone: ${tone}` : "no tone set",
    lensEmphasis ? `emphasis: ${lensEmphasis}` : "no Lens emphasis",
  ].join(" · ");
}

// Chapter 07 item 7: one version's detail sheet. Opened from the row rather than
// being a page of its own, because a version is read where it is operated, beside
// the runs it produced. Shows all four params in full, which version is current,
// when it was created, and how many GenerationRuns reference it — the number that
// says what tuning reaches. It offers no edit control, deliberately: immutability
// is what makes a past run's version resolve to the parameters that actually
// wrote it, so an edit would silently rewrite the provenance of every run citing
// it. Tuning is creating a version.
function PromptVersionSheet({
  template,
  onClose,
  onDuplicate,
}: {
  template: PromptTemplateSummary;
  onClose: () => void;
  onDuplicate: () => void;
}) {
  const { tone, lensEmphasis, claimCount, surfacedClaimTypes } = template.params;
  return (
    <div className="prompt-sheet" role="region" aria-label={`Prompt version ${template.version}`}>
      <div className="prompt-sheet-head">
        <h3>{template.version}</h3>
        <button type="button" onClick={onClose}>Close</button>
      </div>
      <dl className="entry-register">
        <div>
          <dt>Status</dt>
          <dd>{template.isCurrent ? "Current" : "Retained"}</dd>
        </div>
        <div>
          <dt>Created</dt>
          <dd>{new Date(template.createdAt).toLocaleString()}</dd>
        </div>
        <div>
          <dt>Generation runs</dt>
          <dd>{template.generationRunCount ?? 0}</dd>
        </div>
        <div>
          <dt>Tone</dt>
          <dd>{tone || "not set"}</dd>
        </div>
        <div>
          <dt>Lens emphasis</dt>
          <dd>{lensEmphasis || "not set"}</dd>
        </div>
        <div>
          <dt>Claim count</dt>
          <dd>
            {claimCount.min}–{claimCount.max}
          </dd>
        </div>
        <div>
          <dt>Surfaced claim types</dt>
          <dd>{surfacedClaimTypes.join(", ")}</dd>
        </div>
      </dl>
      {/* The one mutation a version offers besides activation: start a new version
          from this one's parameters, so tuning is "change one thing" rather than
          retype four fields. It writes the form below, not the row — the version
          itself never changes. */}
      <div className="entry-action">
        <button type="button" onClick={onDuplicate}>
          Duplicate as a new version
        </button>
      </div>
    </div>
  );
}

// #57: prompt tuning. A register of the versions that exist, and a form that writes a
// new one — a version is created, never edited, so the only command on a row is making
// it current, and there is no way to leave the table with nothing current.
export default function PromptVersionsRegister({
  templates,
  claimCountRange,
}: {
  templates: PromptTemplateSummary[];
  claimCountRange: { min: number; max: number };
}) {
  const refresh = useConsoleRefresh();
  // The tuning form's own state. It starts at the shipped defaults rather than at
  // whatever is current, because a version is created, never edited — so this is a new
  // version being written, not a form over an existing row.
  const [version, setVersion] = useState("");
  const [tone, setTone] = useState("");
  const [lensEmphasis, setLensEmphasis] = useState("");
  const [claimMin, setClaimMin] = useState(3);
  const [claimMax, setClaimMax] = useState(6);
  const [surfacedClaimTypes, setSurfacedClaimTypes] = useState<CoreClaimType[]>([...CORE_CLAIM_TYPES]);
  // Chapter 07 item 7: the version whose sheet is open. One at a time, opened from
  // the row and closed from the sheet.
  const [openSheet, setOpenSheet] = useState<PromptTemplateSummary | null>(null);

  // Creating a version or making one current refetches this register. Prompt
  // configuration affects only the next analysis request.
  const tune = useMutation({
    mutationFn: () =>
      createPromptTemplate({
        version,
        params: { tone, lensEmphasis, claimCount: { min: claimMin, max: claimMax }, surfacedClaimTypes },
      }),
    onSuccess: () => {
      setVersion("");
      void refresh();
    },
  });
  const current = useMutation({ mutationFn: setPromptTemplateCurrent, onSuccess: refresh });
  // Two commands in one register, so firing either clears the other's refusal: a
  // mutation keeps its error until it is reset, and a failed Create would otherwise stay
  // stated above the register through a later successful activation.
  const command = (fire: () => void): void => {
    tune.reset();
    current.reset();
    fire();
  };

  return (
    <DashboardRegister
      heading="Prompt versions"
      folio={templates.find((template) => template.isCurrent)?.version ?? "none current"}
    >
      {(tune.error || current.error) && <ErrorState>{tune.error?.message ?? current.error?.message}</ErrorState>}
      {tune.isSuccess && (
        <PendingState>
          Version {tune.data.version} created. Make it current to serve it — its first matching analysis is generated
          under that version.
        </PendingState>
      )}
      {current.isSuccess && (
        <PendingState>
          Version {current.data.version} is current. Analyses already produced under this exact version may be
          reused; other prompt versions do not match.
        </PendingState>
      )}
      {templates.length === 0 ? (
        <EmptyState>
          <p>
            No prompt versions: the database holds none. The pipeline falls back to the shipped prompt until one exists.
          </p>
        </EmptyState>
      ) : (
        <EntryList>
          {templates.map((template) => (
            <RegisterRow
              key={template.id}
              name={template.version}
              note={tuningSummary(template)}
              meta={[
                { term: "Status", value: template.isCurrent ? "Current" : "Retained" },
                { term: "Created", value: new Date(template.createdAt).toLocaleString() },
              ]}
              action={
                <>
                  {/* The row's name opens the sheet rather than a record page: a
                      version has no route of its own, and the sheet is where its
                      four params are read in full. */}
                  <button type="button" onClick={() => setOpenSheet(template)}>
                    Open
                  </button>
                  {template.isCurrent ? undefined : (
                  <button
                    type="button"
                    disabled={current.isPending && current.variables === template.id}
                    onClick={() => command(() => current.mutate(template.id))}
                  >
                    {current.isPending && current.variables === template.id ? "Activating…" : "Make current"}
                  </button>
                  )}
                </>
              }
            />
          ))}
        </EntryList>
      )}

      {/* Chapter 07 item 7: the open version's detail sheet, directly under the
          register list it was opened from. */}
      {openSheet && (
        <PromptVersionSheet
          template={openSheet}
          onClose={() => setOpenSheet(null)}
          onDuplicate={() => {
            // Prefills the create form below rather than writing anything: the
            // duplicate does not exist until an operator labels and submits it.
            setTone(openSheet.params.tone);
            setLensEmphasis(openSheet.params.lensEmphasis);
            setClaimMin(openSheet.params.claimCount.min);
            setClaimMax(openSheet.params.claimCount.max);
            setSurfacedClaimTypes([...openSheet.params.surfacedClaimTypes]);
            setOpenSheet(null);
          }}
        />
      )}

      {/* Tuning is writing a version, so this is a form rather than controls on a row.
          What it cannot offer is the point (ADR-0021): there is no field here for the
          citation check, because that check is not configuration — it is code below the
          prompt, and a claim that fails it is dropped whatever this form says. */}
      <form
        className="filter-register"
        aria-label="Create a prompt version"
        onSubmit={(event) => {
          event.preventDefault();
          command(() => tune.mutate());
        }}
      >
        <label className="filter-field">
          Version label{" "}
          <input value={version} onChange={(e) => setVersion(e.target.value)} placeholder="2026-10-01-plainer" />
        </label>{" "}
        <label className="filter-field">
          Tone <input value={tone} onChange={(e) => setTone(e.target.value)} placeholder="plainer sentences" />
        </label>{" "}
        <label className="filter-field">
          Lens emphasis{" "}
          <input value={lensEmphasis} onChange={(e) => setLensEmphasis(e.target.value)} placeholder="what to weigh" />
        </label>{" "}
        <label className="filter-field">
          Fewest claims{" "}
          <input
            type="number"
            min={claimCountRange.min}
            max={claimCountRange.max}
            value={claimMin}
            onChange={(e) => setClaimMin(Number(e.target.value))}
          />
        </label>{" "}
        <label className="filter-field">
          Most claims{" "}
          <input
            type="number"
            min={claimCountRange.min}
            max={claimCountRange.max}
            value={claimMax}
            onChange={(e) => setClaimMax(Number(e.target.value))}
          />
        </label>{" "}
        {/* A group rather than a fieldset: the pill treatment these controls share is an
            inline-flex row, which a legend does not sit inside. role="group" +
            aria-label carries the same grouping to a screen reader without a second
            layout to maintain. */}
        <div className="filter-field" role="group" aria-label="Claim types surfaced">
          Surfaced{" "}
          {CORE_CLAIM_TYPES.map((claimType) => (
            <label key={claimType}>
              <input
                type="checkbox"
                checked={surfacedClaimTypes.includes(claimType)}
                onChange={(e) =>
                  setSurfacedClaimTypes((held) =>
                    e.target.checked
                      ? // Rebuilt from the canonical order rather than appended to, so
                        // the same three boxes always produce the same list — and
                        // therefore the same prompt.
                        CORE_CLAIM_TYPES.filter((candidate) => candidate === claimType || held.includes(candidate))
                      : held.filter((candidate) => candidate !== claimType),
                  )
                }
              />{" "}
              {claimType}
            </label>
          ))}
        </div>{" "}
        <div className="entry-action">
          <button type="submit" disabled={tune.isPending || version.trim() === ""}>
            {tune.isPending ? "Creating…" : "Create version"}
          </button>
        </div>
      </form>
    </DashboardRegister>
  );
}
