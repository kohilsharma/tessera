"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useSignIn } from "@clerk/nextjs";
import CodeStep from "@/components/CodeStep";
import { Field, FormPage, FormSubmit } from "@/components/formArchetype";
import { ErrorState } from "@/components/uiStates";
import { codeMessage, signInMessage } from "@/lib/clerkErrors";
import { startSession } from "@/lib/startSession";
import { themeTransitionSettled } from "@/lib/theme";

type FieldErrors = { email?: string; password?: string; form?: string };

export default function Login() {
  const router = useRouter();
  const { signIn, fetchStatus } = useSignIn();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<FieldErrors>({});
  const [submitting, setSubmitting] = useState(false);
  // The request is done and the sweep is running: still not interactive, but no
  // longer working. #78 rules out a spinner, and a button narrating "Logging in…"
  // across the whole 700ms is the same thing wearing a label.
  const [sweeping, setSweeping] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [resent, setResent] = useState(false);
  const [codeError, setCodeError] = useState<string>();

  // Presence only. Login must not tell a visitor which half of a wrong pair was
  // wrong, so anything beyond "you left this blank" is Clerk's refusal to give, mapped to one
  // sentence in the shared error treatment below the fields.
  function validate(): FieldErrors {
    const found: FieldErrors = {};
    if (!email) found.email = "Enter your email address";
    if (!password) found.password = "Enter your password";
    return found;
  }

  // The session exists once Clerk finalizes it; what remains is the reference's own sequence:
  // seed the identity, sweep the theme, then leave for the dashboard.
  async function arrive() {
    const { error } = await signIn.finalize({ navigate: async () => {} });
    if (error) throw error;
    await startSession(true);
    setSweeping(true);
    // The sweep retints *this* page (#78, DESIGN.md §7), so the navigation waits for it.
    await themeTransitionSettled();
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
      const { error } = await signIn.password({ emailAddress: email, password });
      if (error) throw error;
      if (signIn.status === "complete") {
        await arrive();
      } else if (signIn.status === "needs_client_trust") {
        // A device Clerk has not seen: it asks for a code mailed to the account's address.
        const { error } = await signIn.mfa.sendEmailCode();
        if (error) throw error;
        setVerifying(true);
      } else {
        throw new Error("This sign-in needs a step Tessera does not support yet");
      }
    } catch (err) {
      setErrors({ form: signInMessage(err) });
    } finally {
      setSubmitting(false);
      setSweeping(false);
    }
  }

  async function onVerify(code: string) {
    setCodeError(undefined);
    setSubmitting(true);
    try {
      const { error } = await signIn.mfa.verifyEmailCode({ code });
      if (error) throw error;
      if (signIn.status !== "complete") throw new Error("This sign-in needs a step Tessera does not support yet");
      await arrive();
    } catch (err) {
      setCodeError(codeMessage(err));
    } finally {
      setSubmitting(false);
      setSweeping(false);
    }
  }

  async function onResend() {
    setCodeError(undefined);
    setResent(false);
    setSubmitting(true);
    try {
      const { error } = await signIn.mfa.sendEmailCode();
      if (error) throw error;
      setResent(true);
    } catch (err) {
      setCodeError(codeMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  if (verifying) {
    return (
      <CodeStep
        email={email}
        error={codeError}
        pending={submitting || fetchStatus === "fetching"}
        resent={resent}
        onVerify={(code) => void onVerify(code)}
        onResend={() => void onResend()}
        onBack={() => {
          void signIn.reset();
          setVerifying(false);
          setCodeError(undefined);
        }}
      />
    );
  }

  return (
    <FormPage
      folio="Account access"
      title="Log in"
      onSubmit={onSubmit}
      aside={
        <>
          Need an account? <Link href="/register">Register</Link>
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
      <Field id="password" label="Password" error={errors.password}>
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
          />
        )}
      </Field>
      {errors.form && <ErrorState>{errors.form}</ErrorState>}
      <FormSubmit pending={submitting} pendingLabel={sweeping ? "Log in" : "Logging in…"}>
        Log in
      </FormSubmit>
    </FormPage>
  );
}
