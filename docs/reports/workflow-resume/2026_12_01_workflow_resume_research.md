# Workflow resume — research findings

**Deferred by Tanmay on1December2026.** Preserved for future reference; no implementation/retry allowance was approved. See the [final scope decision](2026_12_01_workflow_resume_discussion.md#final-scope-decision--deferred-1-december-2026).

Date: 1 December 2026. Baseline: `e8c1902`, clean at start. **Planning only.** Separate research record, preserving research-agent findings and coordinator supplementation. Research ran as configured Sol High and acknowledged full root/skill policy. The agent hit a usage limit before returning a final report; its complete independent report/review is outstanding. This is a coordinator-completed record of findings actually delivered, not an invented final agent report.

## Question and existing behavior

What completed work can Learning Lab reuse after an interrupted backend, without repeating inference, changing context or duplicating a saved answer?

Existing [saved-state recovery](../../restart_recovery.md) recognizes accepted questions, saved complete/incomplete answers, exact operation links and uncertain diagnostics; it never invokes a model on read/startup. [Regeneration](../../message_reprocessing.md) already creates fresh attempts with selected context and saved alternatives. Neither resumes an execution cursor.

The current [graph runtime](../../../services/api/lab/workflows/runtime.py) invokes request-scoped graphs without a saver. Routing state is separate from mutable runtime context. [Chat](../../../services/api/lab/workflows/chat.py) and [evidence execution](../../../services/api/lab/workflows/chat_evidence.py) hold prompts/results/observers in runtime objects. Merely adding a saver would not preserve those artifacts. Published history remains owned by [operation transitions](../../../services/api/lab/chat_operations.py), [publication](../../../services/api/lab/workflows/chat_publication.py) and [recovery](../../../services/api/lab/chat_recovery.py).

Research confirmed another boundary: browser Stop, unmount and topic switching abort the stream; transport close and app shutdown enter the same cancellation/publication path. A saver cannot infer whether the human deliberately stopped. Relevant paths: [useChat](../../../apps/web/src/hooks/useChat.ts), [stream handle](../../../services/api/lab/workflows/chat_stream.py), [runtime](../../../services/api/lab/workflows/runtime.py). Current finalized incomplete assistants cannot simply be appended again or overwritten: the operation model links one assistant per operation.

## Executed installed-library probes

Research saved the executable script and results under ignored:

- `.local/verification/reports/workflow-resume/2026_12_01_checkpoint_probes.py`
- `.local/verification/reports/workflow-resume/2026_12_01_checkpoint_probes.json`

Invocation: `PYTHONPATH=services/api .venv/bin/python .local/verification/reports/workflow-resume/2026_12_01_checkpoint_probes.py`.

| Probe | Actual result | Implication |
| --- | --- | --- |
| Runtime-context-only output | Checkpoint saved `stage:produced`; resumed consumer had no runtime artifact. Producer ran once, consumer twice. | Saver-only wiring loses data needed by later stages. |
| State artifact reference | Producer ran once; resumed consumer found a synthetic separately stored result. | State can hold small references if outputs have their own durable authority. This probe's artifact map was memory, not disk. |
| Effect before node failure, `durability:sync` | Synthetic effect executed twice after retry. | Synchronous checkpoints do not atomically commit an external effect with node completion. |
| Successful parallel sibling | Left ran once, failed right ran twice. | Pending successful writes can avoid recomputation. Current chat is finite/sequential; this is framework evidence, not a new parallelism requirement. |
| Completed task before interrupt | Node ran twice, completed task once; thread deletion returned empty state. | Saved task results can survive node reentry; this does not close effect-to-task-save gaps. |

All five probes used installed `InMemorySaver`, synthetic effects, tracing disabled and `JsonPlusSerializer(pickle_fallback=False, allowed_json_modules=[], allowed_msgpack_modules=[])`. **No process restart, disk saver, power loss, SQLite integration or actual inference was tested.** The coordinator inspected the saved script/results and independently checked installed package metadata.

## Framework and dependency evidence

Installed: LangGraph1.2.16, checkpoint4.3.0, prebuilt1.1.1, langchain-core1.6.12. SQLite saver and aiosqlite are absent. No dependency was installed or upgraded.

Coordinator refreshed primary docs on1December: [checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers), [fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance), [interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts). An error continuation uses latest saved state with `ainvoke(None, config)`; human interrupts instead consume `Command(resume=...)`. They are distinct mechanisms. A durable saver is necessary for restart; an in-memory saver cannot establish it. Synchronous durability improves step-boundary saving, not cross-store transactions. Online docs can describe newer behavior, so implementation must verify APIs against the pinned installation.

Coordinator fetched published PyPI JSON metadata: [SQLite saver3.1.2](https://pypi.org/pypi/langgraph-checkpoint-sqlite/3.1.2/json) declares checkpoint>=4.3.0,<5 plus aiosqlite>=0.20 and sqlite-vec>=0.1.6; [3.1.3](https://pypi.org/pypi/langgraph-checkpoint-sqlite/3.1.3/json) raises checkpoint minimum to4.3.1. Both declare Python>=3.10. Thus3.1.2 is a plausible candidate matching the current checkpoint pin, **not an installed/resolved/tested choice**. Resolution, lock review, package/platform checks and real saver conformance belong to implementation's first gate. Do not upgrade blindly to latest.

## Alternatives and actual tradeoffs

| Approach | Useful benefit | Cost/limitation |
| --- | --- | --- |
| Existing fresh regeneration | Already works for changed context or any prior question; no checkpoint database. | Repeats completed model/search work. |
| Saver alone | Persists existing routing labels. | Experiment demonstrated missing runtime artifacts; insufficient. |
| Domain-only staged workflow | Could reuse saved steps with explicit app code. | Another orchestration cursor would duplicate LangGraph and undermine the approved learning objective. |
| LangGraph saver + versioned app artifact/effect records | Framework owns cursor, app owns source-bound staged results and published history; recommended direction. | Requires deliberate identity, serialization, lifecycle and reconciliation contracts. Not a free middleware addition. |
| Persist full runtime/prompts | Superficially easy reconstruction. | Clients/locks do not belong in state; raw prompts duplicate CV/policy and stale permissions. Prefer references and fresh dependencies. |

Use a genuine saved LangGraph execution, not a new call to the entry point with a label saying Resume. Keep the sole invocation/privacy boundary, finite tool authority and existing app stores. No LangGraph Store is required merely for execution progress; user profile/progress remain in their current stores.

## Practical benefit and the physical-call budget

Research and design both found a consequential limitation: strict lifetime two-generation/one-lookup accounting plus hard-crash-only resume mainly helps between stages or after a complete output was saved. A crash during the final generation has already consumed call2 without a staged answer; retrying it would be physical call3. Ordinary one-call chat has the same issue sooner. A lookup whose outcome is unknown may have consumed its only physical allowance.

Options to discuss, neither approved:

1. Preserve strict physical caps across the entire operation. Honest but limited benefit; offer existing Regenerate when exhausted/uncertain.
2. Preserve normal logical stages but permit a small explicitly authorized retry allowance on Resume. Show increased physical cost, reserve before dispatch and stop when allowance is exhausted. Design proposed at most one additional generation (ordinary lifetime2, extra-search lifetime3); interrupted lookup handling still needs a product choice.

No token-prefix continuation, exactly-once inference, free retry or silent allowance increase should be promised. An effect can succeed while its output/checkpoint write is lost. Durable attempt reservations conservatively count that uncertainty; they cannot prove what the provider received.

## Resume eligibility and privacy recommendations

- Resume only after explicit user action; no startup/read-time generation or automatic replay.
- Bind workspace/family/topic/conversation/operation/version; derive saver identifiers on server, never accept arbitrary browser checkpoint/thread IDs.
- Rehydrate clients, locks, sink and current policy through existing composition/runtime boundaries.
- Check original question/model settings, model identity/digest/capability, selected path/prefix, relevant policy/progress/proficiency/preferences/CV and selected source/image identities. Material change should refuse same-context resume and direct user to fresh regeneration. Avoid invalidating on unrelated-topic changes.
- Persist small state refs and validated stage outputs, not full mutable execution objects or complete prompt copies. Native assistant/tool fields and derived outputs may still contain sensitive learner material; ref-only state is not proof artifacts are CV-free.
- Disable pickle/dynamic custom reconstruction; validate codecs, state/graph versions and data limits before loading. No telemetry of prompts/checkpoints. Local encryption, if chosen, needs a real key/backup/lifecycle decision rather than an unverified claim.
- Give interrupted artifacts bounded retention and explicit discard; clean related saver rows/blobs after terminal reconciliation. Keep minimal replay/Stop receipts as required. SQLite/WAL deletion is not secure erasure. Never delete or rewrite original documents, approved progress or canonical messages as cleanup.

## Reconciliation and validation still required

The historical [pivot durability checklist](../langgraph-pivot/pivot_to_langgraph.md) already flags distinct app/saver commits. Reconcile accepted-app/missing-checkpoint, saved-checkpoint/missing-app, stage-artifact/cursor mismatch, staged-complete/not-published and published/stale-checkpoint states. Exact saved complete answer wins; never publish twice, rerun automatically, infer success from a trace alone or use an old checkpoint to resurrect stopped work.

Design preliminarily recommended ordinary/native/JSON chat first, hard-process-interruption eligibility only, with graceful disconnects staying final incomplete. This preserves immutable history but offers less than connection-loss resume; the scope must be explained and agreed. Summaries/prerequisites/progress each have separate publication authorities; exposing resume for them should be later validated slices, not a global saver toggle. Model-call repeat policy must be settled before deciding whether the narrow scope is worthwhile.

Implementation owners: coder verifies disk saver/lifecycle/codec and stage effects; reviewer checks authority/idempotency/compatibility; tester proves actual process-kill windows and UI; coordinator obtains product decisions, preserves evidence and integrates checkpoints. Complete independent agent reports were not delivered because of usage limits. No application tests/build or real-model run was claimed for this planning task.
