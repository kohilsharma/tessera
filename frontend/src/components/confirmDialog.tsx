import { useEffect, useState, type ReactNode } from "react";
import { AlertDialog } from "@base-ui-components/react/alert-dialog";

// One dialog for every destructive command, in two weights. A plain confirm
// states the consequence and asks once. A typed confirm — `requireTyping` —
// keeps the destructive button disabled until that exact string is entered,
// because some actions (deleting an account) cannot be taken back and a
// misclick must not be able to reach them.
//
// `requirePassword` is the self-deletion case: the backend asks for the
// caller's current password so a borrowed tab cannot delete the account, and
// the dialog is where that is collected — handed back to `onConfirm`, which
// is where the caller already holds the rest of the request.
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  pending = false,
  error,
  requireTyping,
  requirePassword = false,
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
  requirePassword?: boolean;
  onConfirm: (input: { password: string }) => void;
  onCancel: () => void;
}) {
  const [typed, setTyped] = useState("");
  const [password, setPassword] = useState("");

  // A reopened dialog starts clean: a typed confirmation left half-entered
  // from a cancelled attempt must not pre-unlock the next one.
  useEffect(() => {
    if (!open) {
      setTyped("");
      setPassword("");
    }
  }, [open]);

  const unlocked =
    (requireTyping === undefined || typed === requireTyping) &&
    (!requirePassword || password.length > 0);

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
          {requirePassword && (
            <input
              className="confirm-type"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              aria-label="Your current password"
              disabled={pending}
            />
          )}
          {error && (
            <p className="confirm-consequence" role="alert">
              {error}
            </p>
          )}
          <div className="confirm-actions">
            <button type="button" className="confirm-destroy" disabled={pending || !unlocked} onClick={() => onConfirm({ password })}>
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
