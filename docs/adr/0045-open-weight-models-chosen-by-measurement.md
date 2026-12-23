# 45. Open-weight models, chosen by measurement, free hosts first

Date: 2026-12-10
Status: Accepted; embedding model chosen 2026-12-18: BAAI/bge-m3 on Workers AI (PV-21, #214),
thresholds measured on a re-embedded clone (PV-22, #215), development re-embedded and switched on
2026-12-20 after the shadow gate (PV-23, #216); generation acceptance runs done 2026-12-20
(current provider) and 2026-12-23 (Workers AI) (PV-24, #217). The Preview keeps the current provider,
`deepseek-v4-flash` on DeepSeek's API, as a founder-approved exception to free hosts first; #217 found
DeepSeek's price page sending that id to DeepSeek-V4.1-Flash-1214. Gemma 4 26B on Workers AI completed
10 of 10 cases with valid citations and is the free alternative. Development's provider is unchanged
Extends: ADR-0040 (cost-first providers; a changed embedding model needs a versioned
re-embedding), ADR-0025 (OpenAI-compatible hosts), ADR-0033 (access and cost; the Mock is never a
silent fallback). Supersedes, for now, ADR-0041's "OpenRouter for consolidated application AI
billing"; where they differ, this record overrides spec 07.

## Context

The embedding endpoint in use is a trial endpoint its provider marks deprecated, and its trial
terms allow evaluation, not production. Synthesis runs on a paid API. A hosted Preview (ADR-0044)
needs both on hosts that permit production use. Every Story, Flashcard and frozen EvidenceSet must
survive the change: the clustering threshold, the pending-review band and the near-duplicate floor
are calibrated to the current model's similarity scale, and stored vectors do not record which
model made them.

## Decision

**Open weights first.** Prefer open-weight models whose licence permits commercial use, so a host
withdrawing a model does not take the model away. Keep at least two known hosts for each chosen
model: free hosted models do get withdrawn (Workers AI deprecated one on 2026-11-20).

**Free hosts first, paid only when none passes.** A free host is used in production only after its
terms are checked for commercial use. For Cloudflare Workers AI, the first candidate host, the
check is done (2026-12-16): Cloudflare's Workers AI service terms say the customer retains "all
applicable intellectual property and other proprietary rights" in inputs and outputs, each model's
own licence applies on top, and no page read restricts commercial use on the Free plan. Its AI
acceptable use policy adds two duties: an app built on it that others use must state use
restrictions and an AI transparency notice in its own terms, and outputs must not train or distil a
model. Free tiers that forbid production use are excluded.

**Embeddings are chosen by a small comparison.** The candidates are bge-m3 and
Qwen3-Embedding-0.6B (both 1024 dimensions). The comparison measures retrieval on Tessera's own
Articles and includes a cross-host parity check: the same weights on two hosts must agree at
cosine 0.99 or better on a sample of stored Articles. Development and the Preview embed through
the same host. The switch is a model change, so it brings the versioned re-embedding ADR-0040
requires, recalibrated thresholds and the shadow gate below, all before the Preview runs
always-on. If neither candidate passes, the fallback is
the current model's open weights on a paid host.

**Generation is chosen by an acceptance test on a clone.** A candidate replaces the current
provider only after it is measured on valid-JSON rate, citation-validation pass rate and timeouts,
and the founder has read ten of its outputs. Development keeps the current provider until one
passes. This record names no winner.

**The shadow gate.** A model change that touches stored vectors or generation runs first on a
clone. It lists every changed Story membership and every changed generation, runs `tessera
verify-evidence` before and after, and waits for the founder's review before reaching the
founder's database. Frozen EvidenceSets and saved Briefs never change.

## Considered options

- **The current embedding model on a paid host.** The smallest change, since the vectors could stay
  if weights, precision, pooling and prompts match. Kept as the fallback.
- **Local models on the development machine.** The models that fit cannot generate at usable
  speed, and a laptop is not a production host.
- **OpenRouter consolidated billing (ADR-0041).** Paid by design. Revisit when paying.
