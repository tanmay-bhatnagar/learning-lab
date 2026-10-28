# Restart recovery design — 23 October 2026

Separate coordinator synthesis of the configured designer (Sol Medium), which acknowledged the full policy/design skill and read the completed [research](2026_10_23_restart_recovery_research.md) at checkpoint `62c9d28` plus pivot section11 before finalizing. No code/Git writes, personal data, installs or model calls by the designer. Discussion proposal only; no implementation approved. User walkthrough must present affected process before solutions/tradeoffs for each point. Unsaved editor text and unapproved progress candidates remain excluded.

## Scope distinction

Recommend saved-state recovery plus explicit fresh retry as a first milestone, retaining existing LangGraph execution. It recognizes committed results, identifies interruptions and reruns only after a user action. It is not persistent graph-step resume, token continuation or automatic startup inference. If R1 requires durable graph continuation, leave that visibly pending; do not redefine completion by terminology.

## 1. Record enough before execution

Affected primarily: ordinary/extra-search chat. It has accepted user/trace persistence but no exact durable link between turn, attempts and assistant publication. Trace flags may lag session writes. Existing summary/prerequisite attempts and upload processing records should be reused, not wrapped in a competing universal journal.

Recommend additive stable turn and attempt/operation identities connecting accepted user, assistant and trace. A narrowly chat-specific operation record can hold schema/version, topic/conversation, turn/operation, owner instance, phase/status, input references/digests, selected files/model/settings, retry linkage and publication identity. Exact schema is provisional. Create after successful input preflight and before inference; an operation whose user never saved is not an accepted turn. Older unlinked history remains readable without forced migration. Do not duplicate full prompts, policies, CVs or source corpora.

Alternatives: infer from last user/trace (ambiguous); generic journal for every action (duplicates existing authorities); additive chat identity plus existing family records (recommended minimum). Tradeoff is compatibility/schema work for exact identity rather than guessing from text/indices. The record identifies saved facts, not RAM-only text.

## 2. Distinguish a dead owner

Affected: all process-local summary/prerequisite/upload abandonment checks and future chat reconciliation. Two tabs on one backend are supported; two backends sharing one root currently have independent active sets and can misclassify work.

Recommend one backend per canonical local learning root, enforced by an exclusive OS-held file lock over the serving lifespan. Acquire before recovery/requests, reject another live backend clearly, reconcile old records, then serve. Keep the same lock inode; file presence/PID alone is not ownership. Existing per-topic request locks continue. A process instance ID is useful diagnostic metadata, not a replacement for exclusion.

Alternatives: PID/age checks are weak; multi-worker heartbeat/lease ownership requires expiry plus fencing on all effects; single owner is the smaller current local-app fit. Research's own-child probe verified live exclusion and release after SIGKILL, not real launcher/reloader proof. Validate canonical roots, lifecycle, tests and reloader behavior. App parsing currently uses threads/parent writes; transitive converter children are not exhaustively proven. Preserve partial artifacts rather than deleting them automatically. Revisit if concurrent workers, backend hosts or remote filesystems become requirements.

## 3. Reconcile partial publications

Application writes partially committed are different from generated text that existed only in RAM.

| Process/scenario | Recommendation |
| --- | --- |
| Chat assistant saved but operation/trace stale | Find exact operation publication, preserve result and repair bookkeeping; do not append again. |
| Chat question saved with no assistant | Mark exact attempt interrupted. Show only genuinely saved partial content; do not invent lost tokens. |
| Summary saved but acknowledgement lost | Recognize saved success. Generating-only attempt becomes interrupted while prior successful summary survives. |
| Prerequisites pending/profile publication uncertain | Reuse exact attempt/assessment reread; clean only confirmed unpublished pending rows; preserve manual/answered/unrelated rows and unreadable uncertainty. |
| Upload derived artifacts incomplete | Preserve original, classify interrupted, do not infer ready state from artifact existence. In-place reparse remains separate. |
| Progress approved save/cache gap | Reuse current Markdown-source/revision-anchor/JSON-cache reconciliation; refresh before overwriting. |
| Progress unsaved generated candidate | May be lost; never silently publish it as progress. |

Live `PublishOnce` does not survive restart. Exact operation identity, authoritative read-before-publish and repeated reconciliation must prevent duplicates. Do not deduplicate by text: intentionally repeated questions are different turns. Saved incomplete output must not become complete because it looks finished. Unreadable/inconsistent data stays uncertain, not absent.

Output-preservation choices: (A) retain only existing durable outputs, smallest/least writing; (B) periodic partial snapshots, more recovery but added local I/O/retention and bounded loss; (C) stage completed validated output before publication, sometimes avoiding regeneration but adding artifact authority/reconciliation. Recommend A initially unless output salvage is required. B/C are deliberate separate gates, not implied by a checkpoint library. No preservation of the exact last displayed token or every hardware failure is promised.

## 4. Explicit retry with current admission

