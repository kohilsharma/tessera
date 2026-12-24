"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth, useSignUp } from "@clerk/nextjs";
import CodeStep from "@/components/CodeStep";
import { Field, FormPage, FormSubmit } from "@/components/formArchetype";
import { ErrorState, PendingState } from "@/components/uiStates";
import {
  ACCOUNT_EXISTS,
  ApiError,
  authFetch,
  completeRegistration,
  type RegistrableRole,
} from "@/api/client";
import { codeMessage, signUpMessage } from "@/lib/clerkErrors";
import { startSession } from "@/lib/startSession";

// Kept in step with the same rules in server/src/tessera/routes/auth.py. The API is
// authoritative; these exist only to fail a field before a round-trip.
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const MIN_PASSWORD_LENGTH = 8;

type FieldErrors = { email?: string; password?: string; form?: string };
// form: Clerk account details. verify: the emailed code. finish: signed in with Clerk but no local
// account yet, which only needs the role.
type Phase = "form" | "verify" | "finish";

export default function Register() {
  const router = useRouter();
  const { isLoaded, isSignedIn } = useAuth();
  const { signUp, fetchStatus } = useSignUp();
  const [phase, setPhase] = useState<Phase>("form");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<RegistrableRole>("student");
  const [errors, setErrors] = useState<FieldErrors>({});
  const [submitting, setSubmitting] = useState(false);
  const [codeError, setCodeError] = useState<string>();
  const [resent, setResent] = useState(false);
  const [checking, setChecking] = useState(false);

  // Arriving already signed in: with a local account there is nothing to register, without one the
  // visitor was sent back here to finish. /auth/me tells which; authFetch leaves 401 "no local
  // account" alone on this page, so this is the one place that answer is read.
  useEffect(() => {
    if (!isLoaded || !isSignedIn || phase !== "form") return;
    let cancelled = false;
    setChecking(true);
    authFetch("/api/v1/auth/me")
      .then((res) => {
        if (cancelled) return;
        if (res.ok) router.replace("/dashboard");
        else if (res.status === 401) setPhase("finish");
        else setErrors({ form: "Could not check your account. Try again" });
      })
      .catch(() => !cancelled && setErrors({ form: "Could not check your account. Try again" }))
      .finally(() => !cancelled && setChecking(false));
    return () => {
      cancelled = true;
    };
  }, [isLoaded, isSignedIn, phase, router]);

  function validate(): FieldErrors {
    const found: FieldErrors = {};
    if (!EMAIL_RE.test(email)) found.email = "Enter a valid email address";
    if (password.length < MIN_PASSWORD_LENGTH) {
      found.password = `Password must be at least ${MIN_PASSWORD_LENGTH} characters`;
    }
    return found;
  }

  // The local half of registration: with a Clerk session, create the users row. Already having one
  // (a retry after a partial failure) is success, not an error.
  async function completeLocal() {
    try {
      await completeRegistration(role);
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 409 && err.message === ACCOUNT_EXISTS)) throw err;
    }
    await startSession(false);
    router.push("/dashboard");
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const found = validate();
    if (found.email || found.password) {
      setErrors(found);
      return;
    }
    setErrors({});
    setSubmitting(true);
    try {
      const created = await signUp.password({ emailAddress: email, password });
      if (created.error) throw created.error;
      const sent = await signUp.verifications.sendEmailCode();
      if (sent.error) throw sent.error;
      setPhase("verify");
    } catch (err) {
      setErrors({ form: signUpMessage(err) });
    } finally {
      setSubmitting(false);
    }
  }

  async function onVerify(code: string) {
    setCodeError(undefined);
    setSubmitting(true);
    try {
      const verified = await signUp.verifications.verifyEmailCode({ code });
      if (verified.error) throw verified.error;
      if (signUp.status !== "complete") throw new Error("Registration needs a step Tessera does not support yet");
    } catch (err) {
      setCodeError(codeMessage(err));
      setSubmitting(false);
      return;
    }
    try {
      const finalized = await signUp.finalize({ navigate: async () => {} });
      if (finalized.error) throw finalized.error;
      await completeLocal();
    } catch (err) {
      // Signed in with Clerk but the local account is not made: the finish step retries just that.
      setErrors({ form: (err as Error).message });
      setPhase("finish");
    } finally {
      setSubmitting(false);
    }
  }

  async function onFinish(e: FormEvent) {
    e.preventDefault();
    setErrors({});
    setSubmitting(true);
    try {
      await completeLocal();
    } catch (err) {
      setErrors({ form: (err as Error).message });
    } finally {
      setSubmitting(false);
    }
  }

  async function onResend() {
    setCodeError(undefined);
    setResent(false);
    setSubmitting(true);
    try {
      const { error } = await signUp.verifications.sendEmailCode();
      if (error) throw error;
      setResent(true);
    } catch (err) {
      setCodeError(codeMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  if (checking) {
    return (
      <main className="form-page">
        <PendingState>Checking your account…</PendingState>
      </main>
    );
  }

  if (phase === "verify") {
    return (
      <CodeStep
        email={email}
        error={codeError}
        pending={submitting || fetchStatus === "fetching"}
        resent={resent}
        onVerify={(code) => void onVerify(code)}
        onResend={() => void onResend()}
        onBack={() => {
          void signUp.reset();
          setPhase("form");
          setCodeError(undefined);
        }}
      />
    );
  }

  const roleField = (
    <Field id="role" label="Role">
      {(props) => (
        <select {...props} value={role} onChange={(e) => setRole(e.target.value as RegistrableRole)}>
          <option value="student">Student</option>
          <option value="investor">Investor</option>
        </select>
      )}
    </Field>
  );

  // On both forms: an invited reader signs up on Clerk's own page and first meets Tessera at the finish step.
  const terms = (
    <>
      By registering you agree to the <Link href="/terms">terms of use</Link>.
    </>
  );

  if (phase === "finish") {
    return (
      <FormPage folio="New account" title="Finish registration" onSubmit={onFinish} aside={terms}>
        {roleField}
        {errors.form && <ErrorState>{errors.form}</ErrorState>}
        <FormSubmit pending={submitting} pendingLabel="Registering…">
          Finish registration
        </FormSubmit>
      </FormPage>
    );
  }

  return (
    <FormPage
      folio="New account"
      title="Register"
      onSubmit={onSubmit}
      aside={
        <>
          {terms} Already have an account? <Link href="/login">Log in</Link>
        </>
      }
    >
      <Field id="email" label="Email" error={errors.email}>
        {(props) => (
          <input
            {...props}
            type="email"
            value={email}
            onChange={(e) => {
              setEmail(e.target.value);
              setErrors((prev) => ({ ...prev, email: undefined }));
            }}
            required
          />
        )}
      </Field>
      <Field
        id="password"
        label="Password"
        error={errors.password}
        hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}
      >
        {(props) => (
          <input
            {...props}
            type="password"
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
              setErrors((prev) => ({ ...prev, password: undefined }));
            }}
            required
            minLength={MIN_PASSWORD_LENGTH}
          />
        )}
      </Field>
      {roleField}
      {errors.form && <ErrorState>{errors.form}</ErrorState>}
      {/* Clerk draws its bot-protection challenge here when the instance asks for one. display:contents
          keeps the empty mount point out of the form's layout, so the page matches the reference. */}
      <div id="clerk-captcha" style={{ display: "contents" }} />
      <FormSubmit pending={submitting} pendingLabel="Registering…">
        Register
      </FormSubmit>
    </FormPage>
  );
}
