// Every route except these five needs a session (spec 01, "Identity"; /terms since PV-26).
export function isPublic(pathname: string) {
  // Preserve the old (.*) suffixes: /statusx, /loginx and /registerx are public too.
  return pathname === "/" || pathname === "/terms" || pathname.startsWith("/status") || pathname.startsWith("/login") || pathname.startsWith("/register");
}
