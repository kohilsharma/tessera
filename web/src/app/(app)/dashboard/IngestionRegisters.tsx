"use client";

// Ported from frontend/src/pages/AdminDashboard.tsx (S01-19): the connector fleet and the ingestion run ledger, unchanged in
// markup and behaviour. Only the router link, the import paths and the worker hint (now the Celery worker) differ.
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { AlertDialog } from "@base-ui-components/react/alert-dialog";
import {
  createIngestionConnector,
  deleteIngestionConnector,
  runIngestionConnector,
  setConnectorEnabled,
  updateIngestionConnector,
  type ConnectorKind,
  type ConnectorSummary,
  type IngestionRunSummary,
} from "@/api/client";
import { DashboardRegister, RegisterRow } from "@/components/dashboardArchetype";
import { Field } from "@/components/formArchetype";
import { EmptyState, EntryList, ErrorState, NoticeState, PendingState } from "@/components/uiStates";

// One line per run, shared with the other run ledgers when they arrive: when it started and how long it took.
export function runTiming(run: { startedAt: string; completedAt: string | null }): string {
  const started = new Date(run.startedAt);
  if (!run.completedAt) return `${started.toLocaleString()} · in flight`;
  const seconds = (new Date(run.completedAt).getTime() - started.getTime()) / 1000;
  return `${started.toLocaleString()} · ${seconds.toFixed(1)}s`;
}

export const RUN_STATUS_LABEL: Record<IngestionRunSummary["status"], string> = {
  running: "Running",
  succeeded: "Succeeded",
  failed: "Failed",
};

// Mirrors CONNECTOR_KINDS in backend/src/entities/IngestionConnector.ts. Named
// the way CONTEXT.md and ADR-0018 name the four ingestion surfaces, because
// `gdelt_gkg` is a column value rather than something an operator says.
const CONNECTOR_KIND_LABEL: Record<ConnectorKind, string> = {
  gdelt_gkg: "GDELT GKG firehose",
  gdelt_doc: "GDELT DOC API",
  rss: "RSS feed",
  readability: "Readability extraction",
};
const CONNECTOR_KINDS = Object.keys(CONNECTOR_KIND_LABEL) as ConnectorKind[];
type ConnectorDraft = { id?: string; name: string; kind: ConnectorKind; endpoint: string; feedProvidesFullText: boolean | null };

function connectorDraft(connector?: ConnectorSummary): ConnectorDraft {
  return {
    id: connector?.id,
    name: connector?.name ?? "",
    kind: connector?.kind ?? "rss",
    endpoint: connector?.endpoint ?? "",
    feedProvidesFullText: connector?.feedProvidesFullText ?? false,
  };
}

