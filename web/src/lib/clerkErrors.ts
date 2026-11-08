// What the page says about a Clerk failure. The reference's login refused with one message for
// both halves of a wrong pair (so it never reveals whether an email exists); Clerk's codes for
// "no such account" and "wrong password" map to that same sentence.
type ClerkFailure = {
  code?: string;
  message?: string;
  longMessage?: string;
  errors?: { code?: string; message?: string; longMessage?: string }[];
};

const WRONG_PAIR = new Set(["form_password_incorrect", "form_identifier_not_found", "strategy_for_user_invalid"]);

export function signInMessage(error: unknown): string {
  const failure = error as ClerkFailure;
  const codes = [failure.code, ...(failure.errors ?? []).map((e) => e.code)];
  if (codes.some((code) => code && WRONG_PAIR.has(code))) return "Invalid email or password";
  return detail(failure, "Login failed");
}

export function signUpMessage(error: unknown): string {
  const failure = error as ClerkFailure;
  const codes = [failure.code, ...(failure.errors ?? []).map((e) => e.code)];
  if (codes.includes("form_identifier_exists")) return "Email is already registered";
  return detail(failure, "Registration failed");
}

export function codeMessage(error: unknown): string {
  const failure = error as ClerkFailure;
  const codes = [failure.code, ...(failure.errors ?? []).map((e) => e.code)];
  if (codes.includes("form_code_incorrect")) return "That code is not right. Check it and try again";
  return detail(failure, "Could not verify that code");
}

function detail(failure: ClerkFailure, fallback: string): string {
  return failure.errors?.[0]?.longMessage ?? failure.longMessage ?? failure.errors?.[0]?.message ?? failure.message ?? fallback;
}
