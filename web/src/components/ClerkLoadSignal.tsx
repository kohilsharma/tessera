"use client";

import { useEffect } from "react";
import { useAuth } from "@clerk/nextjs";
import { clerkHasLoaded, expectClerkLoad } from "@/lib/session";

// Renders nothing. Tells the fetch layer that Clerk is on this page and when it has loaded, so no
// request goes out before the session token can be read. Rendered before every other sibling in
// Providers: effects run in order, and the first query fires in one of them.
export default function ClerkLoadSignal() {
  const { isLoaded } = useAuth();
  expectClerkLoad();
  useEffect(() => {
    if (isLoaded) clerkHasLoaded();
  }, [isLoaded]);
  return null;
}
