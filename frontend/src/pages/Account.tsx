import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import {
  deleteAccount,
  getMe,
  logout,
  updateColorMode,
  updateEmail,
  updatePassword,
  type User,
} from "../api/client";
import { Field } from "../components/formArchetype";
import { ConfirmDialog } from "../components/confirmDialog";
import { PendingState, RetryableError } from "../components/uiStates";
import { COLOR_MODES, themeForRole, type ColorMode } from "../theme";

// The reader's own words for the three stored values. 'system' is named for what
// it defers to, because that is the whole difference between it and the other two.
const MODE_LABELS: Record<ColorMode, string> = {
  system: "Match my device",
  light: "Always light",
  dark: "Always dark",
};

export default function Account() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: ["me"], queryFn: getMe });

  // Three separate forms, not one: a refused password confirmation must not
  // also lose a typed email. Each owns its own state and its own error.
  const [emailDraft, setEmailDraft] = useState<string | null>(null);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [deleting, setDeleting] = useState(false);

  // Written straight into ["me"] rather than invalidated: ThemeSync reads that
  // cache entry, so the answer *is* the repaint. An invalidate would repaint on
  // the refetch instead, one round trip after the reader chose.
  const saveCache = (user: User) => queryClient.setQueryData(["me"], user);
  const setMode = useMutation({
    mutationFn: updateColorMode,
    onSuccess: saveCache,
  });
  const saveEmail = useMutation({
    mutationFn: updateEmail,
    onSuccess: (user: User) => {
      saveCache(user);
      setEmailDraft(null);
    },
  });
  const savePassword = useMutation({
    mutationFn: (input: { currentPassword: string; newPassword: string }) => updatePassword(input.currentPassword, input.newPassword),
    onSuccess: () => {
      setCurrentPassword("");
      setNewPassword("");
    },
  });
  const removeAccount = useMutation({
    mutationFn: deleteAccount,
    onSuccess: () => navigate("/login"),
  });

  function onLogout() {
    logout();
    navigate("/login");
  }

  if (query.isPending) return <PendingState>Loading account…</PendingState>;
  if (query.isError)
    return (
      <RetryableError
        message={`Could not load account: ${query.error.message}`}
        onRetry={() => query.refetch()}
        retrying={query.isFetching}
      />
    );

  const me = query.data;
  const theme = themeForRole(me.role);
  const emailValue = emailDraft ?? me.email;

  function onEmailSubmit(event: FormEvent) {
    event.preventDefault();
    if (emailValue !== me.email) saveEmail.mutate(emailValue);
  }

  function onPasswordSubmit(event: FormEvent) {
    event.preventDefault();
    if (newPassword) savePassword.mutate({ currentPassword, newPassword });
  }

  // A stated page (#37): a title over a register of facts and the band of what
  // can be done about them. The facts are the record page's note register; the
  // controls are three small forms, each changing one fact and nothing else.
  return (
    <main className="stated-page">
      <h1>Account</h1>
      <dl className="record-note">
        <div>
          <dt>Email</dt>
          <dd>{me.email}</dd>
        </div>
        <div>
          <dt>Role</dt>
          <dd>{me.role}</dd>
        </div>
        {/* Stated, not offered: the Role Theme is a fact of the role (DESIGN.md
            §3), so it belongs in the register beside the role that decides it
            rather than in the controls below — which are the half that *is* the
            reader's. Named in full because a bare "Theme" is a GDELT subject
            code everywhere else in the product (CONTEXT.md). */}
        <div>
          <dt>Role Theme</dt>
          <dd>{theme} — set by your role</dd>
        </div>
      </dl>

      <form className="account-form" onSubmit={onEmailSubmit} noValidate>
        <Field
          id="account-email"
          label="Email"
          error={saveEmail.isError ? saveEmail.error.message : undefined}
          hint="Signing in uses this address; your session is unaffected by changing it."
        >
          {(props) => (
            <input
              {...props}
              type="email"
              value={emailValue}
              disabled={saveEmail.isPending}
              onChange={(event) => setEmailDraft(event.target.value)}
            />
          )}
        </Field>
        <div className="record-actions">
          <button className="form-submit" type="submit" disabled={saveEmail.isPending || emailValue === me.email}>
            {saveEmail.isPending ? "Saving…" : "Save email"}
          </button>
        </div>
      </form>

      <form className="account-form" onSubmit={onPasswordSubmit} noValidate>
        <Field
          id="account-current-password"
          label="Current password"
          error={savePassword.isError ? savePassword.error.message : undefined}
        >
          {(props) => (
            <input
              {...props}
              type="password"
              value={currentPassword}
              disabled={savePassword.isPending}
              autoComplete="current-password"
              onChange={(event) => setCurrentPassword(event.target.value)}
            />
          )}
        </Field>
        <Field id="account-new-password" label="New password" hint="At least 8 characters.">
          {(props) => (
            <input
              {...props}
              type="password"
              value={newPassword}
              disabled={savePassword.isPending}
              autoComplete="new-password"
              onChange={(event) => setNewPassword(event.target.value)}
            />
          )}
        </Field>
        <div className="record-actions">
          <button className="form-submit" type="submit" disabled={savePassword.isPending || !newPassword || !currentPassword}>
            {savePassword.isPending ? "Changing…" : "Change password"}
          </button>
        </div>
      </form>

      <Field
        id="color-mode"
        label="Appearance"
        error={setMode.isError ? setMode.error.message : undefined}
        hint="Light or dark, within your Role Theme."
      >
        {(props) => (
          <select
            {...props}
            value={me.colorMode}
            disabled={setMode.isPending}
            onChange={(event) => setMode.mutate(event.target.value as ColorMode)}
          >
            {COLOR_MODES.map((mode) => (
              <option key={mode} value={mode}>
                {MODE_LABELS[mode]}
              </option>
            ))}
          </select>
        )}
      </Field>

      <section className="record-section account-danger" aria-label="Delete account">
        <h2>Delete account</h2>
        <p className="record-prose">
          Everything you own goes with the account: your Briefs, Flashcards and their study history,
          and your watchlist. This cannot be undone.
        </p>
        <div className="record-actions">
          <button type="button" className="confirm-destroy" disabled={removeAccount.isPending} onClick={() => setDeleting(true)}>
            {removeAccount.isPending ? "Deleting…" : "Delete account"}
          </button>
        </div>
      </section>

      <div className="record-actions">
        <Link className="record-command" to="/dashboard">
          Go to your dashboard
        </Link>
        <button type="button" onClick={onLogout}>
          Sign out
        </button>
      </div>

      <ConfirmDialog
        open={deleting}
        title="Delete your account"
        confirmLabel="Delete this account"
        pending={removeAccount.isPending}
        error={removeAccount.isError ? removeAccount.error.message : null}
        requireTyping={me.email}
        requirePassword
        onConfirm={({ password }) => removeAccount.mutate(password)}
        onCancel={() => setDeleting(false)}
      >
        Your Briefs, Flashcards, study history and watchlist are deleted with it. There is no way back.
      </ConfirmDialog>
    </main>
  );
}