Affected: every new model attempt; progress save separately rechecks revision. Before inference, inspect whether exact completed output is already durable, resolve current topic/conversation and source selection, load current policy/progress/goal/proficiency/preferences, enforce CV eligibility only when enabled/required, validate source/index/map and model/settings, and preflight full fit. Retry is a fresh linked attempt through existing graphs, not stale raw-prompt replay. CV-off must still avoid CV registry/artifact reads. Changed inputs mean a new current-input attempt; historical completed results remain historical.

Chat UX: if the interrupted question is latest, Retry links a new attempt to that saved turn without appending the user question again. Exclude the failed/incomplete answer from the retry prompt's authoritative context without rewriting history. If newer turns exist, Ask again prefills the old question for explicit editing/sending at the end; do not insert into the middle or reorder history. For unlinked legacy turns, do not invent association: conservative diagnostics and selected-question Ask again remain possible. Summary/prerequisite retries are fresh current-section/CV/settings attempts; show saved completion first. Stop is terminal cancellation, never a resumable pause; only a later explicit action starts another attempt.

Use current conversation/Map/prerequisite/file surfaces, Interrupted labels and clear Retry/Ask again actions rather than a new recovery dashboard. Never run a model on startup, read or reconciliation. Progress editor autosave is excluded.

## LangGraph and architecture

Existing runtime contexts contain prompts, observers/output buffers and capabilities outside durable graph channels. A saver alone does not recover them or atomically commit JSON/profile/trace stores. Keep phase1 recovery in family records and run retries through existing graphs. Persistent step resume remains the pivot section11 contract: safe versioned state/artifact references, durable saver, scoped thread/operation identity, fresh capability/source/CV checks, terminal cancellation records, replay-safe effects, explicit resume and retention/privacy/crash tests.

A chat-operation module/store is a cohesive missing responsibility; do not replace all publishers or create a second learning-memory database. Preserve immutable user content, existing attempts, progress authority and diagnostics boundaries.

## Testable implementation gates if later approved

1. Characterize current family recovery/ambiguous saves and legacy chat ordering.
2. Workspace owner lock/lifespan: second owner, SIGKILL, canonical roots/reloader/teardown and isolated tests.
3. Additive chat identity/store: exact accepted-user/publication links, old records readable, no raw prompt/CV duplication.
4. Idempotent chat reconciliation: saved success wins, incomplete stays incomplete, unreadable remains uncertain, repeated recovery does not append.
5. Existing-family owner integration without replacing summary/prerequisite/upload/progress repair rules.
6. Current-input Retry/Ask again UX, cancellation exclusions and no duplicate accepted question.
7. Isolated actual API process crashes across admission, stream, lookup, publication/ack, profile/assessment and progress cache gaps; independent review and all required checks.
8. Optional partial/staged output preservation only if explicitly selected, with its own retention/fault tests.

Each red/WIP/implementation/repair/docs checkpoint remains small and root-owned before dependent slices. Research's18 targeted tests and OS-lock probe are existing bounded evidence, not full implementation proof. No new runtime/full build tests were run for this design. Process-crash claims do not imply power-loss durability; test stronger promises separately if requested.

## Decisions still for discussion

One backend per workspace (recommended) versus concurrent worker leases; safe recovery/retry first versus durable step resume in this increment; and existing durable output only (recommended minimum) versus new partial/staged text persistence. Those choices materially change scope and must not be silently settled. Root saves this separately from research and explains the four process/solution paths directly in chat. No application implementation occurred. Assignment policy remains ignored under `.local/verification/reports/restart-recovery/`.

## Discussion clarification — 29 October 2026

The four numbered points were explanatory responsibilities of one coherent recovery mechanism, not four independent product features. Assigning IDs, detecting dead ownership, reading/reconciling durable records and checking current inputs require ordinary code, not extra model calls. A new generation occurs only after explicit Retry when no complete saved answer satisfies that interrupted operation. Point1 records the identity before the original normal model call; point3 uses it after failure to distinguish saved completion from interruption. Processing status alone is not proof an answer is absent. Hard-kill RAM-only partial text may be lost; reopen can show the question plus an interruption notice. Unsaved editor recovery remains excluded.

User explicitly queues **general message reprocessing immediately after restart recovery**, as a separate feature. It should let a selected prior question receive a fresh answer with changed document selection even if the earlier answer completed. Active generation must stop before a replacement attempt. Existing query/history editing is not implemented; exact text-edit/branch/version behavior will need that feature's design. Existing conversation history also remains context unless explicitly changed by a later contract. Do not expand recovery Retry into arbitrary historical regeneration now.

The walkthrough describes fresh retry using current inputs, not durable LangGraph saved-step continuation. The latter remains a separate explicit scope decision from the original report; do not claim it complete after implementing only recovery/retry. Periodic token snapshots/staged output are not assumed added. No application implementation is authorized by this scheduling clarification.
