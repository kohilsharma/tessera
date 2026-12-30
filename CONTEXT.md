# Tessera domain glossary

The canonical words for code, docs and conversation. Definitions describe the current build;
*(product target)* marks a planned term (ADR-0041). Decisions live in `docs/adr/`.

## Core artifacts

- **Story**: a persistent, unowned cluster of Articles about one evolving event. Formed only from
  Articles carrying text (`feed_excerpt` or above), and only when two distinct Publishers agree; no
  Story of one. Named once at creation by one model call over member headlines (the one
  non-deterministic step in clustering); never renamed; an unusable answer leaves the medoid
  Article's title. (ADR-0026)
- **Article**: one piece of reporting a connector discovered, carrying the text actually available
  (see *Analysis Text Mode*). An **Unclustered Article** has no accepted Story: a state, not an
  entity. Every public read path joins through accepted Story membership, so unclustered Articles
  never reach readers. (ADR-0022, ADR-0026)
- **IntelligenceBrief**: a user-*owned* artifact (title, note, category, capacity, cover image)
  that freezes one generation of a Story. A Story is global; a Brief is personal. The product
  target extends it to a saved cross-Story answer with frozen cited evidence. (ADR-0039)
- **EvidenceSet**: the frozen, immutable list of exact Article snapshots, with stable evidence ids
  (`A1`, `A2`...), behind one generation. Later Article edits never change it. It records its
  weakest Analysis Text Mode, which decides whether an omission may be claimed. (ADR-0027)
- **AnalysisClaim**: one evidence-bearing statement (consensus, source-specific, contradiction,
  caveat, lens-specific). A claim without a valid evidence id is rejected; the run survives unless
  fewer than two claims, or no consensus claim, remain, and then the reader sees a stated
  unavailable state. (ADR-0027)
- **Citation / ClaimEvidence**: the link from a claim to the Article(s) supporting or
  contradicting it. No displayed claim without a valid citation into its EvidenceSet.
- **GenerationRun**: one attempt to produce analysis from an EvidenceSet with one PromptTemplate
  version and model; records status, raw output, validation, cost. Belongs to the Story, one current
  run per Lens, so synthesis is shared; a Brief references the run it froze. (ADR-0027)
- **Lens**: the single role-specific claim type of a generation, `student_context` or
  `investor_implication`, chosen by the requester's role. _Avoid_: "mode", "view". (ADR-0021)
- **PromptTemplate**: an immutable, versioned prompt plus params an Admin tunes for everyone.
  Tuning creates a version; activating one is the only change. Never touches citation validation.
  Params that cannot yield a publishable answer are refused at the boundary. (ADR-0021)
- **Flashcard**: a Student-owned card with its own question, answer and citations into a frozen
  EvidenceSet, born from a search or a completed analysis, scheduled by SM-2.

## Clustering

- **Story Assignment**: an Article's membership in a Story, *auto-accepted* (above the threshold)
  or *pending review* (in the band beneath). Pending is invisible to browse, search and evidence
  selection. "In a Story" asks about the state, never the presence of a `storyId`. (ADR-0026)
- **Rejected pairing**: an (Article, Story) pair an Admin refused. The Article returns to
  unclustered and the pair is never proposed again; other Stories still are. _Avoid_:
  "blacklist". (ADR-0026)
- **Story merge**: an Admin folding one Story into another. Articles move with their decision
  intact (pending stays pending, rescored against the survivor's recomputed centroid, or left
  unscored); the survivor's centroid and seen-span are recomputed; the emptied Story is deleted.
  Refused for the Curated Corpus and for self-merge. _Avoid_: "deduplicate". (ADR-0026)
- **Clustering Run**: one clustering invocation and its counts (embedded, assigned, held for
  review, left unclustered, Stories created). Read from Postgres so the Admin view works with the
  worker down. A Story merge is a command, not part of a run.
- **Curated Corpus**: the hand-authored fixture Stories and Articles from invented Publishers
  (ADR-0007). Closed to clustering both ways; open to entity resolution (ADR-0029). _Avoid_: "seed
  data", which also means demo users and connectors.

## Graph and timeline

- **Entity**: a canonical person, organization or location resolved from GKG surface names. A
  name is *promoted* only above the **Entity Promotion Floor** (distinct Articles naming it);
  below it stays a GKG Annotation. Resolution is normalization plus trigram similarity against a
  confidence threshold, with the band beneath queued as Merge proposals. Locations reuse GKG
  FeatureIDs. Tessera keeps a bounded working set: a name falling below the floor is demoted.
  (ADR-0019, ADR-0028)
