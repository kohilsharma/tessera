import type { NextConfig } from "next";

// Same-origin /api/v1 through Next, so the browser never needs CORS and the fetch
// layer keeps the relative URLs the reference uses (ADR-0041, ticket S01-04).
const API_ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";

const config: NextConfig = {
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${API_ORIGIN}/api/v1/:path*` }];
  },
};

export default config;
