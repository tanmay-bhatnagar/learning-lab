# General message reprocessing design — 29 October 2026

Separate coordinator synthesis of the configured designer (`gpt-6.1-sol`, medium), which acknowledged the entire Code policy, design skill and read-only scope, read the completed [research](2026_10_29_message_reprocessing_research.md) at checkpoint `be58695`, and inspected operation/recovery/message contracts. This report preserves the original proposal; Tanmay approved implementation on29October, including the recommended editable copies. Follow the separate implementation record for validated refinements. No application/docs/Git writes, model calls, installations or personal-data access occurred in the designer role; the coordinator owns this report and its commits.

## Recommended learner experience

Recommend **answer versions inside the same conversation, each retaining its own continuation**. Do not choose append-at-end merely because implementation is smaller. Appending is a credible different action: revisiting a question now, rather than regenerating it at its earlier position.

Example:

```text
Q1: Which method is better?
A1 version 1: Method X.             [Paper A]
Q2: Why is X better?
A2: Explanation about X.
```

Regenerate Q1 with Paper B:

```text
Q1: Which method is better?
A1 version 2: Method Y.             [Paper B]
```

Q2/A2 remain with version 1. They do not appear after version 2 as though “Why is X better?” followed “Method Y.” Selecting version 1 restores its continuation; selecting version 2 shows its continuation. A new message follows the selected version. Both live inside the same existing Default/named conversation, with no separate sidebar chat. Selection itself performs no inference.

Tanmay approved this recommendation for implementation on29October. This design report alone is not proof of implemented behavior.

## Alternatives and tradeoffs

| Alternative considered | Benefit | Cost / conclusion |
| --- | --- | --- |
| Append a labeled reprocessed turn at the end | Smallest current append-only storage/recovery change | Duplicates the question and means revisit-now rather than alternatives at the original position |
| Comparison-only alternate | Useful comparison without replacing current discussion | Still needs a clear rule for which answer the next message follows |
| Same-chat versions and continuations | Preserves original evidence and causal history; fits regeneration | Requires coherent history, recovery and dependent-consumer contracts; recommended |
| Separate conversation fork | Clean independent continuation | Exceeds intended same-chat behavior unless separately chosen; raw copying imports/identities is unsafe |
| Overwrite answer, retain later messages unchanged | Small UI surface | Misrepresents later references/corrections; reject |
| Regenerate subsequent answers automatically | Could produce a newly consistent transcript | Unexpected model calls/cost and content replacement; reject |

Use an application-level path/reference model, not a universal arbitrary-node graph or LangGraph checkpoint branches. The central lesson is that regeneration changes causal history, not just rendered answer text.

## One explicit action and an isolated draft

Use **Regenerate** on a genuine learner question or its associated answer. Imported generated-context records are ineligible.

1. Open an action-local panel attached to that question.
2. Show the question, proposed files, current model/think/context settings and explicit extra-search choice.
3. Explain that another version is created and later messages stay with their original answer.
4. Generate only after the user's explicit action.
5. Stream the candidate at that location.
6. On successful publication, select its answer/continuation; retain the old version and its continuation.
7. If stopped or failed, retain the prior selected continuation. Keep the failed/incomplete attempt inspectable without silently replacing a successful answer.

Opening, cancelling or completing the action must preserve the ordinary composer's unsent text, files and options. No automatic downstream generation.

### Question editing — unresolved

Designer recommends allowing an editable **copy** in the same panel. Edited wording becomes a preserved question/answer version; original text is never overwritten. The continuation model needs an explicit input record anyway, but editing adds UI/schema/validation coverage and is not assumed authorized.

Keeping wording fixed initially is a valid product choice, not an architectural limitation. Discuss it with Tanmay.

## Model context and cost

For a question at an earlier point, construct:

`current governing policy/current applicable learning context + selected continuation before the chosen question + freshly selected evidence + chosen question once`

Exclude its old answer/thinking, later messages/imports, hidden alternatives and other continuations. Apply normal whole-request fit/evidence-retention rules. Keep **full saved session** separate from the pure **model-history projection**; never truncate the persistence object used for publication.

