import * as Sentry from "@sentry/nextjs";
import { initErrorTracking } from "./lib/sentry";

export function register(): void {
  initErrorTracking();
}

export const onRequestError = Sentry.captureRequestError;
