import * as Sentry from "@sentry/nextjs";

// PV-14: unhandled errors only, no personal data, no tracing or replay. The DSN is public and baked at build;
// empty means Sentry.init is never called and nothing is sent.
export function initErrorTracking(): void {
  const dsn = process.env.NEXT_PUBLIC_SENTRY_DSN;
  if (!dsn) return;
  // This SDK replaced sendDefaultPii with dataCollection. No tracesSampleRate: no tracing.
  Sentry.init({
    dsn,
    maxBreadcrumbs: 0, // breadcrumbs carry console output, clicked elements and fetched URLs
    dataCollection: {
      userInfo: false,
      cookies: false,
      httpHeaders: false,
      httpBodies: [],
      urlQueryParams: false,
      databaseQueryData: false,
      stackFrameVariables: false,
    },
  });
}
