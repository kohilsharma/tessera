import { clerkMiddleware } from "@clerk/nextjs/server";
import { NextResponse } from "next/server";

// Next 16's name for middleware. Every route except these four needs a session (spec 01,
// "Identity"); a signed-out visitor goes to /login, as the reference's RequireAuth sent them.
// /register stays open when signed in: a Clerk user with no local account is sent back there
// to finish. Only a session is checked here. Role and active state are the API's to decide, on
// every request, from the local row.
export function isPublic(pathname: string) {
  // Preserve the old (.*) suffixes: /statusx, /loginx and /registerx are public too.
  return pathname === "/" || pathname.startsWith("/status") || pathname.startsWith("/login") || pathname.startsWith("/register");
}

export default clerkMiddleware(async (auth, req) => {
  const { isAuthenticated } = await auth();
  const { pathname } = req.nextUrl;

  if (isAuthenticated && (pathname === "/" || pathname.startsWith("/login"))) {
    return NextResponse.redirect(new URL("/dashboard", req.url));
  }
  if (!isAuthenticated && !isPublic(pathname)) {
    return NextResponse.redirect(new URL("/login", req.url));
  }
});

export const config = {
  matcher: [
    // Skip Next.js internals, static files and the API (the /api/v1 rewrite goes straight to FastAPI).
    "/((?!_next|api/|[^?]*\\.(?:html?|css|js(?!on)|jpe?g|webp|png|gif|svg|ttf|woff2?|ico|csv|docx?|xlsx?|zip|webmanifest)).*)",
  ],
};
