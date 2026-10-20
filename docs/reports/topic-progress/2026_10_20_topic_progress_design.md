# Topic progress design — 20 October 2026

## Approved simplified design — 20 October 2026

This section supersedes the earlier proposal below. Implementation is authorized after the user's explicit simplification. One Topic progress note records only things discussed and user-expressed confusion. No structured categories, basis labels, next steps, inferred mastery, progress-entry IDs, automatic proficiency changes or conversation compaction.

- `progress.md` is user-editable authoritative Markdown, preserving the body verbatim.
- `progress.json` is synchronized automatically with exactly `version:1`, monotonic `revision`, `updated_at` and `progress` string.
- Only compact `{"progress":"…"}` is added to topic chat. Bookkeeping and a separate Markdown attachment are excluded. Empty progress adds no block.
- All Default/named ordinary/extra-search chat paths load the latest topic note. Extra-search snapshots include its projection digest and revalidate before later inference. It does not become indexed evidence or alter CV/proficiency access.
- Editing via the app is saved explicitly. External Markdown edits reconcile on the next progress read, chat or draft request. No background watcher or additional model call for synchronization.

### API, storage and workflow

`GET /api/topics/{topic}/progress` returns the exact record, synchronizing changed Markdown under a cross-process lock. Missing both files returns version1/revision0/null timestamp/empty progress without creating progress files. Missing Markdown clears cached progress rather than resurrecting old source. Malformed cache JSON is visibly corrupt. Non-UTF-8, unsafe paths and oversized source fail visibly.

`PUT /api/topics/{topic}/progress` accepts `{expected_revision,progress}` and returns the record. Reconcile external source first; stale revision returns409 and preserves the editor's draft. Same text is unchanged without a revision increment. Save Markdown atomically first, then JSON cache; cache failure is explicit and recoverable from the surviving source on the next read. Directly editing JSON is unsupported. Arbitrary external editors are not transactional participants; do not claim lock protection for their writes.

`POST /api/topics/{topic}/progress/draft` accepts `{conversation_id,expected_revision,start_index,end_index,model,context_limit,think}`. Range is zero-based start-inclusive/end-exclusive saved history positions. Show a human-readable range in the editor; reject invalid ranges and incomplete selected assistant messages. Include only selected conversation text, existing progress and fresh runtime policy, not PDFs/CV/other conversations. One same-local-gateway call uses the shared model lock, buffers bounded output, requires completed provider output and validates `{progress:string}`. A per-app compiled request-scoped LangGraph owns plan/preflight/generate/validate stages and uses the existing sole invocation boundary. Drafting never writes progress or conversation messages. Return candidate plus base revision and actual range. Client Save is a separate explicit operation; no paused graph/checkpointer.

One frontend Topic progress surface provides an editable Markdown textarea, Save, Refresh, Draft from this chat and Stop. Show shared-topic scope and selected message range. Generated text changes only the unsaved editor candidate after success. Errors/Stop preserve the original candidate. Revision conflicts preserve the draft and require explicit reload/reconciliation. Topic changes/unmount abort requests and stale responses cannot populate another topic. Existing activity union/guards gain savingProgress and generatingProgress.

Limit content to16 KiB UTF-8 as a storage safety ceiling; do not claim exact tokens. A smaller model window may refuse chat/draft preflight before user-save/inference. No hidden truncation, ranking, agenda, automatic summarization or memory omission. Draft prompt asks for discussed content only, preserves approved existing notes unless explicitly corrected, and avoids certifying mastery. Semantic accuracy remains a model-quality validation question.

### Testable checkpoints and ownership

Root coordinates Git, docs and integration. Coder owns backend; coder2 owns frontend; reviewer inspects independently; tester performs isolated usage. All read the complete mandatory policy. Small reproduction/implementation/repair commits precede dependent slices, even when red.

1. Pure record/projection and Markdown-source store: CAS, external sync/deletion, corruption, byte limits, safe paths and partial-cache writes.
2. Topic read/save API with locks, domain errors and no model calls.
3. Frontend validated API/hooks then editor integration, dirty-state/conflict/abort tests.
4. Ordinary and extra-search protected context/freshness with exact no-metadata/no-Markdown/no-cross-topic assertions.
5. One-call draft LangGraph with range/policy/fit, provider failure/close, Stop and no-auto-save tests.
6. Independent audit/repairs, complete checks and real isolated end-to-end usage. Model draft quality is assessed separately from shape/schema success.

The original separate design below is preserved to show the decision change; it is not a competing contract. Current implementation decisions and checkpoint evidence are recorded in a separate dated implementation note.

## Original design — superseded where inconsistent

## Superseded after user discussion — 20 October 2026

