# Workflow resume — design for discussion

**Deferred by Tanmay on1December2026.** Preserved for future reference; no implementation/retry allowance was approved. See the [final scope decision](2026_12_01_workflow_resume_discussion.md#final-scope-decision--deferred-1-december-2026).

Date: 1 December 2026. Baseline `e8c1902`. **Proposed, not implementation approval.** Separate design record from research. Sol Medium design agent read full root/skill policy and delivered the scope, Stop/history and bounded-retry recommendations below. Its turn hit usage limits before a final report. The coordinator completed this draft using those actual findings and the [saved research](2026_12_01_workflow_resume_research.md). Detailed contracts below are coordinator proposals, not independently completed agent design review.

## Learner behavior and the benefit

On reopening an interrupted chat, show Resume only when the backend can identify the operation, compatible checkpoint, intact saved step artifacts and unchanged relevant inputs. Nothing runs automatically. Resume keeps the original question/context and reuses validated completed steps. Changing the question, documents, model or effective learner context uses existing Regenerate.

Example: the model decided to search, retrieval completed and was saved, then the backend crashed during its final answer. Resume reuses the decision/search and starts that unfinished answer generation again. It does not continue from a missing token prefix. If a complete answer was staged before the crash, Resume can deliver that saved result without inference, then publish once through the existing completion gate.

Current [recovery](../../restart_recovery.md) already displays saved complete/incomplete answers; it does not resume graphs. Current [regeneration](../../message_reprocessing.md) already makes new attempts. This feature must add demonstrable reuse through an actual LangGraph checkpoint rather than rename those behaviors.

## Product decisions still needed

### Scope: hard backend interruption first, or all connection loss?

Design-agent recommendation: first support default/named chat, ordinary and extra-search (native/JSON), including accepted regenerated questions **with no assistant yet published** after a hard backend interruption. Completed and saved incomplete assistants keep their existing meaning; offer Regenerate for those.

Why: current graceful disconnect/Stop publishes an incomplete assistant, and one operation can have only one assistant. Resuming those would require a deliberate redesign of partial previews/history/operation finalization. Silent overwrite or a second assistant is unacceptable. Consequently first release would not promise Resume after merely closing the tab, switching topics or gracefully restarting the backend. Those commonly follow the existing finalization path. Hard-crash-only is smaller but less broadly useful.

Alternative: include network/browser disconnect and graceful backend restart now, keeping transport-interrupted partial previews outside canonical assistant history until explicit finalization. This is a larger behavior/storage/UI contract, with migration and progress-draft eligibility implications. It must be chosen explicitly, not quietly included as a saver setting.

Summaries/prerequisites/progress remain on their existing stores/recovery in the first rollout; later families need separate identity/publication adapters and real crash tests. This scopes delivery rather than implying durable resume is universally complete.

### Cost: preserve strict physical caps or allow one explicit retry?

The current extra-search ceiling is two physical model invocations and one extra lookup. A crash during call2 can use that allowance without producing a saved answer. Strict lifetime accounting would prohibit the common example above; only narrower saved-between-stages/output-publication windows could resume. Both agents flagged limited payoff for a large build under that policy.

Design-agent recommendation, **new authorization required**: keep the same logical stages and tool scope, but permit at most one extra physical generation for an unfinished stage after explicit Resume. Ordinary lifetime maximum2; extra-search lifetime maximum3. UI says, for example, “The search is saved. Restart the interrupted answer step; this may use one additional model call.” No automatic retry, separate router or second model. Another interruption after allowance exhaustion requires Regenerate.

Keep one physical extra-lookup allowance initially. If lookup was reserved/in-flight and no result was saved, mark its outcome uncertain and refuse Resume rather than silently issue another lookup. A repeated read might be reasonable, but it can invoke embeddings and would loosen another agreed bound; decide separately if required. A stage whose dispatch is provably not reserved can still consume its original allowance normally.

Counts reserve before dispatch and conservatively include unknown outcomes. They are not proof of provider receipt. The retry may be consumed without a useful result; do not promise exactly-once inference or free recovery.

## Architecture and alternatives

| Question | Alternatives considered | Proposed branch and tradeoff |
| --- | --- | --- |
| Execution cursor | Manual app cursor, LangGraph saver | Genuine saver-backed graph execution retains the learning/architecture objective; domain code owns artifacts rather than another orchestrator. |
| Persisted data | All runtime/prompts, small state refs plus staged outputs | Versioned refs/outputs, fresh live dependencies. More reconstruction work, less stale sensitive duplication. |
| Saver | RAM, local async SQLite, hosted database | SQLite candidate for this local product. RAM cannot prove restart; hosted DB adds unrelated infrastructure. Dependency/serializer/process proof remains a gate. |
| Durability | Async/exit/sync | Explicit synchronous step checkpoints for this feature, measured overhead. Does not atomically commit model calls or JSON session writes. |
| Retry | Invisible framework retries, strict physical cap, explicit bounded allowance | Explicit bounded generation allowance if user agrees. No generic retry policy around model/tool nodes. |
| Publication | Replace history, app authority with staged result | Existing published history remains authoritative; stage output then reconcile/publish once. More crash cases, preserves original messages. |

Implementation must first resolve/install/lock a compatible saver within approved scope. Research found3.1.2 a declared candidate matching installed checkpoint4.3.0, while3.1.3 requires4.3.1; no installation or disk proof yet. Do not choose pins from a stale proposal without verifying at implementation time.

## Ownership and state

Proposed cohesive modules:

- `workflow_resume.py`: pure eligibility, versioned identities, snapshot comparison, retry/Stop transitions and user-facing reason codes.
- `workflow_resume_store.py`: app-owned stage artifacts, dispatch reservations, monotonic controls, idempotent Resume/Stop receipts and bounded cleanup. Keep I/O at this boundary.
- `workflows/checkpoints.py`: saver lifecycle, constrained serialization and server-derived thread configuration; no global LangGraph Store/profile memory.
- Existing `workflows/runtime.py`: remains the sole invocation site, tracing off; initial versus error continuation explicit. Use latest owned error checkpoint with `None`, not arbitrary historical replay or `Command(resume=...)` without a real human interrupt.
- Existing chat graphs/publication/recovery: emit durable refs at chosen boundaries, rehydrate runtime capabilities, respect terminal controls and preserve exactly linked app records.
- Thin workflow-control HTTP router and frontend API/domain/hook components: canonical eligibility, explicit Resume/Stop requests and scoped stream cleanup.

State should contain schema/graph versions, operation identity, routing values and artifact references/hashes. It must not contain clients, locks, tasks, sinks, callbacks or full prompt/CV copies. An opaque server thread key binds canonical workspace/family/topic/conversation/operation/version, not just conversation name. A client cannot choose a checkpoint ID or load another topic's workflow.

App acceptance/history and saver are distinct authorities. The control/staging store owns execution facts; published session remains the history authority. Decide physical database placement and transactional tables in the saver spike. A shared database file alone does not imply app rows and library saver writes share one atomic transaction.

## Steps worth staging

| Completed step | Saved representation | Resume validation/use |
| --- | --- | --- |
| Accepted input | Existing question/settings/selected-prefix identity plus versioned resume profile | Exactly bind accepted operation; do not append same question again. |
| Model decision | Validated answer/action; for native search, bounded actual assistant call/thinking/content needed for roundtrip | Private local artifact, exact source manifest/settings; never mistake partial JSON/call for completion. |
| Lookup | Ordered validated source refs/hashes, image refs, retrieval mode/novelty metadata | Reload source bytes through topic stores, verify identities; do not rerun a completed lookup. |
| Final plan | Deterministic reconstruction inputs/refs and budgets, not another full persisted prompt | Rebuild only if all relevant inputs still match; preserve labels and call/result pairing. |
| Complete provider output | Bounded final answer/thinking/context/model/source identities and validation status | Deliver staged answer, then publish through the normal gate; zero new inference. |

Persist validated stage artifact before returning its ref as node output. On reentry inspect its recorded stage identity: a saved complete artifact may be returned without repeating the effect. A reservation with no output is uncertain, not success. The effect→artifact-write gap cannot be eliminated by the saver; enforce the chosen allowance and make uncertainty visible. Do not serialise every transient token.

Native decision/output artifacts can contain sensitive CV-derived wording even with ref-only state. Label them private app execution data, keep them out of chat/progress/telemetry, and avoid claiming they contain no learner information. Full complete literal CV is reloaded only when still eligible/opted in and hashes match.

## Stop and transport lifecycle

Existing browser AbortController is not an authoritative Stop reason. Even crash-only resume needs protection against “user pressed Stop, then backend died before finalization.”

Proposal: new sends have a client-generated request UUID available before headers (normal and regenerated); introduce an idempotent explicit Stop endpoint keyed to the scoped request/operation. Persist Stop intent before acknowledging, then cancel any active run. Admission checks pre-accept tombstones, and later dispatch/publication checks the terminal fence. Stop is permanent for that operation; Resume never clears it.

Do not acquire a long-held topic generation lease just to stop it: short operation-control synchronization must permit signaling an active run. Reacquire normal topic/model leases for Resume. Stop-versus-dispatch and Stop-versus-publication need explicit ordering; a call already in flight may need cancellation and cannot be made never to have happened. If publication completed first, preserve that completed fact and return truthful status.

An unacknowledged/offline Stop cannot be guaranteed delivered. UI says Stop unconfirmed and reconciles on reconnect; never imply confirmed cancellation from a browser abort alone. Backend remains the authority. No work runs simply because the user opens a chat; Resume is an explicit request with an idempotency key and expected control revision.

## Proposed boundary shapes and versions

For discussion, use topic/conversation-scoped resources:

- `GET .../operations/{operation_id}/resume`: status, eligible flag/reason, saved stage, expected revision, reuse summary, remaining generation retry allowance. No raw checkpoints, queries, reasoning or model context text.
- `POST .../operations/{operation_id}/resume`: `{request_id, expected_revision}`; server resolves original immutable inputs. Return canonical operation/stream; identical replay returns accepted status without another effect.
- `POST .../operations/stop`: scoped request/operation identity and idempotency key, including pre-accept control when necessary. Return acknowledged terminal/current status.

These names are proposals, not implemented API. Version new durable operation markers and leave old v1 records on existing recovery. Store only refs in the marker. Recovery first reconciles exact app/saver/stage links; do not mark every running v2 operation terminal before checking resume eligibility. Existing canonical session/path versions stay compatible unless an explicitly characterized format change proves necessary.

Resume attempts also need explicit diagnostic identity: the current trace is finalized per original operation. Do not silently reopen a terminal trace or infer resumed status from it. Define child execution-attempt traces with exact parent operation links and test recovery/query compatibility; the execution journal, not trace timestamps, controls permission. Preserve physical attempt counts across Resume; emitted metadata must not reset counts to hide retries. Existing strict evidence metadata cannot receive undeclared fields; add typed sibling resume disclosure or make a deliberate version/reader change.

## Freshness, expiry and cleanup

Before any new effect: check graph/state version, checkpoint ownership/control revision, selected path and original history prefix, question/files/model/thinking/context settings, relevant runtime policy/progress/proficiency/preferences/CV, model digest/capabilities and supplied source/image hashes. Rehydrate fresh dependencies, never resurrect old CV text/permissions. Material changes require Regenerate; unrelated topic or unselected source changes should not block by a coarse workspace revision.

Missing/corrupt staged artifact, unsupported graph/schema version or unknown effect allowance produces an explicit blocked reason, preserving original history. Do not migrate arbitrary cursor positions silently or replay a whole workflow because a ref is missing. Old non-resumable operations remain readable.

Use bounded configurable interrupted-artifact expiry (initial proposal7days, sizing validated in spike) and per-artifact/workspace size limits. Expiry/discard removes execution artifacts and saver state, not documents/history/approved progress. After successful terminal reconciliation, remove unneeded snapshots and retain only minimal receipts needed for stop/replay safety. Test database/WAL/backup lifecycle; deletion is not a secure-erasure claim. Encryption is an explicit separate key/lifecycle decision, not a promise supplied by default serialization.

## Crash/publication matrix

| Window | Required behavior |
| --- | --- |
| Accepted app record, no checkpoint | Show truthful incomplete preparation; use only a verified original admission descriptor if starting is provably safe, otherwise Regenerate. No automatic call. |
| Cursor exists, app acceptance missing/conflicting | Refuse execution; never manufacture a user question from saver history. |
| Effect reserved, output absent | Treat as uncertain/spent; explicit retry only within agreed allowance. |
| Output staged, graph checkpoint lags | Verify stage identity and reuse via journal on reentry, avoiding repeat. |
| Complete answer staged, not published | Explicit Resume delivers stored answer and publishes once; no inference. |
| Answer published, saver/journal lags | Preserve published result, reconcile/close, no new assistant or model call. |
| Explicit Stop acknowledged | Terminal, including stale checkpoint/replayed Resume. |
| Two Resume requests / lost acknowledgement | One fenced active attempt; duplicate receipt returns same operation/status. |
| New context or expired/incompatible snapshot | Block with reason; existing Regenerate available. |

## Bite-sized implementation plan

Each slice has characterization/red, implementation, repair and green checkpoint commits as needed; no single final feature commit. Loop code→test→fix before dependent work. Coordinator owns shared Git; workers own disjoint paths. All choices remain subject to discussion.

1. **Finalize behavior and characterize baseline.** Decide scope/retries/uncertain lookup. Pin existing Stop/disconnect, canonical one-assistant rules, v1 recovery and publication. Preserve current HTTP/OpenAPI contracts except explicit new operations.
2. **Saver and serialization spike.** Resolve/pin local async saver, real file close/reopen and actual process kill, constrained codec with required framework types/no pickle, lifespan shutdown/tracing/WAL. If it fails, repair before product wiring.
3. **Pure resume/control contracts.** Versioned identities, eligibility/freshness, physical effect reservations, stop/replay transitions and bounded stages; adversarial cross-topic/ID/counter/immutability tests.
4. **Durable artifacts and reconciliation.** Atomic artifact/journal writes, app/saver mismatch matrix, safe cleanup and v1 compatibility. Process fault injection around every save boundary; no inference yet.
5. **Operation-aware Stop.** Stable request IDs, pre-accept tombstones, active-run signaling and client acknowledgement semantics. Test all races, locked topic, no false stop success or late new effects.
6. **Chat checkpoint integration.** Ref-carrying state for ordinary/native/JSON flows, staged decision/lookup/answer reuse, fresh dependencies and real graph continuation. Preserve budgets, labels/images, regeneration prefixes and canonical publication.
7. **Explicit Resume UI/API.** Topic-scoped eligibility/cost/reason display, idempotent resume stream, original context locked, preserved composer/versions and old records. No background execution on reads.
8. **Independent closure and full proof.** Sol High review for lifecycle/cross-store contracts; tester actual SIGKILL/restart + installed local model/browser. Prove no repeats of saved stages, expected repeat of unfinished stage only within agreed allowance, one final assistant, Stop remains terminal, stale context blocks. Full engineering/tests/build and module/decision/roadmap documentation.

Scope expansion to graceful disconnect or other families adds its own tested slice rather than being declared complete by the chat saver. No application code, saver installation, SQLite restart test or real resume UI exists from this planning task. Complete independent agent design remains outstanding due to usage limits; this proposal is sufficient for discussion, not proof of implementation readiness.
