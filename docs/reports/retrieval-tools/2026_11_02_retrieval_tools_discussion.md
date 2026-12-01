# Retrieval tools — discussion and decision path

Date: 2 November 2026. Coordinator synthesis of separate research (Sol High) and design (Sol Medium). **Planning only; recommendations await Tanmay's discussion.** No application behavior changed. Earlier implementation approval covered message regeneration, not this increment.

Subsequently approved for implementation on1December2026, including preselected JSON compatibility and visible invalid-native rejection. See the [dated implementation record](2026_12_01_retrieval_tools_implementation.md); the proposal below preserves the original discussion.

## Trigger and evidence

The next current R1 roadmap item groups retrieval tools, validation and scoped approvals. Current [answer-or-search](../../evidence_search.md) already provides query-only model requests, server-owned selected-document scope, strict validation and finite LangGraph execution. Reimplementing that would not add capability. Research established that native `tools`/`tool_calls` transport is missing in the gateway; its MockHTTP probe found tool-only output currently becomes an empty completion. Design independently agreed on this distinction.

## Proposed branch and alternatives

Use genuine native Ollama assistant-call/tool-result exchange for capable selected models; retain JSON answer-or-search as compatibility selected before inference. This provides actual protocol learning and a narrow extension point without changing models or permitting more searches. Keeping only JSON is simpler and already functional; native exchange is justified here by the user's LangGraph/tooling learning objective, **not measured quality gains**. Reject a generic registry or autonomous loop because only one concrete tool is needed.

The only tool is `search_selected_documents(query)`. Application code supplies topic, selected files, retrieval settings and one-call allowance. Keep Allow extra search off by default. Existing explicit opt-in should authorize this selected-document read; a second prompt would repeat permission. This would not complete durable interrupt approvals. That roadmap distinction needs explicit discussion rather than silently marking all approvals done.

At most two model generations and one extra lookup remain. Existing JSON-invalid behavior retains its bounded warned fallback; partial/failed provider responses never dispatch tools or cause hidden retries. Native-invalid policy remains a discussion decision, described below. Request contexts are explicit and use the same local model; native protocol does not create another model or context store.

### Agent difference: invalid native calls

Design initially proposed the same one-generation warned fallback for completed invalid native planning. Research instead recommends terminal refusal initially for unknown/multiple native calls. Coordinator favors research's stricter branch for unknown/multiple calls: zero lookup, visible error, no further generation. This keeps unexpected tool requests explicit and avoids extra cost after an invalid decision; it sacrifices a potentially helpful fallback answer. Handling other completed malformed native output must be pinned in the same error contract before coding. This is a recommendation, not approved behavior. The separate design preserves its original view; this synthesis records the disagreement rather than inventing consensus.

## Consequential implementation constraints

- Count tool definitions and transcript overhead in prompt fit, beyond current message-only estimation.
- Preserve an intact actual assistant-call/tool-result pair and protected policy/question/learner context/opted-in literal CV.
- Put retained merged source text in one place; preserve stable source labels across both calls, rather than relabeling a source already referenced by assistant output.
- Distinguish native inline source references from JSON declared references; neither proves semantic evidence support.
- Complete validation/authorization before any lookup, reject multiple or unknown calls together, omit tools from final generation and reject any unexpected further call.
- Pin native decision sampling explicitly: JSON currently sets temperature0 via schema mode, so an unqualified native migration would change controls and confound comparison.
- Runtime teaching-question wording references JSON answer actions. Native user-facing answers need equivalent behavior without adding a question to a tool request. The configured policy lives outside Code; settle/test its deployment separately, never assume a repository push updates it.
- Preserve locks/cancellation, regenerate-before-target context, version selection, idempotent replay and existing saved-state recovery. Raw tool transcript remains request-local; no new persisted conversation turns or automatic restart inference.

## Verification versus uncertainty

Repository behavior and the adapter gap are established. Research reported 138 targeted tests plus 13 subtests passing; see its separate record for exact commands and limits. The MockHTTP probe is transport evidence, not actual Ollama/model proof. Design ran no application tests. Planning does not establish advertised capability, successful installed-model calls, useful queries, answer improvement or final prompt packing/image behavior.

Coder's first gate is a bounded synthetic installed-server/model probe, with no downloads or personal topics. If the selected model cannot reliably perform a roundtrip, stop that integration branch and discuss evidence; keep existing JSON functionality. Reviewer independently checks cross-module contracts; tester proves isolated real flows. No tool protocol guarantees that all needed evidence has been found.

## Implementation proposal

Six meaningful slices: (1) characterize baseline and native feasibility; (2) pure single-tool validation/authority; (3) gateway/capability/stream transport; (4) prompt budgeting, source labels and packing; (5) finite graph/recovery/regeneration integration; (6) UI disclosure, independent review, real end-to-end proof and documentation.

Each slice has small red/WIP/repair/green checkpoint commits as needed, with code→test→fix loops before dependent work. Full acceptance details and failure matrix are in the [separate design](2026_11_02_retrieval_tools_design.md). No promise of exactly six commits and no implementation or remote push is authorized by this note.

## Discussion to resolve

1. Is native tool-protocol learning the right next increment, given that the visible search ability already exists?
2. Keep current opt-in as permission for the selected read-only lookup, leaving interrupt approvals for a concrete operation that needs them?
3. Keep unsupported models on the existing JSON path, choosing before inference and never silently retrying failed native planning?
4. Refuse unknown/multiple native calls visibly rather than generating a fallback answer? Pin remaining native-invalid cases and policy deployment before implementation.

Update this dated note with Tanmay's decisions; preserve original proposals and attribution. Separate research and design reports live in this folder, with the report index maintained. Coordinator owns safe durable notes and local documentation checkpoints; raw private experiments remain ignored.
