# 33. Provider selection is access and cost; no no-training contract is claimed

Date: 2026-09-03
Rewritten 2026-09-08: synthesis moved from Google's free-tier Gemini endpoint to a paid DeepSeek
key, so "both providers are free tiers" stopped being true. The decision's *justification* is
unchanged — access and cost, never a no-training contract — and the swap itself is recorded below.
Status: Accepted
Supersedes: the *provider terms* claimed in ADR-0018's final consequence and ADR-0023's rights
exception — "synthesis evidence text goes to the paid, contractually no-training provider
(ADR-0003)". ADR-0003's actual decisions (provider-agnostic interfaces, env-configured model IDs, our
own validate-and-repair loop, a Mock beside them) are unchanged and still hold. ADR-0023's provider
*choice* is also corrected below.
Depends on: ADR-0003, ADR-0025 (OpenAI-compatible hosts), ADR-0032

## Context

ADR-0003 never actually decided a no-training contract. It decided cheap OpenAI-compatible models
behind an interface. The no-training claim was attached to it later, by two other ADRs, as the
justification for a rights boundary: bodies may go to the embedding provider (ADR-0023's documented
exception), and full evidence text may go to synthesis *because* that provider is paid and
contractually excluded from training.

Read against the running `.env` on 2026-09-03, that sentence was wrong in both halves, and the two
providers had swapped places since it was written:

| | ADR-0023 decided | What ran |
|---|---|---|
| Embeddings | `gemini-embedding-001`, Google free tier | `nvidia/nemotron-3-embed-1b` via `integrate.api.nvidia.com` |
| Synthesis | "ADR-0003's paid provider … where no-training is contractual" | `gemini-3.5-flash-lite` via Google's OpenAI-compatible endpoint |

So the full evidence text — the strongest text Tessera holds, including extracted bodies — went to
Google's free tier. And ADR-0023 is the ADR that established, from Google's own terms, that
**free-tier content is training-eligible**: it may be used to improve products, and human reviewers
may annotate inputs and outputs. ADR-0023 cited that fact as a reason to be careful, then named as
the safe destination the exact provider it had just described as unsafe. Nothing in the code enforced
otherwise, because nothing could: a contract is not a code path.

There was no paid provider in this project then; both live providers were free tiers reached with a
key from a signup form. As of 2026-09-08 there is one: a paid DeepSeek key for synthesis.

## Decision

**A provider is chosen on access and cost. Tessera claims no no-training contract, and no rights
boundary rests on one.**

1. **Say what is true.** Evidence text and bodies leave the system for hosted providers whose terms
   do not promise they are excluded from training. All are named in `.env`, not in code (ADR-0003),
   so all are swappable; what is settled here is the *justification*, which was doing work it could
   not do.
2. **The exception is still an exception, on a different argument.** Bodies leaving the system for
   embedding (ADR-0023) and evidence text leaving it for synthesis are both accepted, and what makes
   them acceptable is the same thing that makes ADR-0032 acceptable: public news reporting, no user
   PII, one demo machine, a course project with no commercial exposure (ADR-0001). Not a contract.
   Paying DeepSeek changes none of that argument — a paid tier is chosen for rate limits and
   reliability, and "paid" is not a no-training contract either.
3. **What runs since 2026-09-08**: the OpenAI-compatible NVIDIA endpoint for embeddings
   (`nvidia/nemotron-3-embed-1b`), and DeepSeek's OpenAI-compatible endpoint for synthesis
   (`deepseek-v4-flash`, paid key). Both are reachable through ADR-0025's transport with no new
   code, which is the seam earning its keep. Embeddings deliberately did not move: DeepSeek has no
   embedding endpoint, and changing the embedding model changes the vector space — a fresh volume
   and a full re-embed, for nothing. The one compatibility point verified before the switch was
   `response_format: {"type": "json_object"}`, which every prompt in the codebase depends on.
4. **If a no-training destination is ever wanted**, it is an `.env` change plus a paid account, and
   ADR-0003's interface is what makes that a config edit. That is the whole of the mitigation, and it
   is enough for this project.

## Consequences

- The rights story stays short and honest: **one** rule with teeth, per-publisher and hand-set, over
  what Tessera *serves* (ADR-0032); no claim at all about what a provider does with what it is sent.
  A viva answer of "chosen on access and cost, training terms unstated, and here is why that is
  acceptable for this build" is defensible. "Contractually no-training" never was.
- Cost is no longer $0/month for synthesis. That is the price of rate limits that do not move under
  a demo, and ADR-0003's actual goal — cheap, swappable models — still holds.
- `SYNTHESIS_LIVE_SMOKE=1` is the only test path that reaches a provider, and `vitest.config.ts` pins
  the `SYNTHESIS_*` keys empty otherwise, so the default suite still sends nothing anywhere. That
  guard predates this ADR and is unaffected by it.
- 429 handling was already correct for a paid provider (ADR-0025's transport: five attempts,
  `Retry-After` honoured, exponential backoff with jitter, `provider_error` on exhaustion) and is
  unchanged. No Mock fallback was added: silently answering with fake synthesis when the real
  provider is down would be worse than failing.
- **The risk accepted:** provider terms change without notice. Re-checking before a demo is an
  operational habit, not something an ADR can fix.
