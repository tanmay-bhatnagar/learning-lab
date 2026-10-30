# Message regeneration study path

Regenerating a saved question makes a fresh local-model request using the conversation before that question and current learning context. It preserves the original answer and its later discussion. Each answer version selects its own continuation inside the same conversation; it does not create a sidebar chat. The [API contract](API.md#general-message-regeneration-and-saved-continuations) describes the wire/storage formats. The [dated decision record](reports/message-reprocessing/2026_10_29_message_reprocessing_implementation.md) records checkpoint evidence and remaining validation.

## Read the pure decisions first

1. [`chat_paths.py`](../services/api/lab/chat_paths.py) separates all saved message bodies from ordered path references. `prefix_before` builds a regeneration prefix; `start_candidate` preserves the previous selection; `publish_candidate` selects only a complete result. `active_messages` is the display/ordinary-chat projection. The functions copy caller-owned data and perform no model or filesystem effects.
2. [`chat_reprocessing.py`](../services/api/lab/chat_reprocessing.py) validates the target and stale-selection token, fingerprints an explicit action, accepts a new physical question and builds canonical visible/version metadata. Request identity prevents accidental duplicate inference; it does not make deliberately generating another version free.
3. [`chat_operations.py`](../services/api/lab/chat_operations.py) remains the authority for one accepted operation and at most one linked assistant. Regeneration adds origin/path identity rather than relaxing that uniqueness rule.

For example, the stored ledger may contain `Q1,A1,Q2,A2,Q1edited,A1new`. The original path references the first four records. The replacement path references only `Q1edited,A1new`. Neither path copies the other answer's content. Regenerating Q2 instead would share references to Q1/A1 as its prefix. New follow-ups append only to the selected path.

## Follow the effects through existing workflows

[`workflows/chat.py`](../services/api/lab/workflows/chat.py) keeps the full session for acceptance/publication and a distinct `prompt_history` for the model. Regeneration resolves that history before the existing retrieval, prompt-fit and acceptance stages. Ordinary and optional answer-or-search execution still use the existing request-scoped LangGraph workflows and local model gateway. There is no second model service or graph-step resume.

[`web/chat.py`](../services/api/lab/web/chat.py) adapts validated requests to those workflows, translates exact accepted replay to JSON, and exposes no-inference path selection. Selection/revision guards make stale tabs fail visibly. The browser must refresh and ask for a new explicit action; it must not retry inference automatically.

[`session_format.py`](../services/api/lab/session_format.py) encodes a real messages-object envelope so historical flat-list readers fail visibly. [`storage.py`](../services/api/lab/storage.py) preserves exact legacy bytes with exclusive backups before the first accepted upgrade. Hash-identified snapshots allow retry after a failed publication and later ordinary legacy edits without replacing the original backup. Reads and rejected preflight do not migrate a conversation.

## Trace consumers and recovery

Summary/prerequisite imports validate identity against the complete ledger, then attach a reference to the selected path. Progress drafting resolves a contiguous selected range using path, revision and exact message IDs; it never combines mutually exclusive answers. Current approved progress, proficiency and conversation preferences are not rewound by selecting an old answer. Regeneration therefore means an earlier chat prefix with today's approved learning context, not exact historical replay.

[`chat_recovery.py`](../services/api/lab/chat_recovery.py) reconciles saved operation facts across the full ledger without model calls. An interrupted candidate stays inspectable without replacing the original selection. Successful publication and selection are saved together. RAM-only partial tokens can still be lost after a hard kill; no periodic token snapshot or automatic restart is introduced.

## Verification entry points

- Pure transitions: `test_chat_paths.py`, `test_chat_reprocessing.py`, `test_chat_operations_paths.py`.
- Storage and failure injection: `test_session_paths_storage.py`.
- Existing-workflow admission: `test_workflow_chat_reprocessing.py`.
- Public HTTP and optional extra search: `test_chat_reprocessing_api.py`.
- Reconciliation and explicit new attempts: `test_reprocessing_recovery.py`.

These tests use isolated synthetic roots. Process/browser/provider evidence and its limits are recorded separately in the dated implementation note; passing unit tests alone is not complete runtime proof.

## Follow the browser boundary

[`state/messageReprocessing.ts`](../apps/web/src/state/messageReprocessing.ts) owns pure eligibility and candidate preview folding. [`useMessageReprocessing`](../apps/web/src/hooks/useMessageReprocessing.ts) owns the explicit request UUID, abortable stream and canonical settlement; it keeps candidate tokens separate from the selected saved history. [`useTopicSession`](../apps/web/src/hooks/useTopicSession.ts) owns guarded path selection and canonical history adoption. The editor has its own question/files and starts extra search off, independent of the ordinary composer. Components render saved alternatives and a separate candidate panel; choosing a saved version does not dispatch inference.

Mounted Stop waits for canonical reconciliation. Disposed or obsolete scopes do not start a new history request. Import hooks await validated history adoption before releasing shared activity. Progress hooks compare a captured range against the current path/revision and reject stale input before acquiring activity. These request/provenance IDs are application bookkeeping, not additional model history.
