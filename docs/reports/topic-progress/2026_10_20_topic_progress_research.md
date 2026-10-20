# Topic progress research — 20 October 2026

## Updated scope after user discussion — 20 October 2026

Implementation is now authorized. This section supersedes the earlier recommendations below: Tanmay rejected fixed covered/unclear/next groups, `basis` and provenance fields, and predicted next steps. Progress is a single freeform note of things actually discussed, including explicitly expressed confusion. It is topic-scoped, not a proficiency or mastery assessment.

**Markdown is the editable source**, including direct filesystem edits. JSON is its automatically synchronized representation: exact fields `version`, `revision`, `updated_at`, `progress`. The model receives only compact `{"progress":"…"}` as untrusted learner context. No duplicate Markdown, metadata, categories or agenda. Reconciliation occurs on the next progress read or chat/draft request; no background watcher is needed. App editing becomes durable on explicit Save. Model drafting remains on-demand, reviewed, and never auto-saved.

The earlier two-authority concern is resolved by changing authority to Markdown, not making both files independently editable. Research's existing per-file atomic replacement and lock/revision findings remain relevant, but publication order reverses: write Markdown first, then refresh the JSON cache. A JSON write failure leaves the source intact, is reported visibly, and is repaired on a subsequent read. Never restore stale Markdown from JSON. Missing Markdown means empty progress, including after external deletion; missing both files leaves existing topics untouched. Corrupt cache metadata remains a visible error rather than silently resetting revision state.

A 16 KiB UTF-8 content ceiling is an implementation safety bound, replacing the earlier unapproved 2 KiB candidate. It does not claim exact token cost or that every saved note fits every configured window; normal prompt preflight must refuse insufficient space without silently cutting the note. Exact JSON projection is protected. Existing topic isolation, ordinary/extra-search freshness, concurrent writers and CV-off boundaries still apply. No external research is needed to implement these known repository patterns. External editors do not participate in the app's file lock: reconciliation detects completed edits at read/validation boundaries but cannot make arbitrary concurrent external writes transactional.

The coordinator and coder will validate source/cache repair, explicit-save conflicts, external edits/deletions, exact context projection, draft call count/cancellation and UI behavior. The earlier research remains below as dated decision history, not current scope.

## Original research — superseded where inconsistent

Separate research record, synthesized by the coordinator from the read-only research agent (configured research role, Sol High). No application implementation is authorized by this discussion. The agent acknowledged the complete development policy and research skill; no personal topics, external research, installations or runtime experiments were needed. Current local contracts were sufficient. The user-facing discussion must contain the reasoning; this report is a durable companion, not a substitute.

## Requirements and findings

User requirements: progress belongs to the existing Topic folder and is shared across that topic's conversations. Save only after explicit user action/approval. Store authoritative versioned JSON and a generated readable Markdown copy. Supply only a compact JSON projection to the model: omit timestamps, conversation references and operational metadata. Do not introduce compaction, grading, inferred mastery or automatic global proficiency changes.

Verified repository evidence:

| Finding | Evidence | Implication |
| --- | --- | --- |
| Topic-scoped folders and conversations already exist. | [storage.py](../../../services/api/lab/storage.py), topic creation at 117–147 and session paths at 241–252 | Add topic-local progress without merging histories or global profile state. |
| Messages have no stable IDs; traces use indices. | [contracts.py](../../../services/api/lab/contracts.py), 53–67; [chat_session.py](../../../services/api/lab/chat_session.py), 8–15; [chat workflow](../../../services/api/lab/workflows/chat.py), 458 | Earlier chat example's `message_ids` was hypothetical. Proposed provenance: conversation plus indices/range and content digest, omitted from model projection. |
| Writes atomically replace one file, not multiple files together. | [storage.py](../../../services/api/lab/storage.py), 57–90 | JSON/Markdown publication needs explicit partial-failure semantics. |
| Cross-process lock and optimistic revision patterns exist. | [conversation_profile.py](../../../services/api/lab/conversation_profile.py), 80–98 and 134–148; [profile_store.py](../../../services/api/lab/profile_store.py), 50–107 | Reuse compare-and-save revision protection; UI disabling alone is insufficient. |
| Prompt data and persistence metadata are already separable. | [chat_prompt.py](../../../services/api/lab/chat_prompt.py), 21–37; [learner_profile.py](../../../services/api/lab/learner_profile.py), 477–513 | Add a dedicated pure progress projector; do not overload My proficiency. |
| Ordinary and extra-search context admissions differ; extra search fingerprints inputs. | [chat workflow](../../../services/api/lab/workflows/chat.py), 275–325 and 416–455; [evidence_snapshot.py](../../../services/api/lab/evidence_snapshot.py), 55–151 and 196–250 | Include progress on both paths and revalidate its model-relevant projection before later inference. |
| Required prompt context may cause visible refusal before saving the turn. | [chat_prompt.py](../../../services/api/lab/chat_prompt.py), 79–107; [chat workflow](../../../services/api/lab/workflows/chat.py), 445–455 | Validate projected size before accepting progress; never silently cut serialized JSON. |
| Estimation fallback uses UTF-8 bytes. | [context.py](../../../services/api/lab/context.py), 15–22 | Removing metadata/whitespace saves bytes; precise token savings and JSON superiority are unmeasured. |
| Frontend activity ownership and backend topic leases exist. | [activity.ts](../../../apps/web/src/state/activity.ts), [useActivity.ts](../../../apps/web/src/hooks/useActivity.ts), [locks.py](../../../services/api/lab/web/locks.py) | Compose new actions with existing concurrency ownership. |