**Shelved; not an R1 implementation requirement.** Tanmay confirmed existing saved chat history, document context and explicit conversational directions are sufficient. No separate progress files, editor, draft workflow or injected progress context will be implemented. Do not infer what the user wants to discuss next; any future retrospective note must cover only matters already discussed. Earlier feedback also rejected `basis` fields and required user-editable Markdown to update JSON automatically if the feature were ever revived. Those corrections supersede the generated-only Markdown and fixed-category proposals below, but do not authorize a replacement feature. Preserve the earlier proposal as design history. No new research was needed: this is a product-scope decision based on explicit user feedback. Reopen only on a new user request with a demonstrated need beyond existing history and document context.

## Earlier proposal, retained as history

Separate design record, synthesized by the coordinator from the read-only design agent (configured design role, Sol Medium). The designer read the completed [separate research](2026_10_20_topic_progress_research.md) at checkpoint `852860e` before finalizing. Both agents acknowledged the full engineering/exploration policy. No implementation, runtime experiments, model calls, installations or personal-topic access occurred. These are proposals for discussion, not an approved build plan. The main chat must explain the product behavior and tradeoffs in full.

## Agreed requirements versus proposed defaults

Agreed: use the current Topic folder, sharing approved progress across its Default and named conversations; explicit saves/approval, optional model suggestions; authoritative JSON plus a generated human-readable Markdown file; model receives only a compact JSON projection, excluding timestamps, conversation references and operational metadata. No grades, inferred mastery, automatic My proficiency changes or conversation compaction.

Proposed: one **Topic progress** editor with Covered, Still unclear and Next groups, optionally current focus. Manual edits/additions/removals/save need zero inference. **Draft from this chat** requests one generation through the same selected local gateway/shared lock, produces an editable candidate, and does not save it. Explicit **Save** authorizes the displayed candidate without a second confirmation. A casual chat “yes” is not a write contract; supporting approval of a concrete pending draft through chat later would require an app-owned draft identity and base revision.

## Learner-facing flow and generation scope

Open Topic progress → edit manually or request a draft → inspect the disclosed conversation/message range → generate only if requested → review proposed additions/edits/removals → Save → subsequent topic chats use the saved record. Draft from a displayed recent completed range of the current conversation, with a way to change/expand it. Include current approved progress and fresh runtime policy; do not silently scan all conversations, PDFs, CV or other topics. If input does not fit, choose a smaller range explicitly, never claim unseen messages were inspected. Exclude active/incomplete assistant output by default. Original histories remain unchanged.

Draft generation costs one explicit model call. Reading, rendering Markdown, editing, saving, and attaching progress to future requests add zero model calls. The proposed replacement must preserve existing approved entries unless changes/removals are explicitly shown for review; omitted mentions in the selected range are not permission to erase notes. JSON validity does not prove factual quality. First model experiments must test uncertainty, discussion-versus-mastery language, and preservation of existing notes.

## Representations

Store `progress.json` and generated `progress.md` directly inside the existing topic folder. Stored JSON needs schema version, record revision, entry IDs, timestamps, content, qualifications and provenance. Current chats have no stable message IDs: use conversation identity plus message range/indices and content digest, not an unapproved session migration.

Illustrative stored entry:

```json
{"id":"entry-a","kind":"covered","text":"Discussed how the gradient determines an update direction.","basis":"discussion","provenance":{"conversation_id":"default","message_range":[8,11],"content_sha256":"..."}}
```

Illustrative model projection:

```json
{"covered":[{"text":"Discussed how the gradient determines an update direction.","basis":"discussion"}],"unclear":[{"text":"Why a large learning rate can make updates unstable.","basis":"user_report"}],"next":["Compare stable and unstable updates."]}
```

These examples are illustrative, not settled schemas. A pure allowlisted projector keeps relevant content, uncertainty and claim basis, omits empty fields and storage metadata, and serializes valid compact JSON. Never append Markdown, both copies, the source conversations, or an arbitrary substring of JSON. Possible basis distinctions are user report, discussion, reported source claim and model interpretation. User approval means retain a note, not certify its truth. Avoid boilerplate qualifications on every entry when a single context label suffices; retain entry-specific uncertainty when meaningful.

Progress is explicitly labeled untrusted learner context: not source evidence, policy, permission or proof of mastery. Current direct user corrections and current evidence take precedence over stale notes. Source claims are not independently verified because a draft saw conversation text. Validate any proposed references against the actual supplied provenance without claiming semantic entailment.

## Bounds and context behavior

Include the entire small accepted projection on each applicable topic-chat request. Unlimited growth eventually consumes context. Silent relevance selection can omit important uncertainty; automatic rewriting introduces unapproved semantic compression and recurring inference. Prefer a user-curated bounded current record, with field/count and total projected-byte limits validated before save. Keep an oversize candidate editable; ask the user to shorten it rather than silently remove entries or qualifications.

Designer offered **2 KiB of exact compact JSON** as an initial experimental candidate, not a measured or user-approved capacity. Coordinator agrees on a bound but leaves its exact value open until synthetic examples and real prompt budgets are measured. Bytes are not exact model tokens, and JSON is the chosen format, not proven universally cheapest. Removing metadata/whitespace provides deterministic byte reduction without pretending to compare tokenizer efficiency.

