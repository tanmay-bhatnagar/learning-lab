# Retrieval tools implementation checkpoints

1 December 2026. Coordinator record; separate from the preserved 2 November research/design proposals. Tanmay approved implementation after agreeing compatibility selection and visible rejection of unknown/multiple native calls. Scope remains one selected-document read, same local model, max two generations/one extra lookup, no broader tools or durable interrupt approvals. All invalid native decisions will fail visibly without another generation; existing JSON-invalid fallback stays unchanged. Local checkpoint commits are authorized; no new remote push authorization is inferred.

## Feasibility and adapter regression

The local Ollama service was initially stopped. Coordinator started an owned `ollama serve` process using the installed executable. Ollama0.40.19 advertises `tools` for existing `qwen3.5:4b-q8_0` (digest8722f47c2791e6554c3244d2444b433c6241eed92d2093b53ef105626a6dcb36). A bounded synthetic streamed request produced `search_selected_documents` with query-only arguments; the same model accepted the actual assistant call plus `role:tool` result and answered calibration42. Provider shape includes optional outer `id` and inner `function.index`. These correlate calls; they do not grant authority.

Raw script/output: ignored `.local/verification/reports/retrieval-tools/native_probe.py` and `native-probe-2026-12-01.json`. No personal topic/CV, downloads or new model. This establishes protocol feasibility, not useful autonomous query selection or full app behavior. Installed-model usefulness, actual context packing and lifecycle remain later validation gates.

Coder5 (Luna Medium) owns adapter/contracts tests; coder4 (Luna Medium) owns pure tool schema/validation. Both acknowledged full mandatory policy. Coordinator owns prompt/graph integration, documents and shared Git. Native support uses explicit selected-model capability rather than model-name inference; this preserves unknown/unsupported JSON behavior and avoids a hidden failed-native retry. Generic agent/registry remains unnecessary for one scoped operation.

Adapter RED: five tests fail for missing support method/tools keyword and ignored unsolicited calls;19 existing tests plus13subtests pass. Exact command: `.venv/bin/python -m pytest services/api/tests/test_models.py -q`. Failures intentionally precede implementation; full app/build not run at this checkpoint. The following repair must preserve local/remote/vision/thinking/lock controls and count schema overhead.
