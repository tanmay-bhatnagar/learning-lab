# General message reprocessing research — 29 October 2026

Separate coordinator record of the configured research agent (Sol High), which acknowledged the complete Code policy and research skill. Research is in progress; this checkpoint preserves verified repository findings before the final research/design handoff. The user authorized research and design, followed by discussion, not application implementation. Base: `df3e9da` on `dev`. Raw assignment context remains ignored under `.local/verification/reports/message-reprocessing/`.

## Established scope and unresolved decisions

The next feature permits a fresh answer to any selected prior question, completed or interrupted/failed, with added/removed document selection. Active generation stops before a replacement attempt. It is an explicit new model request through the existing local gateway and LangGraph workflows, not automatic generation or lost-token continuation. Question text editing, answer-version/history behavior and the precise historical/current context policy still require discussion. No product decision is inferred from these preliminary findings.

## Verified research checkpoints

Research traced [operation validation and publication](../../../services/api/lab/chat_operations.py): accepted user turns have unique turn IDs and each operation can link one assistant. Reusing an existing turn ID for same-turn answer versions is not currently accepted. This is a storage/projection compatibility decision, not another ordinary assistant append.

[History projection](../../../services/api/lab/chat_session.py) includes the saved messages, including prior answers and later discussion. Current file selection affects fresh attachment/retrieval planning, not deletion of historical document-derived messages. Therefore changing PDFs alone cannot isolate regeneration of an earlier question from its old answer or subsequent discussion.

[Chat admission](../../../services/api/lab/workflows/chat.py) uses its loaded session for both prompt construction and subsequent full-session persistence. A proposed earlier-question prompt must have a separate pure history projection; truncating that shared persistence session could delete later history when existing writers run. Research recommends keeping publication authority separate from the selected request context.

[Browser stream transitions](../../../apps/web/src/state/chatStream.ts) optimistically add messages without durable operation IDs. Stable per-message actions need a canonical history refresh or additive identity delivery rather than guessed array-index identity. Imported summary/prerequisite snapshots use the user role but are generated-context records, not questions, so selectors must exclude them. Branching by raw-copying old records to another conversation is unsafe because import identities and diagnostic scope are conversation-bound.

Current approved topic progress and proficiency are reloaded independently and may reflect later learning. Re-answering an earlier question with those current inputs is not an exact historical replay. The final research must distinguish that limitation from the separate choice of which conversation messages are admitted.

## Pending research and next owner

Research is comparing append-at-end, same-turn answer versions and conversation branches, including source/history semantics, stable targeting, idempotency, cancellation, legacy data, learning-memory consequences and small validation gates. The coordinator will save the completed research before assigning design and explain its findings in chat. No application code, live model, personal topic or personal CV has been used in this planning checkpoint.
