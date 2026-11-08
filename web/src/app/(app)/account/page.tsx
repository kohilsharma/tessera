"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useReverification, useSession, useUser } from "@clerk/nextjs";
import type { EmailAddressResource, SessionVerificationLevel } from "@clerk/shared/types";
import { ApiError, deleteAccount, getMe, updateColorMode, updateEmail, updatePassword, type User } from "@/api/client";
import { Field } from "@/components/formArchetype";
import { ConfirmDialog } from "@/components/confirmDialog";
import { PendingState, RetryableError } from "@/components/uiStates";
import { codeMessage } from "@/lib/clerkErrors";
import { COLOR_MODES, themeForRole, type ColorMode } from "@/lib/theme";
import { useSignOut } from "@/lib/useSignOut";

// The reader's own words for the three stored values. 'system' is named for what
// it defers to, because that is the whole difference between it and the other two.
const MODE_LABELS: Record<ColorMode, string> = {
  system: "Match my device",
  light: "Always light",
  dark: "Always dark",
};

export default function Account() {
  const signOut = useSignOut();
  const queryClient = useQueryClient();
  const { user: clerkUser } = useUser();
  const { session } = useSession();
  const query = useQuery({ queryKey: ["me"], queryFn: getMe });

  // Three separate forms, not one: a refused password change must not
  // also lose a typed email. Each owns its own state and its own error.
  const [emailDraft, setEmailDraft] = useState<string | null>(null);
  // The new address Clerk has mailed a code to, until the reader enters it.
  const [unverified, setUnverified] = useState<EmailAddressResource | null>(null);
  const [emailCode, setEmailCode] = useState("");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [reverification, setReverification] = useState<{
    complete: () => void;
    cancel: () => void;
    level: SessionVerificationLevel | undefined;
  } | null>(null);
  const verificationOptions = { onNeedsReverification: setReverification };
  const createAddress = useReverification(async (email: string) => {
    if (!clerkUser) throw new Error("Your sign-in is still loading. Try again");
    return clerkUser.createEmailAddress({ email });
  }, verificationOptions);
  const makePrimary = useReverification(async (id: string) => {
    if (!clerkUser) throw new Error("Your sign-in is still loading. Try again");
    return clerkUser.update({ primaryEmailAddressId: id });
  }, verificationOptions);
  const verifySession = useMutation({
    mutationFn: async (password: string) => {
      if (!session || !reverification) throw new Error("Your sign-in is still loading. Try again");
      await session.startVerification({ level: reverification.level ?? "first_factor" });
      const result = await session.attemptFirstFactorVerification({ strategy: "password", password });
      if (result.status !== "complete") throw new Error("This verification needs a step Tessera does not support yet");
    },
    onSuccess: () => {
      reverification?.complete();
      setReverification(null);
    },
  });

  // Written straight into ["me"] rather than invalidated: ThemeSync reads that
  // cache entry, so the answer *is* the repaint.
  const saveCache = (user: User) => queryClient.setQueryData(["me"], user);
  const setMode = useMutation({
    mutationFn: updateColorMode,
    onSuccess: saveCache,
  });

  // Clerk owns the address and its verification: add it, mail a code, check the code, make it
  // primary, then let the local row follow (PATCH /auth/me checks Clerk agrees).
  const saveEmail = useMutation({
    mutationFn: async (address: string): Promise<User | null> => {
      if (!clerkUser) throw new Error("Your sign-in is still loading. Try again");
      let target = unverified;
      if (!target) {
        target = await createAddress(address);
        await target.prepareVerification({ strategy: "email_code" });
        setUnverified(target);
        return null; // the code is on its way; the form now asks for it
      }
      try {
        if (target.verification.status !== "verified") await target.attemptVerification({ code: emailCode.trim() });
      } catch (err) {
        throw new Error(codeMessage(err));
      }
      const previous = clerkUser.primaryEmailAddress;
      await makePrimary(target.id);
      let saved: User;
      try {
        saved = await updateEmail(address);
      } catch (err) {
        if (err instanceof ApiError && err.status === 409 && previous) await makePrimary(previous.id);
        throw err;
      }
      try {
        await previous?.destroy();
      } catch {
        // the old address lingering unused is harmless; the sign-in address is the new one
      }
      return saved;
    },
    onSuccess: (user: User | null) => {
      if (!user) return;
      saveCache(user);
      setEmailDraft(null);
      setUnverified(null);
      setEmailCode("");
    },
  });
  const emailError = saveEmail.isError ? saveEmail.error.message : undefined;

  const savePassword = useMutation({
    mutationFn: async (input: { currentPassword: string; newPassword: string }) => {
      return updatePassword(input.currentPassword, input.newPassword);
    },
    onSuccess: () => {
      setCurrentPassword("");
      setNewPassword("");
    },
  });
  const removeAccount = useMutation({
    mutationFn: deleteAccount,
    onSuccess: () => signOut(),
  });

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
            rather than in the controls below. Named in full because a bare "Theme" is a GDELT
            subject code everywhere else in the product (CONTEXT.md). */}
        <div>
          <dt>Role Theme</dt>
          <dd>{theme} — set by your role</dd>
        </div>
      </dl>

      <form className="account-form" onSubmit={onEmailSubmit} noValidate>
        <Field
          id="account-email"
          label="Email"
          error={emailError}
          hint="Signing in uses this address; your session is unaffected by changing it."
        >
          {(props) => (
            <input
              {...props}
              type="email"
              value={emailValue}
              disabled={saveEmail.isPending || unverified !== null}
              onChange={(event) => setEmailDraft(event.target.value)}
            />
          )}
        </Field>
        {unverified && (
          <Field
            id="account-email-code"
            label="Verification code"
            hint={`We sent a code to ${emailValue}. Enter it to confirm the change.`}
          >
            {(props) => (
              <input
                {...props}
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                value={emailCode}
                disabled={saveEmail.isPending}
                onChange={(event) => setEmailCode(event.target.value)}
              />
            )}
          </Field>
        )}
        <div className="record-actions">
          <button
            className="form-submit"
            type="submit"
            disabled={saveEmail.isPending || emailValue === me.email || (unverified !== null && !emailCode.trim())}
          >
            {saveEmail.isPending ? "Saving…" : unverified ? "Verify and save email" : "Save email"}
          </button>
          {unverified && (
            <button
              type="button"
              disabled={saveEmail.isPending}
              onClick={() => {
                setUnverified(null);
                setEmailDraft(null);
                setEmailCode("");
                saveEmail.reset();
              }}
            >
              Cancel
            </button>
          )}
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
        <Link className="record-command" href="/dashboard">
          Go to your dashboard
        </Link>
        <button type="button" onClick={() => void signOut()}>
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
      <ConfirmDialog
        open={reverification !== null}
        title="Confirm your identity"
        confirmLabel="Verify session"
        requirePassword
        pending={verifySession.isPending}
        error={verifySession.isError ? passwordMessage(verifySession.error) : null}
        onConfirm={({ password }) => verifySession.mutate(password)}
        onCancel={() => {
          reverification?.cancel();
          setReverification(null);
          verifySession.reset();
        }}
      >
        Enter your current password to continue changing your account.
      </ConfirmDialog>
    </main>
  );
}

function passwordMessage(err: unknown): string {
  const failure = err as { errors?: { code?: string; longMessage?: string; message?: string }[]; message?: string };
  const first = failure.errors?.[0];
  if (first?.code === "form_password_incorrect") return "Current password is incorrect";
  return first?.longMessage ?? first?.message ?? failure.message ?? "Could not change your password";
}
