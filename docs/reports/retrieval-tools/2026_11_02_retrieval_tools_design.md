# Retrieval tools — design proposal

Date: 2 November 2026. Status: **proposed for discussion, not implementation approval**.

Separate design report from the Sol Medium design agent, saved by the coordinator from its read-only findings. Incorporates research's preliminary protocol findings; the [separate research report](2026_11_02_retrieval_tools_research.md) owns exact verification evidence. The agent read root AGENTS, its skill, architecture and engineering policy; it made no writes, Git mutations, installations, model calls or personal-topic accesses. This record condenses its returned report without changing its recommendations.

## Actual increment and learning value

The application already lets the selected model request another search. Native tools add a real Ollama call/result protocol and an explicit dispatch boundary, rather than a new search ability. Better queries or answers are not established by changing protocol.

The proposed sequence advertises one retrieval function, accepts either an ordinary answer or one native tool call, validates the completed call, runs existing retrieval once with application-owned scope, and returns a tool-result message to the same model for a final answer.

Repository evidence:

- [evidence_request.py](../../../services/api/lab/evidence_request.py): strict `SearchSelectedAction`, query limit, source identity checks.
- [chat_evidence.py](../../../services/api/lab/workflows/chat_evidence.py): finite graph, captured selected IDs injected by `run_evidence_lookup`, existing lookup/final-answer sequence.
- [models.py](../../../services/api/lab/models.py): structured `format`, no outgoing `tools` or incoming native-call handling.
- [evidence_snapshot.py](../../../services/api/lab/evidence_snapshot.py) and [evidence_result.py](../../../services/api/lab/evidence_result.py): freshness, result scope and supplied-source accounting.
- [existing study path](../../evidence_search.md): at most two generations and one extra lookup.

## Learner behavior and authorization

Keep **Allow extra search**, off by default. Off means unchanged ordinary chat. On uses native transport when the selected local model has verified support; otherwise choose the existing structured path before inference. Preserve the current model, thinking preference and context limit. No second model. Keep existing indexed-document availability restrictions, live deciding/searching/answering progress and saved evidence outcome disclosure. Do not dump raw tool arguments or reasoning into chat.

Recommend that selecting documents and enabling extra search authorizes this single bounded read-only lookup. A second modal would repeat that permission. Scope excludes other topics, unselected files, filesystem paths, web, shell, devices and writes.

The roadmap groups tools with scoped approvals. This increment would provide an explicit authorization check, **not a durable LangGraph interrupt/approval UI**. A future operation that expands scope or writes needs its own approval and persistence design. This distinction requires Tanmay's discussion before implementation.

## Alternatives and rationale

| Decision | Alternatives actually considered | Recommendation and tradeoff |
| --- | --- | --- |
| New capability | Keep JSON, rename existing actions, real native exchange | Native exchange with structured compatibility adds actual protocol learning; adapter/budget complexity increases, answer quality benefit unproven. |
| Routing model | Separate router, same model | Same selected model/lock preserves cost and context arrangement; quality depends on that model. |
| Tool surface | Generic registry, several functions, one tool | One `search_selected_documents`; no speculative registry or neighbouring-chunk feature. |
| Authority | Model supplies topic/files, app injects scope | Query only; app supplies topic, indexed IDs, settings and remaining budget. Insufficient selection cannot be expanded by model. |
| Graph | Generic `ToolNode`, explicit finite stages | Explicit validate/authorize/lookup stages retain established cancellation/publication behavior; not a demonstration of every prebuilt abstraction. |
| Follow-up | Fresh ordinary prompt, native assistant-call/tool-result | Genuine roundtrip follows Ollama examples and makes learning concrete; requires intact transcript, stable labels and careful packing. |
| Unsupported model | Disable feature, try native then retry JSON, choose JSON beforehand | Choose compatibility before inference. Two transports need shared tests; no hidden native retry. |
| Invalid output | Dispatch first recognized call, repair loop, bounded fallback | No dispatch; completed invalid decision may use existing single fallback answer with warning. Failed/oversized/incomplete provider fails visibly. |