This uses the existing selected local model/gateway and ordinary or opt-in LangGraph execution. It does not spin up another model, generate a summary of hidden branches, replay saved graph steps or continue lost tokens. Switching saved versions costs no generation; each explicit Generate is a new normal request (with the existing bounded additional-search behavior when explicitly enabled).

### Current learning context stays current

Load current runtime policy, approved Topic progress, My proficiency, conversation preferences and eligible CV context under existing rules. These may reflect later learning. State: “Uses the earlier conversation up to this question, plus your current learning context.”

Changing files changes **fresh document retrieval**, not erasure of earlier chat or learning memory. Do not promise “only these PDFs”: retained earlier discussion or current approved progress may mention a removed document. Do not add multiple context modes by default. A separately requested no-earlier-chat option could be designed later.

## File and settings defaults

- Start from documents recorded for the selected question version.
- Show deleted/unavailable/not-ready files; require removal/replacement rather than silently dropping them.
- Do not silently substitute the normal composer's current files.
- Permit no documents where ordinary chat permits it.
- Preserve indexed-material requirements when extra search is enabled.
- Use current selected model, thinking and context settings, visibly disclosed.
- Keep extra search an explicit action choice, initially off like a fresh ordinary request.

These are proposed defaults, not additional user requirements. Discuss only if Tanmay wants different behavior.

## A small versioned continuation model

Recommend a **full append-only saved-message ledger plus ordered continuation references**. Each accepted generation still has a unique physical turn and operation ID. The new question record links to its origin even when the UI groups it with one logical question. Never give two assistants the same operation identity or weaken duplicate validation.

Illustrative storage, not a final schema:

```json
{
  "schema_version": 2,
  "revision": 7,
  "messages": ["all saved message records with stable IDs"],
  "paths": [
    {
      "id": "original-path",
      "message_ids": ["q1", "a1", "q2", "a2"]
    },
    {
      "id": "new-path",
      "origin": {"path_id": "original-path", "question_message_id": "q1"},
      "message_ids": ["q1-version-2", "a1-version-2"]
    }
  ],
  "active_path_id": "new-path"
}
```

A longer conversation shares its prefix message IDs across paths without copying bodies. Explicit reference lists are easier to validate than compressed parent-linked ancestry. Compression is an optimization without demonstrated current need.

Validate conversation-local references, unique IDs/no duplicate reference within a path, operation/user/assistant links, eligible origin question, prefix/replacement position, immutable import ownership and supported stored versions. Unknown/corrupt versions fail visibly.

### Atomic acceptance, completion and selection

Save a new accepted operation, origin and candidate continuation atomically. Keep the old selected continuation authoritative while generating. Successful publication atomically saves the assistant/status and selects the completed candidate. Failure/cancellation preserves the old selection. Reuse consumer/publication/finalization completion gates; graph completion alone is insufficient.

Selecting a saved version persists its selected continuation for reload without rewriting/deleting another one. Requests include displayed path identity and expected revision so another tab cannot silently redirect a write. An idempotent resend must not reselect a path after the user has deliberately changed it elsewhere.

## Four distinct views

| View | Owner / use |
| --- | --- |
| Full ledger | Storage, validation, recovery, preservation and explicit full-history export |
| Selected continuation | Display and subsequent normal chat context |
| Regeneration prefix | Selected continuation strictly before the target question |
| Progress range | Contiguous eligible displayed messages from one selected continuation |

Keep messages GET backward-friendly in shape: `messages` can remain the displayed selected continuation with additive path/revision metadata. The complete stored ledger needs an explicitly identified representation rather than accidental exposure as active history.

Version-2 mutations must carry valid path/revision fields. Older clients hitting the new server must fail visibly if those are missing, rather than append to an unintended path. Stored-version compatibility needs characterization and tested refusal of unsupported writes.

