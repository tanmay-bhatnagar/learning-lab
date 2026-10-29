# General message reprocessing research — 29 October 2026

Separate completed coordinator record of the configured research agent (Sol High), which acknowledged the complete Code policy and research skill. Research examined application source at `df3e9da`; subsequent coordinator edits are documentation only. This replaces the preliminary content committed at `1e05e83`, whose checkpoint remains in Git history. The user authorized research/design and discussion, not application implementation. Raw assignment context remains ignored under `.local/verification/reports/message-reprocessing/`; experiment/test evidence was returned in the agent's tool output, not an invented saved log.

## Outcome and established scope

Generation/retrieval reuse is straightforward. The consequential choices are where the new answer belongs and what the subsequent conversation means. Current history and recovery deliberately support one accepted user and one assistant result per operation; selecting answer versions requires an explicit contract, not relaxed duplicate checks.

Established: explicitly reprocess any earlier ordinary question, whether completed, failed, stopped or interrupted; change its documents; stop active generation before another attempt; use the existing local gateway/LangGraph and current admission protections. No automatic inference/retry, token continuation, compaction, separate side chat or durable saved-step checkpoint resume. Every intentional generation is a new attempt, including when its predecessor completed.

Unsettled: question editing; append-at-end versus answer alternatives; which answer later messages depend on; downstream history behavior; and historical versus current chat/context semantics. The earlier latest-only Retry/Ask-again proposal is not binding. See the finalized [recovery design, point 4](../restart-recovery/2026_10_23_restart_recovery_design.md).

## Verified repository evidence

| Concern | Evidence and consequence |
| --- | --- |
| Storage | [Store session/save](../../../services/api/lab/storage.py:241) persists a flat messages array in default/named conversation files. No message tree or answer-version store exists. |
| Identity | [Chat operations](../../../services/api/lab/chat_operations.py:14) validates unique turn IDs and one assistant per operation; [acceptance](../../../services/api/lab/chat_operations.py:103) rejects a reused turn ID. Same-turn alternatives need deliberate compatibility work. |
| Publication | [publish_operation](../../../services/api/lab/chat_operations.py:139) atomically appends the linked assistant and updates its accepted user's status. Do not bypass this authority. |
| Recovery | [Exact chat reconciliation](../../../services/api/lab/chat_recovery.py:12) inspects all linked operations, preserves saved facts and never guesses legacy associations. A new layout must remain understandable to it. |
| History | [history_messages](../../../services/api/lab/chat_session.py:22) forwards saved role/content and thinking, including the selected question's old answer and later discussion. |
| Admission/persistence coupling | [Prompt construction](../../../services/api/lab/workflows/chat.py:403) and [acceptance](../../../services/api/lab/workflows/chat.py:464) share artifacts.session, later passed to publication. Truncating that object to an earlier prefix could erase later saved messages. Introduce a separate pure prompt-history projection and retain the full publication session. |
| Current app context | [Prompt context](../../../services/api/lab/chat_prompt.py:80) loads current progress/profile separately. These can reflect learning after the selected question; this is not exact historical replay. |
| Documents | The accepted user stores file_ids; [conversation selection](../../../apps/web/src/hooks/useTopicSession.ts:50) is remembered in local storage. Changing selected PDFs affects fresh retrieval, not deletion of old document-derived history. |
| UI identity | [Optimistic stream state](../../../apps/web/src/state/chatStream.ts:3) lacks durable IDs; saved schemas accept IDs, but done events do not deliver them. Canonical refresh or additive identity delivery is needed for stable actions on newly generated messages. |
| UI actions | [MessageList](../../../apps/web/src/components/MessageList.tsx:10) has no reprocess callback and uses array-index keys. Versions/targeted streams need stable identities and pure view transitions. |
| Stop | [useChat.stop](../../../apps/web/src/hooks/useChat.ts:52) aborts/awaits local stream settlement; this alone does not prove backend shielded finalization released the topic lease. |
| Concurrency | [Chat routes](../../../services/api/lab/web/chat.py:66) and [topic leases](../../../services/api/lab/web/locks.py:38) reject busy work; a distinct shared model lock serializes inference. Respect these gates instead of automatic busy retries. |

## Choice 1: result placement

### A — Append a labeled new turn at the end

Keep original records untouched; accept a new turn/operation with a validated origin link. Example: Q1/A1 with Paper A, then Q2/A2; later a labeled reprocessed Q1 with Paper B and a new answer.

This is the smallest fit with current append-only history and recovery. Failure or Stop cannot destroy the old answer, and old numeric indices stay stable. Costs: it duplicates the question on screen and represents revisiting it now, not alternatives beneath the original question. Subsequent ordinary chat sees both answers and the original continuation unless a separate projection is specified.