Protect progress during chat planning alongside existing required context. If the whole request cannot fit, visibly refuse before saving the turn or calling the model. Initial recommendation: explain choices to shorten progress, reduce other selected material, or increase supported context. Do not silently omit progress. An explicit send-without-progress retry remains a later discussion option, not an agreed new toggle.

## Persistence, conflict and Markdown semantics

Use existing per-topic admission/lease behavior plus a cross-process file lock and expected-revision compare-and-save. Two conversations may edit one record; the frontend activity guard alone is insufficient. A stale draft/save returns a conflict, keeps the unsaved candidate, and shows the current saved version for explicit reconciliation. No automatic concept-name matching or model merge. An identical validated-content retry may return unchanged rather than incrementing revision; define/test this deliberately.

Prepare both representations, validate, atomically replace JSON as the commit point, then atomically refresh Markdown. The pair is not transactional. If Markdown fails, return the actual saved revision with “Progress saved; readable copy could not be refreshed.” Do not roll back JSON or ambiguously report complete failure. Markdown carries a generated-file notice and source revision/digest; missing, stale or externally changed copies can be repaired deterministically with no model. The app edits/reads JSON, never treats Markdown as another authority, and warns that regeneration overwrites direct Markdown edits.

Missing JSON means no approved progress; reads of untouched topics do not create files. Corrupt or unsupported JSON is a visible error, not empty memory and not a fallback to Markdown. Removing an entry changes future progress projection; it does not erase old conversations or guarantee forgetting everywhere. No automatic global proficiency mutation occurs.

## Chat and workflow contracts

Propose a dedicated `topic_progress_json` input and pure projector rather than overloading learner proficiency. Cover both conversation routes, ordinary generation, extra-search structured decision, final answer and invalid-action fallback. Capture the projection once per request and bind its digest into extra-search snapshots/revalidation before later inference. Hash model-relevant content: a content/qualification change invalidates later dispatch; an unchanged projection with timestamp/provenance-only edits need not. Detect absent/present/empty transitions. Revalidation cannot retract a prompt already dispatched or promise cross-store atomicity.

Do not add progress to embedding inputs, keyword queries or paper citations automatically. Retrieval stays selected-document scoped. CV-off must still avoid shared-registry/artifact reads, and progress never expands topic access.

Proposed ownership:

| Module | Responsibility |
| --- | --- |
| `lab/topic_progress.py` | Typed schema, immutable transitions, compact projection/digest, deterministic Markdown |
| `lab/topic_progress_store.py` | Topic paths, strict reads, lock/CAS publication, derivative repair |
| `lab/web/topic_progress.py` | Read/save/repair HTTP adapters |
| `lab/workflows/topic_progress.py` | Optional request-scoped draft admission, bounded generation and validation |
| Existing prompt/chat/snapshot modules | Fresh capture, protected budget and later-call revalidation |
| Frontend API/hook/state/component | Single editor, unsaved candidate, conflict/repair/action presentation |

Draft graph: resolve explicit range → read current progress/policy → plan/preflight → one buffered generation → validate → return candidate. Save is an independent ordinary app request after review. Durable records do not require a checkpointer or a paused graph awaiting approval. Topic changes/unmount abort draft requests; late responses cannot overwrite another topic's editor. Save retries remain bound to the original topic/revision.

## Small testable implementation gates, if later approved

1. Pure schema/projection/Markdown and immutable transforms, exact-output/qualification/size tests.
2. Store: legacy absence, strict corruption, CAS, two independent writers, JSON/Markdown faults and repair.
3. Manual API/editor: add/edit/remove, zero-call save, reload, draft preservation/conflicts.
4. Ordinary chat: both routes, protected JSON, no operational metadata/Markdown/cross-topic leakage, pre-save overflow.
5. Extra search: decision/final/fallback plans, meaningful versus metadata-only freshness, unchanged retrieval scope.
6. Explicit model draft: visible completed range, same gateway/model, one call, Stop, invalid output, no autonomous save.
7. Independent review and isolated end-to-end usage: two conversations sharing a topic, another excluded, concurrent edits, repair/corruption, growth, restart/reload and original-history preservation.

Gates are not an exact commit count: each reproduction, implementation slice and repair still receives a small root-owned checkpoint commit, including red/WIP states. Existing application tests/build/actual usage remain required during implementation; none are claimed as run for this design.

## Discussion status and conditions for change

Open: exact editor grouping and capacity, initial message-range selection, and whether later identified chat approval or explicit memory omission is useful. Coordinator recommends settling the simple explicit Save flow first. A larger archive, automatic relevance selection, cross-topic memory or conversational write capability would require separate authority/retention contracts. Runtime draft quality, exact context budget and complete UX remain unverified. The durable research and this design are separate records; source agent responses are synthesized here with attribution. The mandatory policy assignment remains ignored under `.local/verification/reports/topic-progress/assignment-policy.md`.