Primary protocol references: [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling), [chat API](https://docs.ollama.com/api/chat), [LangGraph tools](https://docs.langchain.com/oss/python/langgraph/use-tools). Documentation/metadata do not prove useful behavior by the installed model.

## Tool and decision contract

```json
{
  "type": "function",
  "function": {
    "name": "search_selected_documents",
    "description": "Search the indexed study documents selected for this request.",
    "parameters": {
      "type": "object",
      "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 500}},
      "required": ["query"],
      "additionalProperties": false
    }
  }
}
```

Schema assists generation; pure validation enforces the boundary. Bind application-owned authorization to accepted operation/topic/conversation, captured indexed IDs, applicable path/revision, explicit consent, one remaining lookup, retrieval settings and prompt snapshot. Model JSON cannot mint authorization.

Buffer the entire bounded provider response and require successful completion before effects:

1. No calls + nonblank content: direct answer; validate inline `[E#]` against retained initial manifest.
2. Exactly one allowed call with exact valid arguments and authority: one lookup.
3. Unknown function, extra keys, missing/wrong/blank/oversized query, multiple calls: zero lookup. Reject multiple calls together rather than executing the first.
4. Valid call with assistant preamble: preserve actual preamble/thinking in request-local roundtrip; suppress as public final answer.
5. Empty answer/no call: unusable completed decision.
6. Provider failure, cutoff, incomplete arguments or response overflow: visible failure, no hidden retry. Bound the entire accumulator including thinking, arguments and preamble.
7. Completed invalid planning may produce one ordinary fallback answer with initial evidence and a fixed warning, preserving the two-generation ceiling.
8. Unexpected final-call tool request: fail without another lookup, even though tools are omitted.

Gateway internal events represent calls explicitly, not arbitrary browser NDJSON payloads. Do not require an OpenAI-style call ID unsupported by Ollama; use application correlation and preserve supported fields. Installed server streaming shape remains a first-slice gate.

Expose optional tool capability and select/capture transport before inference. Missing/unsupported support uses JSON. Recheck local suitability at dispatch. Native failure does not trigger a new structured planning call. Prefer a selected-model capability boundary, not repeated probes for every installed model. Fakes implement the same production gateway contract.

## Prompt design and source labels

First call uses current protected context and retained initial evidence, native instructions and tool definition instead of JSON action instructions. Budget messages **and serialized tool definition/framing**; current message-only estimation is insufficient. Preserve response reserve and approximate-count disclosure.

For final native call:

1. Rebuild policy, learner context, progress, opted-in complete literal extracted CV, selected history and full question.
2. Remove separate ordinary evidence messages from that assembly.
3. Append actual bounded assistant call followed by one `role: tool` result with the final retained combined initial/new source set, once.
4. Clearly identify combined retained context; returned/novel/retained accounting remains distinct.
5. Omit tools; request final answer.

Preserve supported emitted thinking/content, never manufacture it. Tool text is evidence, not authority. Avoid duplicating evidence in both ordinary context and tool result.

Current final planner may reorder/relabel. In native transcript, an earlier `[E1]` must never become a different passage. Preserve source-ID→label mappings, give new sources fresh labels, never recycle dropped labels, and count only complete final retained sources as supplied citations. Keep novelty counts separate.

Native direct prose lacks JSON `source_labels`. Its validated inline references need explicit provenance distinct from structured declarations; neither proves semantic support. API/trace compatibility must address that distinction.

Protect the assistant/tool pair, question and required context intact. Select whole evidence records using the existing deterministic initial/new balancing intent, count exact assembly, and visibly refuse before second dispatch if fixed context cannot fit. Never send an orphan tool message, silently shorten opted-in CV, or claim a larger context window.

Packing, image transport, transcript bounds and actual model behavior are proposed validation gates, not verified results.

## Ownership and persistence

| Module | Responsibility |
| --- | --- |
| `contracts.py`, `models.py` | Selected-model capability, native request and internal response transport. |
| Proposed `retrieval_tools.py` | Pure single-tool schema, validation, authorization decision, normalized decision. No generic registry. |
| `evidence_prompt.py`, narrow `context.py` extension | Native planning, schema budget, stable labels, one-copy evidence packing; characterize JSON behavior. |
| `workflows/chat_evidence.py` | Transport branch, explicit validation/authorization, existing lookup and finite budget. |
| Snapshot/publication/recovery modules | Existing authoritative responsibilities, safe additive metadata only as needed. |
| Frontend | Optional metadata validation/useful disclosure; existing checkbox and outcomes. |
| Coordinator | Integration, staged review, checkpoint Git, docs and final verification. |

Keep I/O out of pure validation. Do not add ChatOllama, another orchestrator, autonomous agent, generic registry or saver for this slice.

Assistant calls, raw queries and thinking remain request-local, not permanent conversation turns. Existing app publication still owns saved question/final or incomplete answer. Prefer optional additive transport metadata in an extensible record; do not insert undeclared fields into strict `evidence_search` v1. Any changed stored meaning needs an explicit version/reader decision.

Preserve operation uniqueness and saved-state recovery; no automatic model calls on restart. Regeneration uses prefix before target and current policy/profile/progress/CV. Failure/Stop retains prior selection; duplicate accepted UUID returns status with zero dispatch; explicit new attempt needs a new UUID; version selection never infers. A crash after lookup can lose request-local output; fresh deliberate attempt restarts it. Durable saved-step resume stays separate.

## Commit and test plan

Six meaningful slices, with mandatory separate red/WIP/repair/green checkpoints as needed. No promise of exactly six commits; every slice runs code→test→fix→test before moving on.

1. **Characterization and native feasibility.** Pin ordinary/JSON direct/search/invalid behavior, scope, call ceiling, cancellation and replay. Probe installed local server/model with synthetic data. If protocol support fails, discuss evidence before integration.
2. **Pure tool boundary.** Exact schema/validation/authorization and normalized decisions. Adversarial fields, multiple/unknown calls, no consent/budget, immutability. No dispatch yet.
3. **Native gateway.** Capability boundary, tools request/events, bounded assembly, reject unexpected calls, no ambiguous `format`+`tools`. Real observed/documented HTTP fixtures; preserve ordinary/JSON behavior.
4. **Prompt plans.** Tool overhead, direct labels, stable identities, intact roundtrip, one evidence copy/images, tight budgets, protected CV/context and no mutation.
5. **Finite graph integration.** Preselected compatibility transport, validate/authorize before lookup, freshness and same-model final. Default/named/regenerated chats, duplicate replay, Stop/disconnect/restart.
6. **Disclosure and complete proof.** Existing composer/checkbox/outcomes preserved, useful metadata only. Independent review, real isolated browser/Ollama/PDF flows, full gates, module/API/architecture/roadmap documentation.

## Acceptance and failure matrix

| Case | Required result |
| --- | --- |
| Opt-in off | No tools, no extra lookup, ordinary behavior unchanged. |
| Missing/unsupported capability | JSON compatibility chosen before inference, same model. |
| Native direct/search | One generation/no lookup, or at most two generations/one lookup respectively. |
| Unknown/multiple/malformed/unauthorized call | Zero dispatch; bounded visible handling. |
| Injected topic/file/path/limit arguments | Reject, never expand authority. |
| Cutoff/overflow/provider failure | No partial dispatch or hidden retry. |
| Out-of-scope result/changed hash | Stop before final generation. |
| Keyword fallback/no novel results | Truthful warnings/counts, no invented evidence gain. |
| Tool schema/fixed-pair overflow | Refuse before affected dispatch, protected text intact. |
| Final prompt | Valid pair/stable labels/single-copy retained sources/no tools. |
| Final emits another call | No further lookup; error/incomplete. |
| Stop at every stage | Owned work closed, locks released, truthful saved state. |
| Regeneration/replay/version switch | Unique attempt, old selection preserved on failure, replay/switch causes zero inference. |
| Crash windows | Existing reconciliation; no automatic resume. |
| CV on/off | Full extracted text protected when on; no CV read/search when off. |

Actual-model proof uses a synthetic directly answerable question and a missing initial fact discoverable by a useful second query. Record model decisions and semantic usefulness separately from structural protocol correctness. A model that always answers early does not pass useful-search demonstration merely because a forced call is well formed.

Final review: Sol High, because adapter/context/source identity/cancellation/recovery interact. Usage: configured usage role, isolated roots, no personal topics or new model downloads. Run engineering, relevant/full backend/web tests, lint/format and production build. Raw evidence belongs under ignored `.local/verification/reports/retrieval-tools/`.

## Discussion and validation owners

- Tanmay: agree this is a native-protocol learning increment; immediate search capability already exists.
- Tanmay: consent covers selected read-only lookup; interrupt-based approvals remain a separate responsibility.
- Tanmay: accept capability-selected JSON compatibility and no post-failure native retry.
- Coder: establish actual installed capability/stream shape, model behavior, packing/label/image contracts before integration.
- Reviewer/tester: independently validate bounds, privacy, lifecycle and real useful-search proof.
- Coordinator: incorporate discussion into dated decision notes; reports are proposals until then.

Scope excludes neighbouring-chunk tools, repeated search, scope expansion, autonomous tools, graph-step resume and compaction. Revisit transport recommendation if installed-model probes fail or overhead/quality undermines learning/product value. No application tests were run by design; research's separate report records its own checks.
