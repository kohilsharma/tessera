# 40. Target Students aged 13+ and allow cost-first AI provider selection

Date: 2026-10-21
Status: Cost-first provider preference retained; initial-alpha age scope superseded by ADR-0041
Extends: ADR-0038. The 18+ alpha and mandatory private-input no-training recommendations
were rejected; they were not accepted decisions.

Update, 2026-10-24: the founder subsequently selected an India-only **18+ initial alpha**.
[ADR-0041](0041-product-targets-and-student-intelligence.md) governs that later decision.
The rejection described above and the 13+ paragraphs below are historical, not the current
invitation requirement. Future minor support is deferred. The cost-first provider preference
and the distinction between configuration changes and embedding-space transitions remain.

The intended Student audience starts at age 13, including 13-17-year-olds. The founder does
not require a no-training or no-product-improvement contract at this stage: inexpensive
providers whose applicable terms permit such use may be considered. Cost remains subject
to useful output, evidence integrity and the existing operating cap. A free trial or a
personal coding subscription does not establish a durable production API arrangement.

This is the founder's product preference, not consent on behalf of Students or their
guardians, nor permission to submit text that a source/provider does not permit. Select
providers and design the required age, consent, disclosure and deletion handling for the
actual launch countries. Under-13 support is outside this target; the mechanics of age
verification and anonymous browsing are not selected here.

Keep text synthesis behind the existing provider boundary with configured origin/model,
citation validation and recorded provider identity. A compatible text endpoint can often
be changed through configuration, followed by compatibility, quality and cost checks.
Provider-specific capabilities may need an adapter change. Switching affects future requests;
it does not automatically undo the previous provider's processing of earlier submissions.

A changed embedding model requires a separate versioned re-embedding and query transition,
even at matching vector dimensions. Existing frozen evidence and saved work must survive.
No model, endpoint, source-use basis, numerical allowance, guardian-consent mechanism or
launch-country boundary is selected by this decision. No implementation is authorized.
