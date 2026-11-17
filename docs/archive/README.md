# Documentation archive

These records explain earlier work. Current product development follows the
[seven ordered specifications](../specs/startup-rework/README.md), the domain glossary and
accepted ADRs. Historical plans do not override those decisions or authorize new work.

## Course plans

The September 2026 course overhaul is retained as a complete set under
[course/plans](course/plans/00-index.md). Its original authority and workflow statements are
historical. Read a chapter only when tracing implemented behavior or a decision's provenance.

| Chapter | Record |
|---|---|
| Index | [Original work-plan index](course/plans/00-index.md) |
| 01 | [Shell](course/plans/01-shell.md) |
| 02 | [Design](course/plans/02-design.md) |
| 03 | [Corpus](course/plans/03-corpus.md) |
| 04 | [Reading](course/plans/04-reading.md) |
| 05 | [Picture](course/plans/05-picture.md) |
| 06 | [Investor](course/plans/06-investor.md) |
| 07 | [Admin](course/plans/07-admin.md) |
| 08 | [Architecture](course/plans/08-architecture.md) |

## TypeORM migrations

[typeorm-migrations](typeorm-migrations/) holds the 39 migrations of the retired Node build, in order, ending at
`1755779000000-LinkIngestionRunsToArticles.ts`. Nothing runs them. Alembic `0001` is their end state
(`server/src/tessera/db/baseline.schema.txt`), and `tessera-db adopt` checks a database's TypeORM ledger ends there.
The rest of that build (`backend/`, `frontend/`) is at commit `43ce581`.

## Research snapshot: 2026-10-19

The original research branches were integrated with their full commit history. These reports
are now available on the default branch; deleting a merged branch name does not delete its
ancestor commits or invalidate links pinned to those commits.

| Subject | Archived report |
|---|---|
| Student value and business hypotheses | [Student news business](research/2026-10-19/2026-10-19-student-news-business.md) |
| Ingestion and usable evidence | [Student news ingestion](research/2026-10-19/2026-10-19-student-news-ingestion.md) |
| Content and bias-rating use | [Content rights](research/2026-10-19/2026-10-19-student-news-content-rights.md) |
| Acquisition routes | [Story evidence access](research/2026-10-19/2026-10-19-story-evidence-access.md) |
| Original analysis and its basis | [Story analysis basis](research/2026-10-19/2026-10-19-story-analysis-basis.md) |

Read their dates, corrections and limits. They are not current pricing, source permission,
complete coverage, measured model quality or a deployment decision. Later research and explicit
user decisions may supersede their recommendations; the stage's supporting context identifies
the relevant continuation.
