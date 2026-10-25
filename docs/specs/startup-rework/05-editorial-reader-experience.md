# 05. Editorial reader experience

Master story IDs covered/reused: 1-23, 57-60.

Prerequisites: stage 01 has completed visual and route parity before this redesign begins. Stages 02-04 provide real eligible evidence, current Story intelligence, dated milestones and relationships, the support contract, and stable research/save boundaries. Design exploration may begin after stage 01 when it helps answer a concrete question; final layouts and interaction contracts settle with the data contracts. The invited-alpha admission guard is implemented before any signed-in surface is exposed.

Deliverable and exit gate: a coherent editorial landing, reading, search, timeline, Entity exploration and research-entry experience that feels specific to Tessera, works on phones and laptops, and presents concise supported intelligence with optional depth. Parity visuals are the migration baseline only; the redesign can replace them deliberately.

Handoff to 06: a connected reader path with stable entry points for saving and optional study, evidence interactions that preserve focus and position, and representative real content suitable for tutor and study design.

## Problem Statement

Readers come to understand current affairs, not to operate a dense intelligence console. The current interface must first survive migration with its behavior and visuals intact. After that, the product needs the selected Expressive editorial identity and a clear path from a useful public Story account into evidence, history, connections, research and saved learning. Replacing the visuals too early risks designing around contracts that later change; keeping parity visuals forever misses the selected product direction.

The experience must be concise without hiding evidence or uncertainty. It must support English-language India and world coverage honestly, distinguish empty results from failures, and let capable readers choose how much context to open. Distinctive motion and composition should help orientation and feedback without blocking reading or removing user control.

## Solution

Use the selected A, Expressive editorial direction: recognizable typography, spacious Story reading, strong headlines, asymmetric composition, pale backgrounds, dark type and a deliberate accent. Put supporting sources adjacent to claims and reveal passages in context when selected. Start the landing page with a striking Story-focused composition that demonstrates how Tessera supports understanding, then gives immediate access to useful news. Avoid a generic AI template and avoid forcing every research detail into the initial screen.

Present a concise current account, consequential uncertainty, reporting/update dates and accessible source counts. From a claim, open the exact supporting snapshot and provenance where permitted; preserve reading position and return focus on close. Let readers continue into dated event milestones, focused Entity neighborhoods and sourced paths. Search can return several distinct Stories and Entities and connect to relevant timelines without merging events merely because they share a name. Research remains a chosen signed-in task; basic public browsing and search must remain useful without a personal AI call.

Use real representative content to explore the landing hero and complete reading/research path before final tokens. Desktop may place evidence beside a reading column; phone layouts may reveal it inline or in a contextual panel. The same content, citation, scope and state information remains available at both sizes. Build fluid, youthful motion with clear interaction feedback and user control. Reduced motion is not the default art direction, while keyboard/focus use, operability and accessibility remain required. Effects must not delay content, hide an action or trap a reader.

## User Stories

1. As an anonymous reader, I want useful current Stories and basic search without registering, so that I can judge the product before sharing an identity.
2. As a reader, I want dates and meaningful freshness states visible, so that I can tell reporting age from analysis-update age.
3. As a reader, I want concise current intelligence with inspectable citations, so that I can understand the main facts and then check their basis.
4. As a reader, I want disagreement, qualification and uncertainty close to the affected claim, so that the visual hierarchy does not imply stronger certainty than the evidence.
5. As a reader, I want to open a citation and return to my place, so that evidence inspection does not lose the thread.
6. As a reader, I want concrete reporting comparisons and provenance, so that I can judge differences without confusing them with a Publisher rating.
7. As a reader, I want search results to keep related but distinct Stories distinguishable, so that shared terms do not collapse separate events.
8. As a reader, I want relevant event milestones and their dates, so that I can follow development beyond Article publication order.
9. As a reader, I want a focused Entity neighborhood and supported path with chosen expansion, so that connection tools do not become a global hairball.
10. As a reader, I want useful loading, empty, error and unavailable states, so that missing data is not presented as a conclusion.
11. As a reader, I want reading, search and evidence inspection to work by phone, laptop and keyboard, so that the editorial design remains usable.
12. As a reader, I want immediate, controllable motion and feedback, so that interaction feels responsive while leaving room to read and think.
13. As a Student, I want research and saved work reachable from the news path, so that optional private use feels connected rather than like a separate product.
14. As a reader, I want a recognizable Tessera identity, so that the product does not look like a generic generated dashboard.

15. As a reader choosing a private action while signed out, I want sign-in to return me to the relevant Story/question/task, so that I can continue without a false save or completed-work claim.

## Implementation Decisions

### Content hierarchy and interaction

The first view answers: what happened according to the retained evidence, what matters now, how current the account is, and where its important uncertainty lies. Put detailed comparison, passages, dates, milestones, Entities and connections one deliberate action away. Keep content hierarchy stable when switching between current and saved information. A saved Brief's frozen basis must not be styled as the current Story update.

The source panel exposes Publisher, original link, relevant reporting date and provenance. Display only passages permitted by the applicable source contract; a citation/provenance record may remain inspectable when serving the text is not allowed. Do not reproduce full Articles as a substitute for publisher links. Counts must say what was counted and must not treat syndicated copies as independent corroboration. Article publication, event date, observation and analysis-update time remain separate labels when relevant.

