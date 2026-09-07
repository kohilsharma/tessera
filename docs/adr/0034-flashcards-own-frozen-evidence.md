# ADR-0034: Flashcards own frozen evidence

Date: 2026-09-04
Status: Accepted
Amended 2026-09-08 (chapter 04, items 1 and 3): a card's citations are labelled like every
other citation — "Publisher · date", with the evidence id in a `data-evidence-id` attribute
rather than in any reader-facing text. A failed synthesis call now errors instead of
falling back to a per-evidence-row question, so "What does source A1 report?" cannot be
made again. The decision below is otherwise unchanged.

## Decision

A Flashcard owns its question, answer, and citations into an immutable EvidenceSet. Search
generation selects only accepted Story membership, freezes the matching Articles, and asks the
model for cited cards. Generation from a completed analysis remains supported as a compatibility
entry point. SM-2 scheduling and review history remain unchanged.

Cards are fully listable, readable, editable, and deletable within their Student owner. Editing
question or answer does not alter citations; deleting a card cascades its private citation rows.

## Rationale

An AnalysisClaim is shared analysis output, not a Student-owned answer. Keeping the answer and
citations on the card makes search-born cards possible without weakening the citation invariant.
The accepted-membership gate prevents unreviewed firehose reporting from becoming study material.
