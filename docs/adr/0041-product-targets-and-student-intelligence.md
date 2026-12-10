# 41. Product migration targets and student intelligence scope

Date: 2026-10-24
Status: Accepted planning direction. Stage 01 implemented the application stack targets (Next.js,
  FastAPI, SQLAlchemy, Alembic, Celery, Clerk); hosting and providers are amended below; the student
  intelligence scope is not implemented.
Extends: ADR-0038 and ADR-0039. Supersedes ADR-0040's minor-facing target for the
initial alpha. Course architecture ADRs describe the existing implementation until an
authorized migration replaces it; their historical requirements do not constrain these targets.

The invited alpha is India-only and adult-only (18+). General student current-affairs
understanding remains the audience, with useful anonymous news and fuller private research,
saved understanding and optional study/tutoring. Future minor support and further Investor
development are deferred; existing Investor behavior and data must survive migration.
The cost-first provider preference in ADR-0040 remains, without establishing source rights,
end-user consent or any particular provider's processing policy.

The selected planning targets are Next.js/React/TypeScript with Tailwind/shadcn reuse;
FastAPI/Uvicorn/Pydantic with SQLAlchemy/Psycopg/Alembic; PostgreSQL/pgvector;
Celery/Redis with one Beat scheduler; Clerk authentication without an MFA requirement;
OVH Singapore hosting and OVH Object Storage backups; and OpenRouter for consolidated
application AI billing where suitable. Preserve Tessera UUID ownership and application roles
independently of identity-provider IDs. Exact models, sizes, quotas, account transitions and
complete cost/capacity remain engineering and evaluation work. An embedding-model change
needs a versioned vector-space transition, not merely a compatible endpoint.

The product timeline target includes evidence-backed event milestones found through search,
distinct from Article publication/observation chronology. Entity exploration must connect
relevant Stories and meaningful dated relationships without a cluttered global-first graph.
Typed relationships are a product extension: EntityEdge remains co-occurrence in the current
system. A shared Entity, co-mention or repeated wire report is not proof of causation,
ownership or independently corroborated support. Retained evidence bounds historical answers;
the exact observed-state reconstruction deferral in ADR-0039 remains.

Treat readers as capable people who choose depth and form conclusions. Concise intelligence,
citations and useful uncertainty precede optional explanation or learning. The current visual
identity may be replaced in the later redesign; suitable reusable components are encouraged.
The founder selected the Expressive editorial concept on October 23: spacious reading,
recognizable typography, asymmetric composition, pale backgrounds/dark type, a deliberate
accent and adjacent expandable evidence. Exact visual tokens remain design work. The compact
Research workspace alternative was not selected as the overall identity.
Every displayed factual claim still needs valid frozen-evidence citations and evaluated support.

Migrate existing behavior, data and current visuals first. Then improve intelligence, storage
and the experience and complete the agreed release journeys before invitations. Protect frozen
evidence, saved work, roles and provenance. The selected services are destinations, not proof of
production eligibility, affordable coverage, performance, recoverability or startup demand.
Source/evidence, quality/operating and complete engineering contracts remain open. No application
change, provider setup, purchase, deployment or migration is authorized by this record.

## Amendment: stage 01 recovery destination (2026-11-14, #144)

The founder's 2026-11-05 decision defers OVH hosting and OVH Object Storage until the
product is finished. Stage 01 uses restic encrypted backups to a local repository and a
free rclone remote, with database, uploads, usable keys and local working records covered.
The later OVH S3-compatible destination is selected by repository URL and credentials;
existing snapshots must be copied and recovery verified before retiring the old repository.
This amendment authorizes no purchase or deployment.

## Amendment: Preview hosting and model selection (2026-12-10)

[ADR-0044](0044-preview-hosting-one-instance-pull-releases.md) hosts an invite-only Preview on one
AWS instance with containers, pulled releases and restic backups to S3 plus a store outside AWS.
That replaces, for now, the OVH hosting target and the OVH backup destination above.
[ADR-0045](0045-open-weight-models-chosen-by-measurement.md) chooses open-weight models by
measurement, free hosts first, in place of OpenRouter consolidated billing for now. Preview
invitations are not alpha invitations; the release-journey condition above still governs the alpha.
