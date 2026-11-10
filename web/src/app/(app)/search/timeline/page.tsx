"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

// #96 moved the timeline out from under /search. The old address forwards with its query string exactly as sent
// (repeated keys, encoding), as the reference's `TimelineMoved` does with `location.search`.
export default function TimelineMoved() {
  const router = useRouter();
  useEffect(() => {
    router.replace(`/timeline${window.location.search}`);
  }, [router]);
  return null;
}
