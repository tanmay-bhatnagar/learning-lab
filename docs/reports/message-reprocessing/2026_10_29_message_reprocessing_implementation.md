# General message reprocessing implementation — 29 October 2026

Consolidated coordinator implementation/decision record, separate from preserved [research](2026_10_29_message_reprocessing_research.md) and [design](2026_10_29_message_reprocessing_design.md). Tanmay authorized implementation of the proposed same-conversation answer versions/continuations and recommended editable question copies, with detailed discussion/refinement after implementation. Base `55e7ee6`; no new design round. Root owns shared-checkout Git and integration. Code-role workers read the entire included Code policy/role skill and acknowledged it; raw handoffs remain ignored under `.local/verification/reports/message-reprocessing/`.

## Scope and sequence

Preserve old answers and their continuations; edited copies/new documents create explicit new local-model attempts using existing LangGraph/gateway workflows. Current policy/progress/proficiency/CV permissions stay current; no compaction, automatic downstream generation, separate sidebar chat or graph-step resume. Store all durable messages but project only the selected continuation; regeneration uses its prefix before the target. Existing complete answer stays selected on failed/stopped attempt. Switching saved versions performs no inference.

Meaningful gates: pure paths/projections; versioned storage/backup and operation transitions; ordinary/reprocessing admission/API; frontend isolated editor and selectors; imports/progress consumers; idempotency/recovery/Stop repairs; independent review, full checks and isolated usage. Each red/WIP/repair/green checkpoint is committed before dependent work. No implementation-complete claim yet.

## Core representation and compatibility decision

Research established that one shared session currently feeds prompt construction and persistence. The chosen approach keeps the complete immutable ledger separately from selected model/view history, avoiding destructive truncation. Ordered message-reference paths reuse bodies and preserve unique physical turn/operation IDs; the alternative of relaxing duplicate-assistant checks would violate recovery authority. More compressed ancestry references would add traversal/cycle work without demonstrated benefit; explicit references are easier to study and validate now.

Merely adding schema_version beside a flat messages array would not force historical readers to refuse it. Coder proposed a genuine version-2 messages-object disk envelope, decoded to an internal full-ledger Session by the new Store, plus an exclusive exact-byte v1 backup before the first accepted upgrade. Root selected it: list-based older readers should fail visibly rather than treat hidden versions as ordinary context. This still requires old-reader characterization and crash tests; safe downgrade is not assumed from a version number. A backup may exist after failed publication, while the original remains authoritative. Reads and preflight refusals do not migrate anything.

Deterministic UUID identities can project legacy records without disk writes; accepted regeneration upgrades only that conversation. No legacy assistant association is guessed. Root supplied a shared HTTP contract for CAS, canonical metadata, idempotent replay, imports and progress selection; exact examples and raw assignments remain ignored, while final public contracts will be updated with implemented behavior.

## Initial evidence and unresolved validation

Coder's first pure-path tests are red because chat_paths does not exist. Root is settling the Message-based transition interface before committing that regression. Frontend and import/progress workers performed read-only seam checks and confirmed the need for stable canonical IDs, action-local drafts, full-ledger import validation, reference attachment and captured-path range checks. No new external research is needed at this gate: the completed research/design and inspected local callers provide evidence. New schema, migration, publication/recovery and UI behavior remain unverified until their respective gates.