Coordinator compatibility caveat: a new server can reject old client payloads, but cannot retroactively change already released binaries' readers. Before committing to the illustrative format, coder must prove safe downgrade/refusal or explicitly require restoring a compatible backup. Do not claim that merely adding schema_version makes every historical binary reject it. This is an unresolved technical validation gate, not a request to broaden product behavior.

### Context meter

Session.context is currently the latest stored request budget; it is not proof of an older selected answer's usage. On version switching, clear the meter/show unassessed unless selected-result provenance proves the association. Otherwise wait for a fresh request/fit result. Avoid invented historical measurements or large new snapshots just to populate the display.

## Imports and learning progress

These consumers must align with selected history rather than the full ledger.

**Imports:** keep immutable summary/prerequisite records owned by the same conversation. If a record already exists on a hidden continuation, an explicit import can attach its reference to the selected continuation without copying content/identity or activating the hidden continuation. Repeated attachment to that path is idempotent. Full-ledger validation remains strict; selected projection determines whether valid imported context enters a prompt. An import later than the regeneration cutoff is absent from that request.

Current conversation focus/preferences remain current unless explicitly changed. Choosing an old answer does not restore old proficiency or assessment focus behind the user's back.

**Progress drafts:** select displayed contiguous completed messages from one chosen continuation. Use stable displayed-message IDs, path identity and an expected revision/digest; reject stale/noncontiguous/ineligible selections. Do not combine mutually exclusive answers because both exist in storage. Preserve earlier saved progress/provenance and never automatically rewrite approved Topic progress or My proficiency after regeneration/version selection. The learner can explicitly correct a note that still reflects an older answer.

## Eligibility and conversation-local legacy upgrade

Targets are genuine prior learner questions, including completed/failed/stopped/interrupted attempts. Role=user alone is insufficient because generated summary/prerequisite imports use that role. Current linked targets use stable IDs and scoped ownership.

For an unlinked legacy question, propose a guarded index/content-prefix digest descriptor validated under the lease. On the first explicitly accepted regeneration, upgrade **that conversation**: assign stable message IDs/initial path while preserving original bodies, order, imports and existing operation links. Never infer legacy assistant identity from text/timestamps/adjacency. The initial path preserves old order; a new prefix before a selected question need not invent the old assistant's operation association.

Do not bulk-migrate all topics on read/open. Migration is versioned, conversation-local, explicit and regression tested. Exact preflight/upgrade publication ordering must preserve the rule that refusal does not create an accepted generation.

## Idempotency and recovery

Each deliberate Generate has a new action/request ID. A network resend/double-click of the same accepted action must not start another inference.

Store request ID, payload fingerprint, origin and operation identity atomically with acceptance. Same ID/different accepted payload conflicts. Same accepted ID/running identifies that operation without dispatch; completed resolves its result; stopped/interrupted returns that state without auto-restart. A deliberate additional version gets a new ID.

A dedicated reprocessing POST can return an already-accepted structured response with operation/status/result references followed by canonical refresh; it need not replay tokens or attach another consumer to a live stream. Inspect duplicates non-mutating before generic busy rejection and recheck under acceptance lease. Do not recover an actively running operation during duplicate inspection.

Recovery examines linked operations across the full ledger, including hidden and candidate paths. Saved success wins over stale status; incomplete stays incomplete; no duplicate append, automatic inference or activation of an interrupted candidate. Preserve all original answers/continuations. Reuse family-owned persistence, not a universal new journal.

## Stop, stale UI and concurrency

For generation owned by this tab: explicitly stop (or stop-and-prepare), await local settlement, reload canonical history through the topic-locked read, revalidate target/files, then enable explicit Generate. Local idle is not server-idle proof.

Initially show busy state for another tab's operation and require stopping in its owning tab; this tab's AbortController cannot cancel it. Do not introduce a generic cross-tab cancellation service silently.

On 409/stale revision, preserve action edits, refresh canonical state, explain the change and require another explicit Generate. No automatic inference retry. Newly optimistic messages need canonical IDs before actions become available; use stable message keys and targeted pure stream transitions rather than array-index keys.

## API and module seams

