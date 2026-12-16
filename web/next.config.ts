import type { NextConfig } from "next";
import { API_ORIGIN } from "./src/api/origin";

// Same-origin /api/v1 through Next, so the browser never needs CORS and the fetch
// layer keeps the relative URLs the reference uses (ADR-0041, ticket S01-04).

const config: NextConfig = {
  // Standalone only for the container image; the live stack keeps `next start` output.
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${API_ORIGIN}/api/v1/:path*` }];
  },
};

export default config;
