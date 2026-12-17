FROM node:26-trixie-slim AS build
WORKDIR /app/web

COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./

ARG NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY
ARG API_ORIGIN=http://api:8000
# Empty means the web app never initialises Sentry.
ARG NEXT_PUBLIC_SENTRY_DSN=
ENV NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=$NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY \
    NEXT_PUBLIC_SENTRY_DSN=$NEXT_PUBLIC_SENTRY_DSN \
    API_ORIGIN=$API_ORIGIN \
    NEXT_OUTPUT=standalone \
    NEXT_TELEMETRY_DISABLED=1
RUN test -n "$NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY" || \
    (echo "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is required" >&2; exit 1)
RUN CLERK_SECRET_KEY=sk_test_ci_placeholder npm run build

FROM node:26-trixie-slim
WORKDIR /app/web
# The server-side identity read (src/api/serverMe.ts) reads API_ORIGIN at runtime too.
ARG API_ORIGIN=http://api:8000
ENV API_ORIGIN=$API_ORIGIN \
    NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/web/.next/standalone ./
COPY --from=build --chown=node:node /app/web/.next/static ./.next/static
USER node
EXPOSE 3000
CMD ["node", "server.js"]