Illustrative request (not final API):

```json
{
  "request_id": "uuid",
  "target": {"question_message_id": "uuid", "path_id": "uuid", "expected_revision": 7},
  "question": "Edited copy only if editing is approved",
  "file_ids": [],
  "model": "selected-local-model",
  "think": false,
  "context_limit": 32768,
  "extra_search": false
}
```

Resolve original content/provenance server-side; do not trust browser-supplied history, citations, answer text or arbitrary path links.

| Cohesive seam | Responsibility |
| --- | --- |
| chat_reprocessing | Pure eligibility, origin/target resolution, immutable prefix and request fingerprint |
| chat_paths | Pure version/path validation, active projection, selection and transitions |
| chat_operations | Existing acceptance/publication authority extended for origin/idempotency, preserving unique operations |
| chat_recovery | Exact full-ledger/candidate reconciliation |
| Existing chat workflows | Reuse ordinary/extra-search execution with separate model history and full publication session |
| Store | Versioned read/write compatibility and atomic persistence |
| Thin HTTP | Scope, schemas, lease/resource lifetime, revisions/idempotency and stream framing |
| Browser API/state/hook/components | Validated wire boundaries, pure transitions, abortable effects, stable rendering and isolated action editor |

No cloned chat engine, second model, graph saver, compaction or autonomous work.

## Meaningful implementation/verification gates after discussion

1. Characterize current operations/recovery/imports/progress and settle stored/wire compatibility.
2. Pure target/path/prefix rules; immutable full ledger and hidden-history exclusion.
3. Conversation-local legacy upgrade and authoritative versioned validation.
4. Atomic origin/idempotency acceptance and publication/selection.
5. Ordinary chat integration through existing fresh admission/execution.
6. Extra-search initial/final/fallback and current-input freshness.
7. Recovery, Stop/cancellation and ambiguous saves across continuations.
8. Stable browser identity, action-local draft and canonical settlement.
9. Version selection, continuation rendering and context-meter provenance.
10. Import attachment and progress-range alignment.
11. Independent review and actual isolated end-to-end/crash checks.

These are passing gates, not a promise of exactly eleven commits. Preserve each meaningful red/WIP/repair/docs checkpoint separately, commit before dependent slices, and never declare partial multi-consumer integration ready. Source-format exposure and all consumers must be compatible before enabling the feature.

Acceptance must cover earlier/latest questions in every terminal state; Paper A/B, unavailable/no documents; editing if approved; original/new continuation and follow-ups after reload; hidden context exclusion; current progress/proficiency and CV boundaries; duplicate/resend/deliberate new attempt; Stop during decision/lookup/final stream; admission/publication crash; unsent composer preservation; imports and progress on both paths.

## Discussion and outstanding decisions

Prioritize:

1. **Versions/continuations:** is preserving alternate answers and their own later discussion inside the same chat the desired experience, rather than appending a revisit at the end?
2. **Question editing:** editable preserved copy alongside document changes, or fixed wording initially?
3. **Context meaning:** earlier conversation prefix plus current learning context; fresh answer today rather than exact historical replay?

Original-version document defaults are reasonable without another questionnaire unless the user prefers otherwise. No choice is recorded as accepted merely because the agents recommend it.

## Evidence, learning and limits

The completed research at `be58695` establishes the flat ledger, operation invariants, prompt/persistence coupling, current context and missing optimistic IDs; direct design inspection confirmed the relevant contracts. No new external research was needed because the research report already checked the framework claims. No design-specific model/browser/runtime test or implementation is claimed.

The recommended approach costs more application compatibility/UI/consumer work than appending at the end. Its benefit is coherent conversation history and the intended in-place regeneration experience without new model instances. Its representation, legacy upgrade, cancellation coordination and UI comprehension remain unverified until code/testing is authorized. Coder/tester own those future gates; coordinator owns user decisions and synthesis.

Change the recommendation if Tanmay explicitly prefers revisit-at-end, does not want continuation selection, or requests separate chats. Do not substitute one merely because it is smaller.