function ConnectorEditor({
  draft,
  pending,
  error,
  onChange,
  onCancel,
  onSubmit,
}: {
  draft: ConnectorDraft;
  pending: boolean;
  error: string | null;
  onChange: (next: ConnectorDraft) => void;
  onCancel: () => void;
  onSubmit: () => void;
}) {
  // `Field` rather than a hand-rolled label-and-input: it is what every other form
  // on the product draws, and it wires aria-invalid and aria-describedby to the
  // one line under the control, which a copy of the markup silently drops.
  return (
    <form className="form-panel" aria-label={draft.id ? "Edit connector" : "Create connector"} onSubmit={(event) => { event.preventDefault(); onSubmit(); }}>
      {error && <ErrorState>{error}</ErrorState>}
      <Field id="connector-name" label="Name" hint="How this connector is listed here. Two connectors cannot share one.">
        {(field) => <input {...field} value={draft.name} disabled={pending} onChange={(event) => onChange({ ...draft, name: event.target.value })} required />}
      </Field>
      <Field
        id="connector-kind"
        label="Kind"
        hint={
          draft.id
            ? "Which ingestion surface this connector reads (ADR-0018)."
            : "Only an RSS feed can be created — the GDELT connectors are seeded once each and Readability is not a source."
        }
      >
        {(field) => (
          <select {...field} value={draft.kind} disabled={pending} onChange={(event) => onChange({ ...draft, kind: event.target.value as ConnectorKind })}>
            {(draft.id ? CONNECTOR_KINDS : (["rss"] as ConnectorKind[])).map((kind) => (
              <option key={kind} value={kind}>{CONNECTOR_KIND_LABEL[kind]}</option>
            ))}
          </select>
        )}
      </Field>
      <Field
        id="connector-endpoint"
        label="Endpoint"
        hint={draft.kind === "readability" ? "Readability discovers nothing, so this names the pass rather than an address." : "The address this connector reads."}
      >
        {(field) => <input {...field} value={draft.endpoint} disabled={pending} onChange={(event) => onChange({ ...draft, endpoint: event.target.value })} required />}
      </Field>
      {/* Only RSS carries a feed policy; the column is null for every other kind,
          so the control exists exactly where the value is meaningful. The control
          is the inverse of the stored field, because the stored field states a
          fact about the feed while what it configures is whether the extraction
          pass should fetch this publisher's pages later (chapter 07 item 2). */}
      {draft.kind === "rss" && (
        <label className="filter-field">
          <input
            type="checkbox"
            checked={draft.feedProvidesFullText === false}
            disabled={pending}
            onChange={(event) => onChange({ ...draft, feedProvidesFullText: !event.target.checked })}
          />
          Fetch the full article page
          <p className="form-field-hint">
            Leave off when the feed carries complete bodies. Turn on when it only offers excerpts, so the Readability
            pass fetches the article page.
          </p>
        </label>
      )}
      <div className="record-actions">
        <button type="submit" disabled={pending}>{pending ? "Saving…" : draft.id ? "Save connector" : "Create connector"}</button>
        <button type="button" disabled={pending} onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

// Deleting a connector is the only command on this console with no undo, so it
// interrupts and holds focus (Base UI, per DESIGN.md §9) rather than riding on
// the browser's confirm(), which cannot say what survives in more than one line.
function ConfirmConnectorDelete({
  connector,
  pending,
  onCancel,
  onConfirm,
}: {
  connector: ConnectorSummary | null;
  pending: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <AlertDialog.Root open={connector !== null} onOpenChange={(open) => { if (!open) onCancel(); }}>
      <AlertDialog.Portal>
        <AlertDialog.Backdrop className="confirm-backdrop" />
        <AlertDialog.Popup className="confirm-popup">
          <AlertDialog.Title render={<h2 />}>Delete {connector?.name}?</AlertDialog.Title>
          <AlertDialog.Description render={<p />}>
            Its configuration is removed and it stops being scheduled.
          </AlertDialog.Description>
          {/* The ticket's own requirement: say what happens to the runs instead of
              cascading quietly. Both halves are stated before the press, not after. */}
          <p className="confirm-consequence">
            Its ingestion run history is kept and stays readable under this name, and the Articles it
            discovered remain in the corpus.
          </p>
          <div className="confirm-actions">
            <button type="button" className="confirm-destroy" disabled={pending} onClick={onConfirm}>
              {pending ? "Deleting…" : "Delete connector"}
            </button>
            <button type="button" disabled={pending} onClick={onCancel}>Keep it</button>
          </div>
        </AlertDialog.Popup>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

export function IngestionConnectorsRegister({ connectors }: { connectors: ConnectorSummary[] }) {
  const queryClient = useQueryClient();
  const [editor, setEditor] = useState<ConnectorDraft | null>(null);
  // The outcome carries whether it was a deletion rather than being recovered by reading the server's sentence: the message is
  // prose the API owns and may reword, and a rendering decision should not depend on its first two words.
  const [connectorNotice, setConnectorNotice] = useState<{ text: string; runsRetained: number } | null>(null);
  const [pendingDelete, setPendingDelete] = useState<ConnectorSummary | null>(null);

  // Connector commands previously refreshed the combined Publisher payload too.
  const invalidate = () => Promise.all([
    queryClient.invalidateQueries({ queryKey: ["dashboard", "admin"] }),
    queryClient.invalidateQueries({ queryKey: ["admin", "publishers"] }),
  ]);
  const run = useMutation({ mutationFn: runIngestionConnector, onSuccess: invalidate });
  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => setConnectorEnabled(id, enabled),
    onSuccess: invalidate,
  });
  const create = useMutation({
    mutationFn: createIngestionConnector,
    onSuccess: (connector) => { invalidate(); setEditor(null); setConnectorNotice({ text: `${connector.name} created.`, runsRetained: 0 }); },
  });
  const update = useMutation({
    mutationFn: ({ id, input }: { id: string; input: ConnectorDraft }) => updateIngestionConnector(id, input),
    onSuccess: (connector) => { invalidate(); setEditor(null); setConnectorNotice({ text: `${connector.name} updated.`, runsRetained: 0 }); },
  });
  const remove = useMutation({
    mutationFn: deleteIngestionConnector,
    onSuccess: (result) => { invalidate(); setPendingDelete(null); setConnectorNotice({ text: result.message, runsRetained: result.runsRetained }); },
  });
  const commandError = run.error?.message ?? toggle.error?.message ?? create.error?.message ?? update.error?.message ?? remove.error?.message ?? null;

  // Firing either connector command clears the other's refusal first: a mutation keeps its error until it is reset, so a failed
  // Run would otherwise stay stated above the register through a later successful Disable, describing something that is no
  // longer true. Each register below resets only its own, for the same reason.
  function command(fire: () => void): void {
    run.reset();
    toggle.reset();
    create.reset();
    update.reset();
    remove.reset();
    fire();
  }

  return (
    <DashboardRegister
      heading="Ingestion connectors"
      folio={`${connectors.filter((connector) => connector.enabled).length} of ${connectors.length} enabled`}
      command={<button type="button" onClick={() => { setConnectorNotice(null); setEditor(connectorDraft()); }}>Add connector</button>}
    >
      {connectorNotice && <NoticeState>{connectorNotice.text}</NoticeState>}
      {editor && (
        <ConnectorEditor
          draft={editor}
          pending={create.isPending || update.isPending}
          error={create.error?.message ?? update.error?.message ?? null}
          onChange={setEditor}
          onCancel={() => { create.reset(); update.reset(); setEditor(null); }}
          onSubmit={() => {
            setConnectorNotice(null);
            if (editor.id) {
              const { id, ...input } = editor;
              update.mutate({ id, input });
            }
            else create.mutate(editor);
          }}
        />
      )}
      {/* A refused command is this register's failure, not the page's:
          the payload loaded fine, so DashboardShell's error treatment
          would be a lie. Same treatment, stated where it happened. */}
      {commandError && <ErrorState>{commandError}</ErrorState>}
      {/* #42: Run enqueues, so an accepted command has produced nothing
          to look at yet — and with the worker stopped, which is most of
          the time, it will not. Saying so is the difference between a
          queued run and a button that did nothing. The pending treatment
          because that is exactly what it is: a run that has not happened. */}
      {run.isSuccess && (
        <PendingState>
          Run queued. Runs appear under Ingestion runs once the worker has executed them — start it with{" "}
          <code>uv run tessera worker</code> in <code>server/</code>.
        </PendingState>
      )}
      {connectors.length === 0 ? (
        <EmptyState>
          <p>
            No connectors. Restore and adopt a corpus clone using server/README.md.
          </p>
        </EmptyState>
      ) : (
        <EntryList>
          {connectors.map((connector) => (
            <RegisterRow
              key={connector.id}
              name={connector.name}
              // An http(s) endpoint opens at its source in a new tab; the
              // extraction pass's `internal:readability` is not an address, so
              // it stays text. Branching on the scheme rather than the kind, so
              // a future internal pseudo-endpoint needs no change here.
              note={
                /^https?:\/\//.test(connector.endpoint) ? (
                  <a href={connector.endpoint} target="_blank" rel="noopener noreferrer">
                    {connector.endpoint}
                  </a>
                ) : (
                  connector.endpoint
                )
              }
              meta={[
                { term: "Kind", value: CONNECTOR_KIND_LABEL[connector.kind] },
                { term: "Status", value: connector.enabled ? "Enabled" : "Disabled" },
              ]}
              action={
                <>
                  {/* Only this row's button reports in flight: an
                      operator queueing one feed has not lost the others.
                      A disabled connector is refused server-side, so the
                      button is not offered at all. */}
                  <button
                    type="button"
                    disabled={!connector.enabled || (run.isPending && run.variables === connector.id)}
                    onClick={() => command(() => run.mutate(connector.id))}
                  >
                    {run.isPending && run.variables === connector.id ? "Queueing…" : "Run"}
                  </button>
                  <button
                    type="button"
                    disabled={toggle.isPending && toggle.variables?.id === connector.id}
                    onClick={() => command(() => toggle.mutate({ id: connector.id, enabled: !connector.enabled }))}
                  >
                    {connector.enabled ? "Disable" : "Enable"}
                  </button>
                  <button type="button" disabled={remove.isPending && remove.variables === connector.id} onClick={() => { setConnectorNotice(null); setEditor(connectorDraft(connector)); }}>
                    Edit
                  </button>
                  <button type="button" disabled={remove.isPending && remove.variables === connector.id} onClick={() => {
                    setConnectorNotice(null);
                    command(() => setPendingDelete(connector));
                  }}>
                    Delete
                  </button>
                </>
              }
            />
          ))}
        </EntryList>
      )}
      {/* Only when there is history to have kept: a connector that never ran
          has none, and saying otherwise would be the same kind of guess the
          outcome message exists to remove. */}
      {(connectorNotice?.runsRetained ?? 0) > 0 && (
        <p className="record-prose">Its run history stays in the ledger below, under the name it had.</p>
      )}
      <ConfirmConnectorDelete
        connector={pendingDelete}
        pending={remove.isPending}
        onCancel={() => setPendingDelete(null)}
        onConfirm={() => pendingDelete && remove.mutate(pendingDelete.id)}
      />
    </DashboardRegister>
  );
}

// ADR-0024: read from Postgres, not the queue, so this register is populated whether or not the worker is running, and a run queued
// a moment ago is simply not here yet.
export function IngestionRunsRegister({ runs }: { runs: IngestionRunSummary[] }) {
  return (
    <DashboardRegister
      heading="Ingestion runs"
      folio={`${runs.length} most recent`}
    >
      {runs.length === 0 ? (
        <EmptyState>
          <p>
            No connector has run yet. The worker runs every enabled connector on the quarter hour; press Run above to queue one now.
          </p>
        </EmptyState>
      ) : (
        <EntryList>
          {runs.map((ingestionRun) => (
            <RegisterRow
              key={ingestionRun.id}
              name={ingestionRun.connectorName}
              // The error summary rides the note line so a failed run is
              // diagnosable here rather than in the server log (story 10).
              note={`${runTiming(ingestionRun)}${ingestionRun.errorSummary ? ` · ${ingestionRun.errorSummary}` : ""}${
                // Chapter 07 item 4: a run whose articles are unattributable
                // says so — before the linkage migration, counts above zero
                // had nowhere to land, and a number that opens nothing is a
                // lie of a subtler kind than a wrong list.
                !ingestionRun.articlesLinked && (ingestionRun.inserted > 0 || ingestionRun.enriched > 0)
                  ? " · articles unattributable (run predates the linkage)"
                  : ""
              }`}
              meta={[
                { term: "Status", value: RUN_STATUS_LABEL[ingestionRun.status] },
                { term: "Discovered", value: ingestionRun.discovered },
                // Chapter 07 item 4: a clickable count lands on exactly the
                // rows it counted, through the run's own drill-down page —
                // no membership filter, because most of a run's rows are
                // unclustered and the reader index would show fewer than
                // the number states. A run with no linked articles — every
                // run before the linkage migration — is stated as that on
                // the note line rather than linked.
                {
                  term: "Inserted",
                  value: ingestionRun.articlesLinked && ingestionRun.inserted > 0 ? (
                    <Link href={`/admin/ingestion-runs/${ingestionRun.id}?kind=inserted`}>{ingestionRun.inserted}</Link>
                  ) : (
                    ingestionRun.inserted
                  ),
                },
                {
                  term: "Enriched",
                  value: ingestionRun.articlesLinked && ingestionRun.enriched > 0 ? (
                    <Link href={`/admin/ingestion-runs/${ingestionRun.id}?kind=enriched`}>{ingestionRun.enriched}</Link>
                  ) : (
                    ingestionRun.enriched
                  ),
                },
                { term: "Duplicate", value: ingestionRun.duplicate },
                { term: "Rejected", value: ingestionRun.rejectedByPolicy },
                { term: "Failed", value: ingestionRun.failed },
              ]}
            />
          ))}
        </EntryList>
      )}
    </DashboardRegister>
  );
}