Framing/coverage comparison exposes the evaluated material/window and consequential limits on demand, using the contract from 03. Partial or unseen reporting cannot establish an Article-wide omission. Keep attributed Publisher ratings separate from Story findings and disclose relevant source/perspective concentration without invented scores.

A signed-out private-action flow returns an admitted active user to the selected Story/question/task after sign-in. Coordinate with 04 to preserve that context without a global cross-visit history feature. Do not present pre-auth retrieval, paid work or saving as completed; uninvited/disabled users remain denied.

Timeline entries show supported event milestones, not a list of newly ingested Articles. Entity views begin with relevant Stories and a bounded neighborhood; expand by reader choice. A co-mention stays explicitly distinct from a typed relationship, influence, ownership or causation. Paths expose their dated, sourced steps. Research entry carries the reader's current Story/date context when useful without implying a search result is a complete history.

### Visual system and motion

Treat the six role palettes and existing visuals as parity requirements for stage 01. During this redesign, re-evaluate the current palette/type/layout deliberately under the selected editorial direction; preserve the four route archetypes and useful shared empty/loading/error states where they fit. No new visual system is mandated merely by the old tokens. Use suitable existing components, icons and charts where they serve the composition. Existing Motion and Phosphor are candidates; any skill-recommended alternative, package, icon set, smooth scrolling or animation stack needs a specific reason and a deliberate choice. Skill instructions do not mandate adding dependencies.

Apply the repository's `impeccable` workflow before changing a route, component or stylesheet. Use `apple-design` for interaction and motion decisions, `web-design-engineer` to explore and validate browser-rendered alternatives, `build-awwwards-quality-sites` for the landing composition, and `no-ai-design-slop` as a quality gate. Begin with real Story/evidence/landing content, not empty template rectangles. Compare a focused set of rendered directions, then define tokens and shared component rules against chosen content. Keep motion interruptible, preserve scroll/focus context, respect system and user reduced-motion settings, and make controls operable without pointer gestures.

No extra PWA, offline mode, analytics, Sentry, global reading-history/preferences, cross-visit resume product, feedback widget, or new sharing/export shortcut is introduced. Preserve existing citation export and the separately agreed learning reminders. Opening a citation without losing the current reading position is local interaction state, not a new cross-visit history feature.

## Testing Decisions

Use a representative real-content journey from anonymous landing to Story, citation, milestone, Entity path, search, research entry and save entry. Check long and short headlines, missing event dates, conflicting claims, syndicated copies, restricted passage display, unavailable original link and a supported but incomplete timeline. The experience must distinguish a real empty state from a failed request or unavailable evidence. Include incomplete-body comparison with visible basis/limits and no unsupported omission claim. Walk sign-in continuation for an admitted user, uninvited denial and disabled denial, with no lost task context or false save success.

Browser-check phone and laptop widths plus keyboard-only navigation, visible focus, citation open/close, return position, touch targets, text enlargement and motion settings. Verify transitions can be interrupted and do not delay or obscure the underlying content. Test the same content path with reduced motion enabled; no action may depend on animation to be understandable.

Review the rendered landing hero and reader flow against the selected expressive editorial direction and real content. Check hierarchy, line length, source adjacency, date meaning, state copy, contrast and focused expansion. Ensure tutor/character assets are not fetched for ordinary news reading. Run the repository's frontend verification methods when implementation is authorized; do not report a design as validated from a specification alone.

## Out of Scope

No redesign before parity; no forced teaching, diagnostic or tour; no generic dashboard/template conversion; no global graph by default; no article republication; no PWA/offline mode, analytics, Sentry, new notification product, cross-visit reading history, general preferences product, new feedback widget, or new sharing/export shortcut. No requirement to adopt GSAP, Three.js, smooth-scroll tooling, a new icon library or paid component kit.

## Further Notes

Public decisions: [ADR-0038](../../adr/0038-student-first-product-and-free-alpha.md), [ADR-0041](../../adr/0041-product-targets-and-student-intelligence.md), [ADR-0030](../../adr/0030-frontend-library-stack.md), [ADR-0031](../../adr/0031-bureau-retired-theme-by-role.md), [ADR-0032](../../adr/0032-rights-policy-licensed-by-default.md), [ADR-0027](../../adr/0027-generation-partial-acceptance-no-escalation-ladder.md), and [ADR-0028](../../adr/0028-graph-firehose-derived-rolling-not-story-scoped.md). ADR-0031 records the withdrawn Bureau; its history is not a mandate to restore that design.

Local context required, unavailable in a clean clone: `full-product-spec.md` (reviewed master; do not edit), `current-plan.md`, `reader-journey.md`, `ux-evidence-research.md`, `frontend-ecosystem-research.md`, `component-system-decision.md`, `build-plan.md`, `research-register.md`, and `decision-chronology.md`. Preserve the research lineage and the selected visual direction; proposals and reference research are not evidence that a screen has been rendered or usability-tested.

This is a design and behavior specification. No rendered design or browser acceptance result is claimed.