- **Entity alias**: a normalized name that resolves to another, written by an automatic merge or
  an accepted Merge proposal, always terminal (no chains). It is what keeps a merge alive across
  the hourly re-promotion. (ADR-0028)
- **EntityEdge**: a **co-occurrence** link between two Entities, one row per pair per source
  Article, never a typed relation. It lives as long as its Article, bounded per Entity, strongest
  first. (ADR-0019, ADR-0028)
- **Entity Resolution Run**: one pass and its counts. Ledger: `promoted + belowFloor =
  considered`; merge counters count pairs, outside that sum. A pass rebuilds the graph in one
  transaction, so a failed run changed nothing.
- **Merge proposal**: two same-kind names close enough to be one Entity but below the automatic
  bar (both thresholds from env), held for an Admin. Accepting writes an Entity alias; refusing
  writes a Refused merge.
- **Refused merge**: a declined pair, keyed on *normalized names*, never Entity ids, so it
  survives Entities leaving and re-entering the working set.
- **Theme**: a GDELT subject code on an Article. Never a graph node; a facet that filters the
  graph and the timeline. (ADR-0028)
- **Timeline**: a computed read view of Articles over time, with EvidenceSet freezes and completed
  GenerationRuns on the same axis; one lane per Story over a search; the one overlay is volume.
  No model writes it. _Avoid_: "generated timeline". (ADR-0020, ADR-0028)
- **Story Milestone** *(product target)*: an evidence-backed development in a Story, dated by when
  the event occurred, distinct from publication time. (ADR-0041)
- **Thread**: two or more Stories in date order that continue the same affair, put together by the
  clustering pass. A Story is in at most one Thread, and a page shows at most five *steps*. An Admin can
  take a Story out for good; no other Story continues it after that. It says what came before, never that one Story caused another. A single Story's own reporting is its Timeline,
  not a Thread. (ADR-0047) _Avoid_: calling one Story a thread.
- **Short headline**: a Story's label of three to six words, from the call that names it. Refused, and so
  empty, if it holds a name or number that isn't in the Story's accepted headlines. (ADR-0047)
- **Grave Story**: a Story about deaths, attacks, war or disasters, marked by the naming call or by a fixed
  word list. A Story nobody could judge counts as Grave. It never appears on the landing page *(product
  target)* or beside the kitten. (ADR-0046)
- **Follow** *(product target)*: a Student's or Investor's choice to see on their desk what is new in a
  Story, or in a later Story of its Thread, since they last opened it. Shown inside Tessera only; nothing
  is sent. (ADR-0020, ADR-0047) _Avoid_: "subscribe", "alert".
- **Edition** *(product target)*: the real news the landing page shows: one Thread, one Story told from
  three sides, and a few companies. Made automatically, at most once a day; a part with nothing new keeps
  what it had. (ADR-0047)
- **Entity Relationship** *(product target)*: a typed, evidence-backed, dated assertion between
  Entities. Co-mention alone never establishes one. (ADR-0041)

## Coverage, markets and study

- **Publisher Leaning**: a Publisher's left/centre/right placement from a published third-party
  rating (AllSides, CC BY-NC 4.0), always shown with its source; unrated is stated, never guessed.
  Stored in the rater's five-point scale, collapsed to three at the read seam. (ADR-0035)
- **Coverage Spectrum**: how a Story's accepted reporting spreads across Leanings, counted over
  Articles, not Publishers.
- **Blindspot**: a Coverage Spectrum with effectively nothing from one side, named on screen.
- **Ticker**: the market symbol an organization Entity resolves to, from a small curated list keyed
  on the names the firehose emits ("Google", not "Alphabet Inc"). A Story resolves to one when an
  accepted Article's GKG Annotation or own headline names the organization. (ADR-0036)
- **Quote**: one Ticker's price and day move, always naming its provider so a Mock price never
  passes as real. Fetched and cached. **Indicator**: arithmetic Tessera computes over a price
  series. (ADR-0036)
- **Market Read**: a generated paragraph on what reporting and indicators each show, with no
  causal link and no advice (`prohibited_investor_language`). A failed Read is *refused*, tells the
  caller which rule stopped it, and is not cached. None is written over Mock prices. (ADR-0036)
- **Watchlist**: an Investor-owned set of Tickers and sectors.
- **Role Theme**: the visual identity of a role (Student: Studio, Investor: Terminal, Admin and
  signed-out: Newsroom). Not user-overridable; light/dark is the reader's axis. `DESIGN.md` is the
  contract. Replaced by one look for every role as spec 05 is built (ADR-0046).

## Roles

- **Student**: learning and context. Dashboard **Your desk**: My Briefs, Flashcards, citation
  export.