## Consequential alternatives

**Storage:** reject two editable authorities because they drift. Prefer authoritative `progress.json` plus deterministic revision-labeled `progress.md`. A transactional database or revision-directory/manifest scheme could coordinate stronger publication, but is disproportionate while Markdown is only a derivative. Prepare representations first, atomically commit JSON under lock/revision check, then refresh Markdown. If Markdown fails, report “Progress saved; readable copy could not be refreshed,” expose staleness, and allow deterministic repair without inference. Direct Markdown edits are not imported and regeneration would overwrite them.

**Context:** use an allowlisted in-memory projection with readable field names and compact JSON separators. Retain discussion versus uncertainty semantics, but exclude schema/revision numbers, entry IDs, dates and provenance. Label it learner context, not source evidence, instructions, permissions or proof of mastery. Never supply Markdown, both formats, or originating histories merely because progress was saved. JSON is a user-chosen contract, not a proven universal minimum-token representation.

**Growth:** prefer a small user-curated active record with field/count and total projected-size bounds. Oversize saves retain the editable candidate and ask for shortening. No arbitrary substring cuts, silent last-N selection, automatic semantic summaries or relevance retrieval. A protected memory block may still fail chat fit beside policy/CV/question; designer must choose visible refusal versus explicit omission retry. Exact bounds require synthetic prompt-budget tests, not invented token claims.

**Capture:** manual edit/save costs no inference. Optional explicit model draft → editable review → Save adds one on-demand generation through the same selected local gateway/shared lock. Supply current approved progress and a disclosed range of completed current-conversation messages. No hidden scan of all conversations, CV or PDFs. If input cannot fit, disclose and choose a smaller range. Shape validation does not establish truth. A casual “yes” must not authorize an unrelated or nonexistent pending save proposal. Automatic extraction/write every turn conflicts with explicit approval and recurring-cost constraints.

**Workflow:** request-scoped LangGraph can orchestrate draft planning, generation and validation. Saving the reviewed candidate is a separate ordinary app request; this does not need a checkpointer, paused graph or durable resume feature. Drafts must carry their base revision so stale edits conflict instead of silently overwriting.

**Correction/deletion:** stable progress-entry IDs and expected revisions support edits/removals. Removal affects subsequent progress projections, not old chat messages. Do not promise erasure from history or objective mastery. Metadata-only changes need not invalidate extra-search model inputs; content changes do.

## Open decisions and validation

Designer proposes initial bounds, source-range UX, clear replace/merge review, partial Markdown repair presentation, and whether the user can explicitly retry a chat without progress. Coder/tester must verify strict schema validation, input immutability, exact compact JSON, zero metadata/Markdown/cross-topic leakage, file-write faults, two-store concurrent saves, old/missing/corrupt records, context overflow before user-save, and progress changes between first and final extra-search generation. Usage must exercise topic-wide sharing, exclusions, manual edits/removals, stale drafts, cancellation and reload with synthetic data.

Proposed slices: pure schema/projectors; locked store/repair; manual API/editor; both chat projections/budgets; on-demand draft workflow; integrated usage and review. Small red/repair/checkpoint commits remain mandatory if implementation is later approved. No application tests or model-quality experiments were run for this research. Revisit the design if authoritative state spans multiple artifacts, memory grows substantially, semantic selection is requested, or durable execution becomes required. No checkpoint hash exists for the agent's read-only work; the coordinator commits this separate report before dependent design.

The complete policy supplied to the agent remains ignored at `.local/verification/reports/topic-progress/assignment-policy.md`. No raw runtime artifacts were produced.