Research recommends this only if the intended experience is **revisit this question now**. It is insufficient for an expected ChatGPT-style in-place answer-alternatives experience.

### B — Alternatives for one logical question

One logical question with multiple operation/answer versions and a selected version for future context. It supports comparison without replacing the old answer. Costs: new stored-format/compatibility rules; current uniqueness and recovery transitions must evolve; edited question text also becomes a version. Its largest unresolved dependency is the downstream conversation.

Research recommends this if the intended experience is regeneration beneath the original message. Simply allowing duplicate assistants and changing the renderer is unsafe.

### C — Fork from the selected question

Preserve the old continuation and form a new one from the selected point. Causal history stays coherent, and later messages from the old answer cannot contaminate the new request. Costs: a new conversation/fork surface exceeds the no-side-chat expectation unless approved; raw copying also breaks conversation-bound import/trace identities. Branches **inside the same conversation** avoid a separate chat but still require a real path model.

Do not choose a separate-conversation fork by default. Destructively overwriting the old answer while leaving all later messages apparently unchanged is not recommended: later replies never saw that new answer.

## Choice 2: what reaches the model

Example: Q1 asks which method is better; A1 from Paper A says X; Q2 asks why X is better; A2 explains it. Reprocessing Q1 against Paper B through current history_messages would expose A1, Q2, A2 and old thinking before asking Q1 again.

For genuine earlier-context regeneration, research recommends:

`current governing policy/current app context + conversation prefix strictly before selected question + newly selected evidence + selected question once`

Exclude the old answer, old thinking, subsequent messages, subsequent imports and hidden alternatives. Then run the existing full context/retained-citation budgeting. Keep full persistence session distinct from projected model history.

Changing documents does not erase knowledge: the retained prefix may mention a removed PDF, and current progress/proficiency may reflect later learning. Say **newly retrieved evidence uses these documents**, not **the model can see only these documents**. An optional per-action no-earlier-chat choice could be useful if requested, but it still does not exclude current progress/profile unless separately designed. Avoid silently expanding to many context modes.

If the intended action is instead asking again at the end with everything learned since, full current history is credible; label that behavior distinctly rather than claiming earlier-context regeneration. The designer/user owns this decision.

## Choice 3: subsequent messages

For alternatives, credible rules are:

1. Comparison-only alternate answer; old continuation stays associated with its original answer. Future continuation still needs an explicit selection.
2. Selecting a new earlier answer starts a new active path; the old continuation stays available on its original path. Coherent long-term behavior, with branching semantics even in one conversation.
3. Keep all later messages after swapping an answer. Smaller UI, but misleading for pronouns, corrections and follow-ups; not recommended silently.

No automatic downstream regeneration: it would add unexpected model calls and replace multiple answers. Prompt instructions cannot solve an application history-selection problem. For append-at-end, the old continuation remains historical and the fresh answer is the newest event; its initial prompt can use the earlier prefix while later normal chat follows the chronological timeline.

## Choice 4: editing, settings and document defaults

No sent-question edit endpoint exists. The narrowest scope is unchanged question plus editable documents; an editable copy is useful but must preserve the original and record its relationship. Settle this explicitly rather than silently adding editing.

Initialize proposed files from the selected question's saved files when available, show unavailable/deleted/not-ready files and require a valid proposed selection. Do not silently substitute the normal composer's current selection or drop unavailable inputs. Current model/think/context and profile preferences are credible defaults with clear disclosure: the new answer is generated today, not from a historical settings snapshot.

An action-local draft can preserve the normal unsent composer text and current file selection. No fresh model is spawned; the same selected local gateway is called with the newly constructed request.

## Target eligibility and legacy history

Generated context imports use role=user but are not learner questions: [summary imports](../../../services/api/lab/summary_import.py:104) and [prerequisite imports](../../../services/api/lab/prerequisite_import.py:112). Exclude them from targets. A role-only selector is insufficient.

Avoid bulk migration of all old chats. Options: a guarded selected legacy index with expected content/prefix digest, verified under the topic lease; or assigning stable identity to the explicitly selected legacy question when the chosen version format requires it. The designer must specify that mutation and test it. Never infer legacy answer association using question text or timestamps. Digests are stale-selection guards, not identity/authorization or semantic proof.

## Explicit new attempt versus duplicate delivery

Every deliberate generation needs a new identity. Double-clicks/network resends of the same accepted action must not become a second deliberate generation. Existing same-tab activity guards are not a general request-idempotency contract: [admission](../../../services/api/lab/workflows/chat.py:624) creates a fresh trace UUID on each accepted POST.

Recommended narrow behavior: one action/request ID plus validated target/payload fingerprint; reject same ID with different inputs; repeated accepted delivery resolves that exact operation; running returns a truthful busy state, completed exposes its result, stopped/incomplete never restarts from an automatic resend. A later explicit generation gets a new ID. Keep acceptance/link atomic in the session, not a competing generic journal.

