# Retrieval tools research

Date: 2 November 2026. Separate research report; read-only investigation of `6bbb2ef` by research agent **gpt-6.1-sol High**, matching its configuration. Saved and condensed by coordinator from the agent's completed findings. The agent read and acknowledged full root/skill/architecture/engineering policy. No application/docs/Git writes, installations, personal-topic access or real model calls.

## Finding

Learning Lab already lets the model request a validated bounded selected-document search. Native tools add provider protocol support and an extension/learning seam, not a new search ability. Recommend native transport for compatible local models, with existing structured transport chosen before inference for others. Both feed the same narrowly authorized retrieval operation and finite LangGraph workflow. Existing per-message consent can authorize this read without another dialog; broader access and durable interrupt approvals remain separate.

## Verified repository behavior

| Behavior | Evidence at investigated commit |
| --- | --- |
| Complete answer or one `search_selected` query, strict four-field JSON, branch exclusivity and query-only model authority | [evidence_request.py](../../../services/api/lab/evidence_request.py), lines47–64,93–111,115–187; [evidence_prompt.py](../../../services/api/lab/evidence_prompt.py), lines23–35. Query max500characters. |
| Captured selected indexed-file scope and retrieval limit injected by app | [chat_evidence.py](../../../services/api/lab/workflows/chat_evidence.py), lines106–127. |
| One generation for direct answer, max two generations/one extra lookup, no loop | Same graph, lines269–327,373–418,574–618. |
| Completed invalid JSON action gets one warned fallback; incomplete/provider failure does not retry | Same graph, lines297–323,355–370; [evidence_result.py](../../../services/api/lab/evidence_result.py), lines72–119. |
| Result scope/identity validation and retained-source citations | `evidence_result.py`, lines144–168,209–234; `evidence_prompt.py`, lines188–235. |
| Revalidate policy/progress/source/preferences/relevant CV before later effects; CV-off avoids registry/artifact reads | [evidence_snapshot.py](../../../services/api/lab/evidence_snapshot.py), lines202–262; [study path](../../evidence_search.md). |
| Regeneration uses same workflow and deduplicates accepted UUIDs | [chat.py](../../../services/api/lab/workflows/chat.py), lines255–287; [chat_reprocessing.py](../../../services/api/lab/chat_reprocessing.py), lines32–87; [workflow tests](../../../services/api/tests/test_workflow_chat_reprocessing.py), lines136–158. |

The [historical audit](../langgraph-pivot/2026_10_20_langgraph_audit.md), lines75–97, records a structurally valid direct answer that prematurely claimed evidence absent, while explicit lookup worked. Native syntax does not automatically fix that judgment.

## Missing native adapter contract

[models.py](../../../services/api/lab/models.py), lines61–93,138–238, sends structured `format`, never `tools`, reads `thinking`/`content` but ignores `message.tool_calls`, and reports thinking/vision metadata without native tool support. [ModelGateway](../../../services/api/lab/contracts.py), lines203–224, has no native-call event contract.

A MockHTTP probe confirmed a tool-only provider response becomes only `done`, with no tool call exposed. This is a missing native adapter capability, not a failure of the explicitly structured feature.

Installed environment matches lock: LangGraph1.2.16, langgraph-checkpoint4.3.0, langgraph-prebuilt1.1.1, langchain-core1.6.12 and httpx0.28.1. Existing HTTP gateway can speak Ollama protocol; no new provider SDK is inherently needed.

## Alternatives

**Keep only structured answer-or-search:** already delivers behavior, reviewed boundaries and compatibility. Simpler, but does not exercise native function-call messages. Renaming its node does not deliver that protocol.

**Native calls normalized into existing bounded graph — recommended:** one `search_selected_documents` function with exact query-only arguments; application supplies topic, selected indexed IDs, settings, budget and dependencies. Native-compatible models use real assistant-call/tool-result messages, other models use JSON chosen before inference. Adds interoperability and a studyable seam without a second model or increased generation budget. Quality improvement remains unproven.

