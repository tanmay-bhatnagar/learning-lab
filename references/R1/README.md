# R1 current state

Completion status reconciled with the ordered roadmap on 2 December 2026; historical validation is labeled below. The [interactive system map](system-map.html) has two layers; select a block to see its components. [Editable diagram source](system-map.fragment.html). The full ordered plan remains in [R1.md](../../../R1.md).

## Built

- Topic-scoped browser workspace: PDF upload and viewer, attached files, settings, local model and reasoning controls, saved chat, context meter.
- Docling ingestion: structured text, Markdown, provenance, page and figure images, bounded chunks. MarkItDown and AnyDoc remain Markdown alternatives.
- Topic SQLite keyword and embedding index, ranked retrieval, trace view, and per-answer citations that survive reload. Chat uses one retrieval pass before streaming a local Ollama response.
- Request-local context trimming preserves durable history. The five reviewed ingestion and retrieval bugs were fixed; missing indexed evidence and unfit prompts now fail visibly.
- Project engineering rules, six role configurations and skills, CI, isolated tests and HTTP verification. Development policy is self-contained in Code-root AGENTS.md.
- Citation page links, persistent topic learning goals, and extraction diagnostics.
- Multiple saved conversations per topic, developer query traces, and a three-public-paper retrieval/trace baseline with simulated generation.
- Shared runtime learning policy loaded before every chat and section-summary request, independent of selected model; visible policy-read and context-fit failures.
- On-demand single-PDF outlines, complete-section local summaries, source inspection, and immutable imports into the selected existing main conversation. [Implementation and decision history](../../docs/reports/document-map/2026_10_05_document_map_implementation.md).
- Personalized section prerequisites from a selected CV, and optional per-message extra document search (one app-executed lookup at most) in chat. See [proficiency](../../docs/proficiency.md) and [extra document search](../../docs/evidence_search.md).
- Request-scoped LangGraph admission and execution graphs for chat, section summaries and prerequisites, with unchanged HTTP contracts. See the [workflow study path](../../docs/workflows.md).

- Saved-state restart recovery: exclusive backend ownership, linked accepted turns/results, truthful interruption display and existing-family reconciliation. [Contracts and limits](../../docs/restart_recovery.md).
- Native selected-document retrieval: same-model Ollama tool exchange, explicit graph authorization, preselected JSON compatibility and protected context/source packing. [Study path](../../docs/retrieval_tools.md).
- General message regeneration: edited question copies and document selection, preserved answer versions/continuations in the same chat, no-inference selection, guarded imports/progress and explicit fresh attempts. [Module study path](../../docs/message_reprocessing.md).

## R1 scope and remaining work

Order 6 (inferred prerequisites) is complete. The LangGraph part of orders 7–8 is complete; graphs are request-scoped with no checkpointer or interrupts; native selected-document tools are implemented.

| Order | Work |
| --- | --- |
| 7–8 | Native selected-document retrieval tools and validation implemented; per-message consent enforced. Durable interrupt approvals for a concrete broader operation remain separate. |
| 9–10 | Conversational questions, topic progress and saved-state restart recovery are implemented; durable graph-step resume is deferred until a concrete need arises. |
| 11–12 | Scoped synthetic acceptance and repair/restart rounds complete; model-output consistency remains limited. Compaction deferred for a later comparison of approaches. |

