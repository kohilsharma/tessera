"use client";

import { useSyncExternalStore } from "react";
import primitives from "./primitives.module.css";

// DESIGN.md §8: the label is `Publisher · 4 Sep`, never the evidence id — the id
// rides in data-evidence-id so the anchor still resolves (chapter 04 item 1).
//
// The reference formats in the reader's own timezone, in the browser only. Here the
// server renders first, so it formats in UTC and the browser re-renders in its own zone
// once hydrated; formatting both in whatever zone each side happens to be in would
// mismatch whenever the two zones put the instant on different days.
export function citationLabel(publisherName: string, publishedAt: string, timeZone?: string): string {
  const day = new Date(publishedAt).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone });
  return `${publisherName} · ${day}`;
}

const noSubscription = () => () => {};
const useHydrated = () =>
  useSyncExternalStore(noSubscription, () => true, () => false);

export function CitationChip({ evidenceId, publisher, publishedAt, href }: { evidenceId: string; publisher: string; publishedAt: string; href: string }) {
  const hydrated = useHydrated();
  return (
    <a className={primitives.citation} href={href} data-evidence-id={evidenceId}>
      {citationLabel(publisher, publishedAt, hydrated ? undefined : "UTC")}
    </a>
  );
}
