FROM node:26-trixie-slim AS extract
WORKDIR /app/server/extract
COPY server/extract/package.json server/extract/package-lock.json ./
RUN npm ci --omit=dev
COPY server/extract/readability.mjs ./

FROM python:3.13-slim-trixie
COPY --from=ghcr.io/astral-sh/uv:0.11.2 /uv /usr/local/bin/uv
COPY --from=extract /usr/local/bin/node /usr/local/bin/node
RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 libgcc-s1 libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 tessera \
    && useradd --uid 10001 --gid 10001 --create-home tessera \
    && mkdir -p /data/uploads \
    && chown 10001:10001 /data/uploads

WORKDIR /app/server
COPY server/pyproject.toml server/uv.lock server/alembic.ini ./
COPY server/src ./src
COPY scripts/schema-fingerprint.sql /app/scripts/schema-fingerprint.sql
COPY --from=extract /app/server/extract ./extract
# Readability resolves extract/ relative to its source file, so keep the editable install.
RUN uv sync --locked --no-dev
COPY infra/preview/ /opt/tessera/ops/
COPY scripts/restore-verify.sh scripts/schema-fingerprint.sql /opt/tessera/ops/scripts/

ENV PATH="/app/server/.venv/bin:$PATH" \
    UPLOADS_DIR=/data/uploads \
    PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "tessera.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
