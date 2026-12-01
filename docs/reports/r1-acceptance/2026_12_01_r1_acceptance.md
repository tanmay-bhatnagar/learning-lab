# R1 acceptance — discovery, repair batches and restart verification

1 December 2026. Baseline `1eff2b9`, clean `dev`. Tanmay authorized thorough use with sub-agents, recording bugs first, cohesive batch repairs, remote push, restart and repeated testing. **Only fatal crashes blocking further discovery justify fixing before the batch is collected.** Small local red/WIP/repair/green checkpoint commits remain mandatory inside each batch; batching bugs does not mean a giant commit. Coordinator owns shared Git and integration.

## Scope and acceptance basis

Use the current Code R1 snapshot/API/architecture and recorded user decisions. The parent ordered R1 plan is historical: grades, automatic summaries, checkpoint resume and compaction do not become requirements from stale wording. Checkpointing is deferred; fresh Regenerate is the chosen interrupted-answer behavior. Broader approval machinery has no current concrete operation to enable. Current graph/model/document boundaries remain enforced.

Round1 collects defects across working flows before repairs. Round2 starts the repaired application again against the same isolated dataset, verifies fixes/persistence and explores further. Continue batch loops until a full scoped pass has no unresolved reproducible software defect; report semantic/model-quality limits separately rather than claiming general answer correctness. Do not make arbitrary product changes merely to call R1 complete.

## Roles and evidence

- Tester6: configured usage Luna Medium; actual isolated browser/API/Docling/local-model journey, records full bug batch, no app edits.
- Reviewer3: explicitly launched Sol High, backend contract/architecture/fault probes, read-only synthetic roots, no model calls.
- Reviewer4: explicitly launched Sol High, frontend async/state/API behavior, read-only isolated reproductions, no browser/model interference.
- Coordinator: scope/coverage, consolidated ledger/learning explanations, later scoped coder assignments, commits/checks/push, restart and closure decisions.

All assignments include the entire root engineering policy and require full root/role skill reading/acknowledgement. High review effort is justified by interacting operation/version/scope/cancellation/publication contracts. A passing test suite alone cannot substitute for real app use; conversely a model's poor judgment is not automatically a software defect.

Raw evidence belongs under ignored `.local/verification/reports/r1-acceptance/` and the launcher's isolated run folder. Never use personal topics/CVs or download models. Coordinator started an owned Ollama process only after confirming11434closed; output goes to the ignored `ollama.log`. Tester owns its own launcher and tab. Restart/cleanup must target only created processes, preserving fixture files for later rounds.

## Coverage matrix

| Area | Required observations | Round1 |
| --- | --- | --- |
| Workspace/settings | Topic goal, model/thinking/context/parser settings, reload, two-topic isolation | Pending |
| Ingestion/originals | Docling and alternate converter, invalid/duplicate uploads, diagnostics, byte/hash preservation | Pending |
| Grounded chat | Selected source answers, question spanning two sections, unsupported question/limitation, citations and physical pages | Pending |
| Context boundaries | Selected/unselected files, context-fit errors, full runtime policy, safe topic/path denial | Pending |
| Native/JSON retrieval | Opt-in off/on, finite native search, unsupported-model compatibility through isolated fixtures, truthful source/attempt outcomes | Pending |
| Learning dialogue | One relevant question, constructive follow-up without grades, no automatic proficiency mutation | Pending |
| Document map | Explicit outline/sections/source inspection; full-section summary, Stop, previous result retained, import to selected existing chat | Pending |
| CV/profile | Shared synthetic CV original filename/duplicates/rename/reuse, prerequisites blocked without CV, per-requirement familiarity, manual proficiency topic | Pending |
| CV context | Optional full literal extracted text on/off; current proficiency context without unnecessary CV reinjection | Pending |
| Conversations/versions | Default/named histories, edits/doc changes, old/new continuations, Stop, stale inputs, composer preservation, no-inference version selection | Pending |
| Progress | Editable Markdown/JSON synchronization, compact context, selected-range draft/save, stale provenance, topic sharing/isolation | Pending |
| Failures/recovery | Failed generation, disconnect/Stop/unmount, restart, explicit Regenerate, duplicate requests/lost acknowledgements, leases released | Pending |
| Architecture/contracts | Pure domain decisions, I/O boundaries, typed validation, compatibility and stored identity, no bypasses/test-only branches | Pending |

## Bug ledger

Discovery is active. Each confirmed issue will have an ID, severity, trigger, expected/actual behavior, evidence, owner, repair batch/checkpoints and restart result. Keep observations, uncertain concerns, known expected test failures and confirmed defects distinct. Nonfatal reports accumulate until the round is complete; a fatal blocker is explicitly labeled before immediate intervention.

## Check/push policy

Baseline source is unchanged since final native-tool verification:3488backend tests+31subtests,898frontend passes, existing skips/xfails recorded in that feature's notes. This is prior evidence, not a fresh acceptance result. Re-run relevant regressions per repair and the required full/static/build gates for completed batches. Inspect staged diffs and all outgoing commits for generated/private/unrelated material.

`git fetch origin` found no divergence and31local commits ahead of origin/dev at start; current native-tool/docs history is already in small checkpoints. User now explicitly authorizes normal remote pushes of completed batches. No force push or main merge/release. After each green milestone push `dev`, restart the isolated app, record actual retest outcomes and gather the next batch. Exact acceptance commands, commit hashes, push acknowledgements and limitations will be appended as evidence arrives.