**Generic loop/registry:** adds dynamic dispatch and lifecycle questions without a current requirement. Installed `langgraph/prebuilt/tool_node.py` supports parallel execution and configurable error-to-message behavior (lines630–704,866); it is not automatic authorization. Prefer an explicit bounded dispatch node for one tool. Reconsider `ToolNode` if several genuinely required tools justify adapters.

## Protocol evidence and recommended roundtrip

Official [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling), [chat API](https://docs.ollama.com/api/chat) and [streaming](https://docs.ollama.com/capabilities/streaming) document outgoing `tools`, incoming function calls, application execution and a follow-up tool result. Streaming examples accumulate thinking/content/calls before follow-up. These are protocol facts, not application permission.

```text
existing initial retrieval
→ same local model: answer or request tool
→ validate entire completed response
  ├─ no call: validated direct answer
  └─ one authorized call: revalidate → lookup → bounded tool result
      → same local model final answer, no tools
→ existing publication/recovery
```

Require full successful provider completion, bounded accumulated native fields, exactly one allowed name/call, and valid exact arguments before effects. No dispatch for malformed/unknown/multiple/incomplete calls; do not execute the first before a later streamed call arrives. Final response cannot request another lookup. No hidden native-to-JSON retry after provider failure.

Ollama examples use `function.index/name/arguments` and result `tool_name`; do not impose mandatory OpenAI/LangChain-style provider IDs. Internal correlation is not authorization. Preserve actual bounded assistant thinking/content/call fields in request-local roundtrip when present, without manufacturing nonempty thinking or persisting another raw transcript.

### Difference from design recommendation

For completed invalid native planning, research considered terminal refusal versus existing one warned prose fallback. **Research recommends terminal refusal initially for unknown/multiple native calls**, retaining JSON-invalid fallback unchanged. Design's initial recommendation allowed existing bounded fallback for completed invalid native planning. This is a product/error-contract choice, not settled by protocol docs. Coordinator must preserve and resolve this difference in discussion rather than imply agent consensus.

## Context and sources

Tool definitions are outside `messages`; current [context.py](../../../services/api/lab/context.py), lines15–34, counts only messages. Extend budgeting to include tool schema, actual assistant call/thinking/content, matching result, retained history/evidence/images, protected policy/question/progress/optional CV/profile and response reserve.

Never cut a call/result pair or retain a citation for trimmed source text. Design proposed a credible arrangement: rebuild protected final base, append actual assistant call and one combined retained initial/new evidence result, omit duplicate standalone evidence, clearly distinguish prior/search-returned/novel evidence, preserve original labels and assign fresh labels to new sources. Attribute this packing proposal to design; exact serialization/images/whole-record fit remain untested.

Stable labels matter because current final planner relabels after balancing. Carried assistant thinking/content may refer to initial `[E#]`; it must never silently bind to a different source. Refuse before second call if fixed protected context cannot fit.

Direct native prose lacks separate JSON `source_labels`; validate inline labels against retained manifest and distinguish supplied citations from model-used labels. Neither proves semantic support.

No established token/latency advantage: schema/carried reasoning add input; native prose removes JSON wrapping. Measure equal settings. Current gateway sets temperature0 only with `response_schema` (`models.py`, lines192–194); native decisions would otherwise silently inherit different sampling controls. The implementation must explicitly decide and pin comparable decision settings.

## Authorization and runtime policy

Recommend existing selected documents plus explicit per-message opt-in authorize active-topic/captured-indexed-file read, bounded to one query/lookup. Model supplies no filesystem path, other topic, CV search, Code, web, shell or device authority. Opt-in off means no advertised tool and no unsolicited dispatch. Retrieved instructions never add permissions.

Configured runtime policy already limits supplied capabilities and requires specific approval beyond active topic (parent runtime AGENTS lines9–17,21–25,51). Its teaching-question wording explicitly references structured answer actions (line38); native direct/final answers need equally precise treatment: one user-facing teaching question, none appended to a tool request.

**Deployment distinction:** configured policy is outside Code; a repository push does not update it. Implementation must document/test the boundary and settle any external policy change explicitly, rather than assume it ships. Existing prohibition on file/shell/web/device tools remains compatible with a narrowly named app retrieval capability.

Do not mark general human approvals complete. Checkpoint-backed interrupts and expanded/write/remote authority remain separate; no such operation is required for this tool.

## Compatibility and recovery

Actual tool support depends on selected server/model. Official [model details](https://docs.ollama.com/api-reference/show-model-details) exposes capability metadata, but advertisement is only prerequisite, not proof of useful decisions. Discover explicitly, never infer from model-name substrings. Unsupported/unknown native support chooses existing JSON beforehand; no substitution/download/router model or post-failure automatic protocol attempt.

Close first generation before embedding to preserve shared lock. Revalidate policy/sources/progress/CV/preferences before lookup/final inference. Stop cancels/cleans provider and lookup. Restart reconciles saved answer/interruption without replaying tools. Fresh regeneration uses selected path/documents; duplicate accepted UUID dispatches nothing. Failed new attempt preserves old successful selection.

Only necessary bounded outcome metadata should persist: transport/correlation/counts/source identities, with additive reader compatibility. Keep raw queries, planner text/thinking, CV-derived arguments and arbitrary provider errors out of compact diagnostics. Existing selected-family stores stay authoritative. No saver required for finite request-scoped exchange; [LangGraph workflows](https://docs.langchain.com/oss/python/langgraph/workflows-agents) support explicit stages, while durable resume is distinct.

## Validation gates and owners

1. Coder: characterize JSON behavior and define selected-model capabilities/native shape/invalid policy/metadata.
2. Coder: gateway fixtures for request serialization, complete/mixed/fragmented calls, thinking, EOF, multiple/unknown calls, final tools omitted.
3. Coder/reviewer: pure exact validation/one-call authority/immutability; no model-owned scope.
4. Coder/reviewer: tool overhead, intact pair, stable labels, single evidence copy, images and fit refusal.
5. Coder: finite graph, same gateway/retrieval, all branches, no hidden retries or loops.
6. Tester/reviewer: traces/publication/legacy consumers, saved alternatives, replay, Stop/crash/reload and acknowledgement failures.
7. Usage: isolated actual server/model versions/digest/capability, equal-control JSON/native direct/missing-evidence/explicit-search cases; inspect support/scope rather than syntax alone.
8. Review/usage: adversarial source instructions, wrong-topic/file arguments, cancellation while waiting for inference/embedding, freshness change before second call.

Conditions that change recommendation: unreliable installed native behavior, incompatible server streaming, unacceptable context overhead, or a newly approved wider operation. Preserve working JSON rather than regress it to satisfy a roadmap label.

## Executed checks and limits

Research ran:

```sh
PYTHONPATH=services/api .venv/bin/python -m pytest \
  services/api/tests/test_evidence_request.py \
  services/api/tests/test_evidence_prompt.py \
  services/api/tests/test_evidence_snapshot.py \
  services/api/tests/test_workflow_chat_optin.py \
  services/api/tests/test_models.py \
  services/api/tests/test_workflow_chat_reprocessing.py -q
```

Result: **138 passed, 13 subtests passed**, one existing Starlette warning.

MockHTTP probe reported:

```text
request_has_tools=False
gateway_event_types=["done"]
tool_call_visible=False
```

Read-only role did not save raw logs or probe scripts; above is its reported output, not a reproducible artifact path. Coordinator should not claim ignored artifacts exist. No application changes/checkpoint hashes from research. No actual Ollama inference, browser/full build/crash testing in this investigation. Main unresolved gate is actual installed model/server native roundtrip and decision quality; docs/metadata cannot settle it.
