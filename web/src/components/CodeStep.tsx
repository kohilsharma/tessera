"use client";

import { useState, type FormEvent } from "react";
import { Field, FormPage, FormSubmit } from "@/components/formArchetype";
import { ErrorState } from "@/components/uiStates";

// The email-code step Clerk needs at sign-up (and at sign-in on a new device): the same sheet,
// field and command band as the forms around it, with one field. The only step the reference's
// flow did not have, so it is the one recorded as an intended change in the visual parity check.
export default function CodeStep({
  email,
  onVerify,
  onResend,
  onBack,
  error,
  pending,
  resent,
}: {
  email?: string;
  onVerify: (code: string) => void;
  onResend: () => void;
  onBack?: () => void;
  error?: string;
  pending: boolean;
  resent?: boolean;
}) {
  const [code, setCode] = useState("");
  const [blank, setBlank] = useState(false);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!code.trim()) {
      setBlank(true);
      return;
    }
    setBlank(false);
    onVerify(code.trim());
  }

  return (
    <FormPage
      folio="Verify your email"
      title="Check your email"
      onSubmit={onSubmit}
      aside={
        <>
          {resent ? "A new code is on its way. " : ""}
          <button type="button" className="record-command" onClick={onResend} disabled={pending}>
            Send a new code
          </button>
          {onBack && (
            <>
              {" "}
              <button type="button" className="record-command" onClick={onBack} disabled={pending}>
                Start over
              </button>
            </>
          )}
        </>
      }
    >
      <Field
        id="code"
        label="Verification code"
        error={blank ? "Enter the code from your email" : undefined}
        hint={email ? `We sent a code to ${email}.` : "We sent a code to your email address."}
      >
        {(props) => (
          <input
            {...props}
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            value={code}
            onChange={(event) => {
              setCode(event.target.value);
              setBlank(false);
            }}
            required
          />
        )}
      </Field>
      {error && <ErrorState>{error}</ErrorState>}
      <FormSubmit pending={pending} pendingLabel="Verifying…">
        Verify
      </FormSubmit>
    </FormPage>
  );
}
