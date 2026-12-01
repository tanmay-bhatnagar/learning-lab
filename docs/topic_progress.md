# Topic progress

One editable Markdown note records what has actually been discussed in the current Topic, including explicitly expressed questions or confusion. Default and named conversations share it. It is separate from My proficiency: discussion is not mastery. No categories, agenda, inferred proficiency or automatic conversation compaction are introduced.

## Source, synchronized JSON and model input

`Learning/<topic>/progress.md` is the editable source, preserving its body verbatim. `progress.json` contains exactly `version`, `revision`, `updated_at` and `progress`. App changes become durable on explicit Save. External Markdown edits synchronize automatically on the next progress read or chat/draft request; no watcher or model is required.

Only compact `{"progress":"…"}` is supplied as protected untrusted learner context. No Markdown duplicate, timestamp, revision or conversation reference is attached. Empty notes add no block. Existing CV/proficiency context remains independently governed. Progress is not document evidence, permission or proof of mastery; current user corrections take precedence.

The content ceiling is16KiB UTF-8, not16,384 exact model tokens. JSON is the agreed contract, not a universal tokenizer optimum. If required inputs do not fit the configured model window, chat/draft refuses visibly rather than silently trimming the note.

## Explicit editing and drafting

Topic progress provides a Markdown editor, Save, Refresh and an explicit discard-and-load action for unsaved edits. Save uses the revision the candidate was based on; a concurrent change returns a conflict and keeps the candidate. Reading existing state, manual editing, synchronization and saving require zero inference.

Draft from this chat uses one explicit call to the same selected local model and shared gateway/lock. It includes the existing saved note, fresh runtime policy and the disclosed saved message range, not other conversations, PDFs or CV. The result replaces only the unsaved candidate after successful validation; Save remains separate. Stop/error retains the previous candidate. Incomplete selected answers are rejected. Input fit is checked without undisclosed history trimming. Model output is a proposal, not factual verification; review it before saving.

## Recovery and boundaries

Markdown is published first; JSON is a repairable projection. If cache writing fails, the source remains and the next read can reconcile it; the error states that Markdown may already be saved. Deleting Markdown clears cached context instead of restoring old source. Malformed JSON is visibly corrupt rather than silently empty. Original conversations/documents are not rewritten when a note changes or clears.

The existing private `.topic-progress.lock` coordinates app writers and contains a durable revision allocation log. This prevents cache deletion from reusing a stale editor revision. Restoring an older coherent Markdown/JSON pair while retaining the anchor also allocates a revision above its high-water mark: restored content cannot inherit a revision already served for different text. Allocations are fsynced before source publication; failures may burn a revision. Removing that internal anchor is outside cache-recovery guarantees. External editors need not honor the lock, so arbitrary concurrent external writes are not transactional; completed changes are detected at read/freshness boundaries.

Extra-search snapshots bind the model-relevant projection and revalidate before a later model call. Metadata-only changes do not invalidate identical context. This does not retract a request already sent. Topic isolation and CV-off no-read boundaries remain unchanged.

## API

- `GET /api/topics/{topic}/progress`: synchronize and return the exact record. Untouched topics return version1/revision0/null timestamp/empty text without creating public progress files.
- `PUT /api/topics/{topic}/progress`: `{expected_revision,progress}`. Strict revision-checked explicit save, same content unchanged,409 on stale baseline.
- `POST /api/topics/{topic}/progress/draft`: `{conversation_id,expected_revision,start_index,end_index,model,context_limit,think}`. Zero-based start inclusive/end exclusive. Returns `{revision,progress,start_index,end_index}`; no progress or chat publication. Drafting uses request-scoped LangGraph, not a checkpointer waiting for approval.

Implementation and actual verification status: [20 October checkpoints](reports/topic-progress/2026_10_20_topic_progress_implementation.md), [21 October continuation](reports/topic-progress/2026_10_21_topic_progress_implementation.md). Final verification passes922backendtests plus21subtests,260webtests, static/build gates and isolated real-model/browser save/draft/Stop/reload flows. Generated-note quality remains model-dependent; see the continuation record for scope limits.