**1December scope decision:** checkpoint resume is deferred, not an R1 completion requirement. Existing Regenerate handles fresh answers after interruption. Next recommended work is full R1 acceptance and fixes for observed gaps; broader interrupt approvals await a concrete operation requiring them. [Decision and preserved plan](../../docs/reports/workflow-resume/2026_12_01_workflow_resume_discussion.md#final-scope-decision--deferred-1-december-2026).

**2 December acceptance update:** the scoped functional demonstration and observed-defect repairs are complete, superseding the prior recommendation to begin acceptance. Final checks passed 3,525 backend tests+31 subtests/2 skips,928 frontend tests, static/style/type/build gates and two preserved-data restart passes with actual Docling/Ollama/Chrome flows. There are no remaining confirmed software findings from this audit scope; single-question/model-policy consistency and Chrome embedded PDF keyboard behavior remain known limits. No main release, durable resume or compaction was added. [Consolidated decisions, bugs, checkpoints and verification limits](../../docs/reports/r1-acceptance/2026_12_01_r1_acceptance.md).

Final implementation split confirmed on29October: **points1–3 (request identity, backend ownership and saved-state reconciliation) form restart recovery; point4 is deferred into general message reprocessing immediately afterward**. Recovery displays saved results/interruption without new Retry/Ask again/Regenerate controls or automatic model calls. Existing normal sending/generation remains available. That separately implemented feature (completed30October, see below) covers fresh answers for any selected prior question with added/removed context documents, including completed or interrupted attempts; active generation stops first. Exact editing/history-branch behavior belongs to its design. Unsaved editor/candidate recovery, periodic token snapshots and durable saved-step graph resume are outside this recovery increment. Compaction remains deferred.

The ingestion and retrieval refactor and the subsequent functional-design refactor are implemented. The 1 October [architecture review](../../docs/reports/architecture/architecture-review.md) records their findings and design; current ownership and conventions are in [architecture](../../docs/architecture.md) and [engineering](../../docs/engineering.md). Completed handoff and task-brief files were removed on 3 October at Tanmay's request. Coding experiments, web research, full multimodal support and Jetson hosting belong to later releases. The 107-PDF parser comparison remains deferred until Tanmay explicitly requests it.

## Historical refactor validation — 30 September 2026

- 128 Python tests and 17 frontend tests passed after the refactor, along with the production web build. Earlier Ruff, engineering configuration, and GitHub CI checks passed on `b2a6b71`.
- Isolated real HTTP upload/conversion/persistence passed with MarkItDown and a synthetic PDF; original bytes were preserved.
- Retrieval and citation integration tests exercised the actual model adapter with mocked HTTP. Independent review caught a whitespace regression in oversized code chunks; it was fixed and re-reviewed without further findings.
- The current Docling path has targeted unit and synthetic integration tests. This snapshot does not certify real-model answer quality, the full browser chat journey after the latest changes, difficult PDF extraction quality, or the full parser corpus.

Sources: [architecture](../../docs/architecture.md), [API contract](../../docs/API.md), [validation history](../../docs/reports/foundation/validation.md), and the committed tests. Local bug-fix reports are organized under ignored `.local/verification/reports/`; related run artifacts remain under `.local/verification/`; it contains no personal topic data.

3 October follow-up: the multi-conversation increment is implemented and validated locally on `dev`, with changes uncommitted at that time. Those changes were committed locally on `dev` on 5 October in scoped checkpoints. See [resume validation](../../docs/reports/conversations/2026_10_03_resume_validation.md) for the skills inventory, two repaired frontend races, full passing gates, real Docling/local-model citation run, persistence choices, and coverage limits.

Per-query trace logging is also implemented: topic-local metadata storage, developer inspection API, and lifecycle/failure diagnostics for Default and named conversations. See [query traces](../../docs/query_traces.md) for the contract and verification. The separate [retrieval evaluation baseline](../../evals/retrieval/README.md) is implemented using three registered public PDFs, with simulated generation and descriptive retrieval scores. See [eval validation](../../docs/reports/retrieval-evaluation/retrieval_eval_validation.md) for results and limits. The approved on-demand Document Map increment is implemented; inferred prerequisites remain outside this increment. Tanmay's on-demand requirement supersedes the earlier roadmap suggestion of automatic background summaries. Final lifecycle validation is recorded in the implementation note.

## Current validation and policy separation — 4 October 2026

The latest application baseline passed 262 backend tests plus 21 subtests, 90 web tests, and engineering/lint/build checks on 3 October; see [retrieval eval validation](../../docs/reports/retrieval-evaluation/retrieval_eval_validation.md). The 4 October instruction cleanup does not rerun or relabel that application baseline. It preserves all six exploration principles, updates all six roles and skills, and separates the parent learning policy from coding instructions. The subsequent runtime-loading increment reads the parent policy before every chat request and supplies the complete text to prompt assembly. No additional learning skills or model tools were enabled. See [runtime policy loading](../../docs/runtime_policy.md) for current verification and limits.

Runtime-policy follow-up validation: 282 backend tests plus 21 subtests and 90 web tests passed on 4 October, together with engineering/lint/format/build gates and isolated browser requests on two installed models. See [runtime policy loading](../../docs/runtime_policy.md) for per-request loading, topic binding, failure/recovery checks, evaluation snapshot provenance, and coverage limits.

## Local checkpoint commits — 5 October 2026

The previously uncommitted conversation, query-trace, retrieval-evaluation, runtime-policy, and engineering-policy changes are now recorded as scoped local commits on `dev`. No remote push, merge, or release was performed. Mandatory checkpoint commits now apply to all development roles, including failing intermediate code/test-loop states; see [checkpoint policy](../../AGENTS.md#mandatory-checkpoint-commits).

Fresh complete-working-tree checks passed: 282 backend tests plus 21 subtests, 90 web tests, production web build, engineering checker, Ruff, Python formatting, ESLint, Prettier, and six development-skill validations. Individual intermediate commits were not tested independently. Browser, real-model/parser evaluation, and isolated HTTP verification were not rerun during this commit session. Existing dependency deprecation and bundle-size warnings remain.

## Document Map validation — 5 October 2026

The approved five-slice on-demand increment is complete locally on `dev`:341 backend tests plus21 subtests,109 web tests, production build and static gates pass. Independent review clears19 focused frontend cases; actual isolated Docling/Qwen browser use verifies explicit generation, Stop with previous-result preservation, live tab survival, saved reuse, named/default idempotent imports and subsequent ordinary main chat. Generated source labels do not certify semantic claim support; grouped-marker output was visibly refused while the older successful result remained available. Inferred prerequisites remain pending. See the [consolidated implementation note and study path](../../docs/reports/document-map/2026_10_05_document_map_implementation.md) for attribution, checkpoints, actual failures, compatibility and coverage limits.


## Independent pivot audit — 20 October 2026

The [post-implementation audit](../../docs/reports/langgraph-pivot/2026_10_20_langgraph_audit.md) repaired concrete Stop, metadata, error-disclosure and lifecycle/typing defects while independently confirming graph/domain/HTTP layering. Final checks pass: 862 backend tests plus 21 subtests, 238 web tests, static/build gates and 24 independent closure cases. Actual isolated Docling/Ollama/browser checks exercised chat, summaries, prerequisites, CV modes, imports, Stop and reload. The model sometimes answers prematurely instead of searching; explicit lookup works, while semantic completeness remains unproven. This does not complete understanding checks, progress memory, durable restart, approvals or compaction. Prior dated validation above remains historical.

### Conversational learning — 20 October 2026

Tanmay replaced the proposed separate understanding-check mode with ordinary conversational teaching: explanations end with one short relevant question, subsequent answers receive constructive corrections, and skipped answers never block progress. There are no grades or automatic My proficiency changes. Policy delivery is verified, but actual Qwen 4B checks still show multiple questions and contradictory corrections; teaching-quality acceptance remains open. See the [runtime policy and dated decision record](../../docs/runtime_policy.md#ordinary-conversational-explanations). The older audit above records the earlier roadmap; durable progress memory and restart recovery remain pending, and compaction is deferred.

### Topic progress scope decision — 20 October 2026

Tanmay confirmed existing saved chat history, document context and conversational directions are sufficient; separate progress memory is removed from the current R1 build scope. Do not infer future discussion plans. The [superseded design](../../docs/reports/topic-progress/2026_10_20_topic_progress_design.md) preserves the proposal and subsequent corrections; no application implementation occurred. Older pending-progress references above remain historical.

### Topic progress completion — 21 October 2026

The latest user-approved simplified design supersedes the earlier shelved scope: topic-local editable `progress.md`, automatically synchronized exact four-field `progress.json`, and only compact `{"progress":"…"}` supplied to learning chat. Explicit edits/saves and one-call on-demand draft generation share the current local model; no fixed categories, inferred mastery, agenda or automatic proficiency mutation. The [module walkthrough](../../docs/topic_progress.md) and [completion evidence](../../docs/reports/topic-progress/2026_10_21_topic_progress_implementation.md) cover source/cache recovery, scope, context protection and limits.922backendtests plus21subtests,260webtests and static/build gates pass; actual isolated UI/local-model use verifies manual save, same-topic sharing/other-topic exclusion, external Markdown sync, unsaved draft, Stop/reuse and reload. Durable graph restart/approvals remain separate, and compaction stays deferred.

### Saved-state recovery completion — 29 October 2026

The approved first three recovery responsibilities are implemented in small local `dev` checkpoints: exclusive backend workspace ownership, atomic accepted-turn/publication identity, and exact saved-result reconciliation. The UI preserves complete results or shows an interrupted question; no new retry controls or automatic inference. Existing summaries, prerequisites, uploads and progress retain their own stores and repair semantics. The [module walkthrough](../../docs/restart_recovery.md) and [dated implementation/verification record](../../docs/reports/restart-recovery/2026_10_29_restart_recovery_implementation.md) distinguish process-crash proof, diagnostic unknowns, legacy compatibility and remaining limits. Full regression passes: 965 backend tests plus 21 subtests, 263 web tests, static checks and production build. General message reprocessing is next as separately agreed. Durable saved-step graph resume, scoped approvals and full R1 acceptance remain separate; compaction stays deferred.

### Message regeneration completion — 30 October 2026

The separately approved general feature is complete locally on `dev`: editable question copies and changed documents create fresh requests through the existing local model/LangGraph workflows. Saved alternatives retain their own continuations in the same chat; old successful selection survives failed/stopped attempts. Imports attach references and progress drafts bind exact selected message IDs without rewinding approved learning context. Full regression:1,035backendtests plus21subtests,309webtests, static checks and build pass. Independent review has no active findings. Actual isolated Docling/Ollama/browser checks verify regeneration, Stop, saved selection, composer preservation, summary imports and version-specific progress provenance; three actual process-kill windows verify recovery using an injected gateway. See the [consolidated completion evidence and limits](../../docs/reports/message-reprocessing/2026_10_29_message_reprocessing_implementation.md). Durable graph-step resume, tool approvals, compaction and full R1 acceptance remain separate.
