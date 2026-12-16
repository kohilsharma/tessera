// Every route except these four needs a session (spec 01, "Identity").
export function isPublic(pathname: string) {
  // Preserve the old (.*) suffixes: /statusx, /loginx and /registerx are public too.
  return pathname === "/" || pathname.startsWith("/status") || pathname.startsWith("/login") || pathname.startsWith("/register");
}
