"use client";

import { useEffect, useState, type ReactNode } from "react";
import { AlertDialog } from "@base-ui-components/react/alert-dialog";

// One dialog for every destructive command, in two weights. A plain confirm
// states the consequence and asks once. A typed confirm — `requireTyping` —
// keeps the destructive button disabled until that exact string is entered,
// because some actions (deleting an account) cannot be taken back and a
// misclick must not be able to reach them.
//
// There is no password prompt: Clerk holds the credential and the API cannot check one, so the
// typed confirmation is the guard against a misclick (a documented transition from the reference).
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  pending = false,
  error,
  requireTyping,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  children: ReactNode;
  confirmLabel: string;
  pending?: boolean;
  error?: string | null;
  requireTyping?: string;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const [typed, setTyped] = useState("");

  // A reopened dialog starts clean: a typed confirmation left half-entered
  // from a cancelled attempt must not pre-unlock the next one.
  useEffect(() => {
    if (!open) {
      setTyped("");
    }
  }, [open]);

  const unlocked = requireTyping === undefined || typed === requireTyping;

  return (
    <AlertDialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next && !pending) onCancel();
      }}
    >
      <AlertDialog.Portal>
        <AlertDialog.Backdrop className="confirm-backdrop" />
        <AlertDialog.Popup className="confirm-popup">
          <AlertDialog.Title render={<h2 />}>{title}</AlertDialog.Title>
          <AlertDialog.Description render={<p />}>{children}</AlertDialog.Description>
          {requireTyping !== undefined && (
            <>
              <p className="confirm-consequence">
                Type <strong>{requireTyping}</strong> to confirm.
              </p>
              <input
                className="confirm-type"
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
                autoComplete="off"
                spellCheck={false}
                aria-label={`Type ${requireTyping} to confirm`}
                disabled={pending}
              />
            </>
          )}
          {error && (
            <p className="confirm-consequence" role="alert">
              {error}
            </p>
          )}
          <div className="confirm-actions">
            <button type="button" className="confirm-destroy" disabled={pending || !unlocked} onClick={onConfirm}>
              {pending ? "Working…" : confirmLabel}
            </button>
            <button type="button" disabled={pending} onClick={onCancel}>
              Cancel
            </button>
          </div>
        </AlertDialog.Popup>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}
