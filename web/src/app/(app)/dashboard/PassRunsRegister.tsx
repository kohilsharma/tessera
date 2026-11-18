"use client";

import type { ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import type { IngestionRunStatus } from "@/api/client";
import { DashboardRegister, RegisterRow } from "@/components/dashboardArchetype";
import { EmptyState, EntryList, ErrorState, PendingState } from "@/components/uiStates";
import { useConsoleRefresh } from "./consoleRefresh";

// One line per run, shared by every run ledger: when it started and how long it took.
export function runTiming(run: { startedAt: string; completedAt: string | null }): string {
  const started = new Date(run.startedAt);
  if (!run.completedAt) return `${started.toLocaleString()} · in flight`;
  const seconds = (new Date(run.completedAt).getTime() - started.getTime()) / 1000;
  return `${started.toLocaleString()} · ${seconds.toFixed(1)}s`;
}

export const RUN_STATUS_LABEL: Record<IngestionRunStatus, string> = {
  running: "Running",
  succeeded: "Succeeded",
  failed: "Failed",
};

type PassRun = {
  id: string;
  status: IngestionRunStatus;
  startedAt: string;
  completedAt: string | null;
  errorSummary: string | null;
};

// The ledger of a pass over the whole corpus (clustering, entity resolution): its command sits on
// the register rather than on a row, because there is one pass over everything and nothing to name.
// History is read from Postgres, so this renders whether or not the worker is running. A queued
// pass refetches the console; the run appears once the worker has executed it.
export function PassRunsRegister<Run extends PassRun>({
  heading,
  runs,
  trigger,
  commandLabel,
  queued,
  empty,
  pass,
  meta,
}: {
  heading: string;
  runs: Run[];
  trigger: () => Promise<unknown>;
  commandLabel: string;
  queued: ReactNode;
  empty: ReactNode;
  pass: string;
  meta: (run: Run) => { term: string; value: ReactNode }[];
}) {
  const refresh = useConsoleRefresh();
  const command = useMutation({ mutationFn: trigger, onSuccess: refresh });

  return (
    <DashboardRegister
      heading={heading}
      folio={`${runs.length} most recent`}
      command={
        <button type="button" disabled={command.isPending} onClick={() => command.mutate()}>
          {command.isPending ? "Queueing…" : commandLabel}
        </button>
      }
    >
      {command.error && <ErrorState>{command.error.message}</ErrorState>}
      {command.isSuccess && <PendingState>{queued}</PendingState>}
      {runs.length === 0 ? (
        <EmptyState>{empty}</EmptyState>
      ) : (
        <EntryList>
          {runs.map((run) => (
            <RegisterRow
              key={run.id}
              name={`${pass} · ${RUN_STATUS_LABEL[run.status]}`}
              note={`${runTiming(run)}${run.errorSummary ? ` · ${run.errorSummary}` : ""}`}
              meta={meta(run)}
            />
          ))}
        </EntryList>
      )}
    </DashboardRegister>
  );
}
