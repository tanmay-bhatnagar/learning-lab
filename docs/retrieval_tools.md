# Native selected-document retrieval — study path

Implemented 1 December 2026 on the existing request-scoped LangGraph chat workflow. Start with [answer-or-search](evidence_search.md) for shared source contracts. The [research](reports/retrieval-tools/2026_11_02_retrieval_tools_research.md), [design](reports/retrieval-tools/2026_11_02_retrieval_tools_design.md) and [implementation checkpoints](reports/retrieval-tools/2026_12_01_retrieval_tools_implementation.md) preserve alternatives, independent findings and validation limits.

## Behavior

With **Allow extra search** off, ordinary chat remains one retrieval pass and one answer generation. With it on, the server checks the selected local model's explicit tool capability before admission. Supported models receive one native Ollama function; unsupported or missing capability selects the existing JSON decision. Failed discovery is an actionable rejection, not a silent downgrade. No model-name guessing, substitution or hidden native-to-JSON retry.

The same local model answers or requests `search_selected_documents({"query":"…"})`. Application code validates the completed response, authorizes captured scope, runs one lookup, and returns the actual assistant call plus a `role:tool` result. The final call advertises no tools. Maximum two generations and one extra lookup remain.

This adds native protocol support and an extension seam to study. JSON decisions already provided search; answer quality, latency and token improvements are unproven. [Official Ollama documentation](https://docs.ollama.com/capabilities/tool-calling) and actual installed Qwen roundtrip evidence informed the protocol; application validation remains authoritative.

## Read the modules in order

1. [retrieval_tools.py](../services/api/lab/retrieval_tools.py): single schema, strict answer/call parsing and pure authority checks. Model arguments contain only a bounded query; app supplies topic/files/limits. Optional call ID, `type:function` and `function.index` provide correlation, never permission. Existing source-marker/query validation is reused.
2. [models.py](../services/api/lab/models.py): selected-model capability lookup/recheck, outgoing `tools`, internal `tool_calls`, explicit assistant-role checks and response bounds. Native planning/follow-up use temperature0. Existing gateway and generation lock remain; no new model engine.
3. [context.py](../services/api/lab/context.py) and [chat_prompt.py](../services/api/lab/chat_prompt.py): serialized tool definitions/framing count toward fit; protected tail messages stay intact. Gateway checks actual assembled requests again. Estimates remain conservative rather than exact tokenizer counts.
4. [evidence_prompt.py](../services/api/lab/evidence_prompt.py): native instructions, stable source labels and final packing. Tool result contains retained initial/new evidence once; whole records are dropped in priority order to fit. Policy/question/current profile/progress/opted-in complete literal CV and actual call/result remain protected. Images/citations align with retained records.
5. [evidence_result.py](../services/api/lab/evidence_result.py): bounded complete-response collector. Planner text/thinking/calls stay request-local; partial responses never dispatch.
6. [chat.py](../services/api/lab/workflows/chat.py), [chat_evidence.py](../services/api/lab/workflows/chat_evidence.py) and [chat_stream.py](../services/api/lab/workflows/chat_stream.py): admission captures transport; finite LangGraph stages own decision, authorization, lookup, merge/fitting, final generation and publication. Existing stores retain persistence authority.

```mermaid
flowchart LR
  D[Completed decision] --> V{Validate}
  V -->|answer| A[Direct answer]
  V -->|one allowed call| P[Authorize scope and budget]
  P --> L[One lookup]
  L --> F[Revalidate and fit call/result]
  F --> M[Same-model final answer, no tools]
  V -->|invalid native| E[Visible error, no retry]
```

## Authority and failures

The per-message checkbox grants one read of selected indexed documents. Server context supplies topic/scope/settings/allowance; `authorize_lookup` checks before retrieval. Result scope and fresh policy/source/profile identities remain validated. A second modal would repeat this permission; durable interrupt approvals and wider tools remain separate.

All invalid native decisions stop visibly without another generation or lookup. Failed/oversized/incomplete provider streams also stop. Existing JSON-invalid warned fallback is unchanged. The final model cannot gain another lookup by emitting an unsolicited call.

Native direct answers use inline references rather than JSON declarations. Additive `retrieval.tool_transport` (`native`/`structured`) and `inline_source_labels` describe provenance; strict `evidence_search` v1 remains unchanged. Supplied citations mean retained input, not proven support. Raw queries/tool transcript/planner thinking never become saved conversation turns.

Regeneration preserves prefix isolation and request UUID replay; failed candidates preserve prior selection. Duplicate replay/version selection make no model calls. Stop cancels; restart reconciles saved results/interruption without tool replay. Unsaved lookup output may be lost. No saver or durable graph-step resume was added.

Full configured runtime policy remains loaded and protected. Native feature instructions place teaching questions in user-facing answers, never tool requests. Policy may live outside Code: repository pushes do not deploy external policy edits. This increment does not modify the parent runtime file.

## Verification

Use isolated synthetic topics. Tests cover direct/search/error calls, exact arguments, bounds, fit/source identities, JSON compatibility, regeneration/replay and real ASGI disconnect cleanup. Actual installed Ollama/Qwen plus Docling public-API proof demonstrates native search/final answer. See dated notes for final gates and browser/review evidence. Transport correctness and image assembly do not establish model judgment, real visual comprehension or universal extraction fidelity.