Preserve fit rejection before acceptance, original answer on failure/Stop, only the new request's retained citations, exact ambiguous-save reconciliation, and no model calls on reopen/recovery. Do not silently reuse old citations as evidence for the new answer.

## Stop and stale selection

Smallest robust sequence: disable generation during active work; user stops it (or explicitly chooses stop-and-prepare); await local settlement; reload canonical history through the topic-locked read; revalidate the target/files; allow the explicit fresh Generate action. Preserve 409 busy outcomes and the user's draft instead of automatically retrying inference.

Another tab's request cannot be stopped with this tab's AbortController. There is no generic operation-targeted cancel endpoint today. Initially require stopping in the owning tab unless a separate cancellation contract is deliberately designed. Canonical read/lease confirmation matters; optimistic local idle is not server-idle proof.

## Dependent consumers and architecture

[Progress range planning](../../../services/api/lab/topic_progress_draft.py:21) and its [browser mirror](../../../apps/web/src/state/topicProgress.ts:49) use flat indices/adjacency and reject unfinished turns. [Draft preflight](../../../services/api/lab/workflows/topic_progress.py:76) rechecks selected text. Append-only turns preserve indices; versions/branches require the same displayed active projection, a stable selection and stale-revision rejection. Otherwise progress could mix mutually exclusive answers. Do not automatically rewrite approved progress or My proficiency when changing an answer.

Forks must deliberately handle imports: [summary IDs](../../../services/api/lab/summary_import.py:59), [prerequisite validation](../../../services/api/lab/prerequisite_import.py:48) and trace scope bind to the destination conversation. Raw copies are not a fork implementation.

Proposed cohesive seams: pure chat_reprocessing target/history planning; authoritative chat_operations transitions; compatible chat_recovery; existing chat admission/execution/publication rather than a cloned chat engine; thin API; pure browser eligibility/action/stream transitions; effect hook; render-only message actions. Preserve functional boundaries and no test-only production paths.

## LangGraph evidence

Installed lock pins langgraph 1.2.16 and langgraph-checkpoint 4.3.0. Current [invocation](../../../services/api/lab/workflows/runtime.py:18) uses fresh request context/recursion limits without checkpoint/thread configuration. Reuse it for the new explicit request.

Official [time travel](https://docs.langchain.com/oss/python/langgraph/use-time-travel) and [persistence](https://docs.langchain.com/oss/python/langgraph/persistence) describe replay/fork from saved checkpoints and reexecution of later nodes. Selecting an application transcript question is not that capability. Do not add a saver merely for this feature or claim durable saved-step resume. The existing graph/domain separation is useful; exact new state and branch projection still need design.

## Proposed implementation gates after discussion

1. Characterize chosen identity/history/import/progress contracts and document stored-format compatibility.
2. Pure eligibility/target projection: exact earlier prefix, exclude imports and old answer/thinking/downstream messages, preserve immutable full session.
3. Additive identity/origin/idempotency persistence with legacy/corrupt handling and atomic acceptance/publication.
4. Integrate existing admission, fresh current sources/policy/profile/progress/settings and fit refusal; cover both ordinary and extra-search execution.
5. Verify new citations, old-result survival, duplicate delivery, Stop, ambiguous save and crash recovery.
6. UI action placement/defaults, isolated action draft, stable targets, canonical refresh and result selection.
7. Align displayed history, imports and progress draft selection with the chosen active projection.
8. Isolated end-to-end earlier/latest, completed/interrupted/failed, legacy, missing/new/no documents, follow-ups, duplicates, Stop/reload/crash.

Each meaningful red/implementation/repair/docs checkpoint needs its own small local commit; these gates are not a fixed final commit count. They remain proposals, not an approved implementation plan.

## Executed verification and remaining decisions

Research ran `PYTHONPATH=services/api .venv/bin/python -m pytest services/api/tests/test_chat_operations.py services/api/tests/test_chat_recovery.py services/api/tests/test_workflow_chat_admission.py services/api/tests/test_topic_progress_draft.py -q`: **59 passed**, one existing Starlette warning. A synthetic pure experiment verified old answer/thinking/later-answer inclusion, duplicate turn rejection, duplicate assistant rejection and unchanged input session. No app/model/browser/process-crash/full-suite/build work occurred or is claimed in this investigation.

Designer next, based on this completed record. Prioritized discussion: (1) append a labeled new answer or alternatives under the original question; (2) preserve/select which downstream continuation; (3) allow question editing; (4) earlier-prefix versus optional no-chat context and disclosure of current progress/profile. The coordinator must explain these with examples in chat before treating recommendations as user decisions.