- **Investor**: business implications. Its own permissions and dashboard (watchlist, **Ready to
  analyse** Stories, implication Briefs); not "Student plus a lens". (ADR-0021)
- **Admin**: operator. Manages connectors, reviews clustering and entity merges, tunes
  PromptTemplates, inspects generations. Never implicitly owns a user's Brief.

## Acquisition

- **Publisher**: who originates reporting; carries the Terms Class.
- **IngestionConnector**: how Tessera receives data (`rss` for RSS 2.0 and Atom 1.0, GKG, DOC,
  `readability`). Not a Publisher. For the DOC API the question lives in the endpoint's query
  string. Admins create, edit and delete connectors; the seed converges the connectors it owns
  back by name, except `enabled`.
- **Extraction**: reading a Publisher's page for the body its feed teased, raising `feed_excerpt`
  to `api_content`. A connector (`readability`) that discovers nothing. Only RSS-discovered
  Articles without full text and never attempted; capped per run, paced per domain; firehose rows
  are out of reach. Skipped where the Terms Class is `syndicated_excerpt`. Failure leaves the
  Article on its rung and counts as failed. (ADR-0018, ADR-0024, ADR-0032)
- **IngestionRun**: one invocation of one connector and the only record of it: discovered,
  inserted, enriched, duplicate, rejected on rights, failed. Read from Postgres, never the queue.
- **Ingestion Worker**: the process that executes runs. (ADR-0015, ADR-0018)
- **Analysis Text Mode**: the text available for an Article, an ordered ladder, weakest first:
  `metadata_only` < `feed_excerpt` < `api_content` < `licensed_full_text`. `manual_fixture` sits
  outside it. Modes only move up. Wording must match the weakest mode in an EvidenceSet, and
  `metadata_only` never supports a claim alone. (ADR-0024)
- **Terms Class**: per-Publisher rights governing what Tessera *serves*: `licensed` clears every
  rung, `syndicated_excerpt` clears `feed_excerpt` only, `open_metadata` and `internal_only` clear
  no text. Storage for internal analysis is cleared globally. Auto-created Publishers default to
  `licensed`. Narrowing one is a reclassification, never a code change; it does not purge stored
  text. (ADR-0032)
- **Enrichment**: a second connector finding an Article Tessera holds (same canonical URL) and
  adding GKG Annotations or text higher on the ladder. A sighting that adds nothing is a Duplicate.
  _Avoid_: calling an enrichment a duplicate.
- **Duplicate**: reporting declined on arrival: the same report at a different canonical URL
  (normalized title + Publisher + date), or a same-URL sighting with nothing to add. Wire copy across
  outlets is kept; it is collapsed only inside an EvidenceSet, where `distinctPublisherCount`
  counts newsrooms. (ADR-0024, ADR-0027)
- **GKG Annotation**: one surface-name occurrence (person, organization, location, theme) in one
  Article, as GDELT reported it, before resolution. _Avoid_: "GKG mention" (GDELT's `mentions`
  file means something else). (ADR-0018)
- **Window Cursor**: where a connector's source got to: GKG, the 14-digit stamp of the last finished
  15-minute window; RSS, `lastBuildDate`; Atom, `updated`; DOC, nothing (re-ranked, capped at 250).
  Read from the connector's succeeded runs. Gaps are normal: GKG heals windows up to a two-hour cap
  (file names computed from the grid, never `masterfilelist.txt`); of a wider gap it heals the newest
  two hours, and the run states how many older windows it skipped.
- **Record Cap**: the DOC API's 250-record limit with no paging. A run asks for the maximum and
  states on the IngestionRun when it hit the cap. _Avoid_: reading `discovered` as "everything that
  matched".
- **Retention Window**: a configured period from *storage*, seven days by default, after which a
  GDELT-derived Article is removed: only GKG or DOC rows still `metadata_only`, or rows whose
  connector was deleted. RSS reporting, text-enriched rows, Articles a Story or Brief holds, and the
  Curated Corpus outlive it; GKG Annotations go with their Article. _Avoid_: expiring on
  `publishedAt`.

## Release

- **Preview** *(product target)*: an invite-only hosted instance of the current product, for
  rehearsing releases and showing the product to invited people. Not the alpha: a Preview
  invitation is not an alpha invitation and does not satisfy spec 07's invitation gate.
  (ADR-0044) _Avoid_: staging, beta, production, alpha.

## Not built

Typed relations (spec 03), a graph database (ADR-0019), a Story-scoped graph (always empty,
ADR-0028), alerting or change detection (ADR-0020), local embedding serving (ADR-0023), and the
course evaluation harness (ADR-0011).
