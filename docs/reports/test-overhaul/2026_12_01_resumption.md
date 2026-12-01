# Testing overhaul — resumed implementation

Date: 1 December 2026. Coordinator record continuing the four separate handoffs in this folder. Existing dated handoffs remain historical evidence; this note records new checkpoints and verification. No remote pushes, dependencies, real network/Ollama or personal data are authorized for this task.

## Scope and choices

The clean starting commit was `55e2e84`. Three Luna Medium coders own separate chat, platform and map/profile test areas; coordinator owns journey tests, integration and Git. All read root policy and role procedures. Existing repository contracts and recorded mutation evidence suffice for the initial work; no fresh external API assumptions are needed.

Continue documented TODOs rather than restart the audit. Preserve strict xfails for design decisions, especially saved-data control-character compatibility, progress backup revisions, label swaps and stored pages. A timeout in mutation testing is failure evidence, not proof of a useful assertion; equivalent mutations must be labeled separately. Mutation edits occur only in disposable worktrees with raw specifications/logs ignored under `.local/verification/reports/test-overhaul/`.

## Checkpoints

- `cbb839f`: coder3 completed prerequisite admission exact refusal assertions and restored direct `recover_file_state` behavior coverage. Removed redundant no-model-call test because existing successful admission test checks the same invariant. Focused file10passed; coordinator Ruff/format pass. Chosen exact domain/HTTP outputs expose wrong refusal causes rather than merely matching an exception class.
- `e44610f`: coordinator added deleted retrieval-index and native-artifact journeys. Baseline six journey modules106passed; new cases2passed, Ruff/format pass. Existing corruption sweep damaged bytes but did not delete files. Tests now require exact409 restore guidance for missing index,404 for missing parsed artifact, no recreation/inference and unchanged control-topic views. This is contract coverage, not parser/model quality proof.

Full-suite, mutation/determinism and final integration gates remain in progress. No product behavior changes in these first slices. Known design-level findings remain unresolved rather than silently changing intent.

## Mutation-driven refinements and integration

- Platform coder strengthened real evidence ordering and exact attachment refusal (`5bc5075`), upload limit/refusal/no-new-artifact checks (red `412269f`, green `f0c6856`), and topic/settings route bounds (red `2d97cbc`, green `2cede53`). Legitimate parser artifacts and middleware-level rejection details required correcting test assumptions, not product code. DEL input acceptance remains two additional strict xfails; no saved-record validation change.
- Prerequisite coder added versioned import stale-token/no-write coverage (`7fc6f66`) and exact persisted-before-active-registration attempt (`1d72916`). Tester found a genuine import-chronology mutation survivor; `72fa678` adds its regression (8 validator tests pass). Exact source/response checks remain compatibility contracts, not semantic model evaluation.
- Chat tester executed six current-source mutations. Existing tests killed label/count/revision/context-reset/undelivered-publication changes; a raw retrieval-warning privacy mutation needed new canary coverage (`1ab2251`, focused21pass). An initial query-field mutation was equivalent because query text was absent from records. Raw specifications/results: ignored `unknown_source_labels.txt`, `generation_count.txt`, `revision_guard.txt`, `selected_path_context_reset.txt`, `trace_query_privacy.txt`, `undelivered_saved_complete.txt` in the verification folder.
- Journey historical regressions H2/H4/H5/H10 were assertion-killed (missing index, nonfinite vectors, missing parsed output, hostile filename). M15 originally timed out120seconds; `b4ae425` checks lease release before blocking history reads, then the same mutation fails in1.01seconds. Initial H7/H8/H12 probes survived despite110passing journey tests; improved tests target retained prefix path metadata (`3dc1d68`), malformed marker across line break (`3ee7ef5`) and graph failure after confirmed publication (`ae95389`). Save acknowledgement failure (`ecddd23`) exercises a distinct earlier window and alone did not kill H12.
- Shutdown journey (`891793d`) runs actual lifespan while inference is parked; no time-based correctness assumption. Concurrent accepted-UUID replays return running/completed status with exactly one operation/model request (`cb2f4ea`); initial busy409 expectation was wrong and retained as red `c91c2af` before repair.
- Docling duplicate explicit-path case replaced by environment-canary default-path behavior (red `cb709d4`, green `8b2fef3`,17pass). Source-text scanning was rejected as brittle; actual emitted pipeline options establish the boundary.

Raw journey baseline/mutation/recheck logs and scripts remain ignored under `.local/verification/reports/test-overhaul/`; historical M15 timeout is retained, not counted as assertion proof. All first-pass backend tests completed without hang (3398pass,1failure,15xfail,2skip,24subtests); one stale pre-repair test was collected before settings correction. Frontend896pass/5expected failures and build pass. Final stable-tree backend/static gates still pending. No actual model/network/browser verification is required for the authorized network-free test overhaul; fixtures drive production app/workflow paths.

## Independent review and later gates

Sol Medium reviewer inspected test-only changes and named deletion replacements; no product changes or lost regression coverage found. It identified a cross-phase replay-ID assertion gap, fixed in `4855d8e`, and missing report indexing, fixed in `6c25720`. Suggested parser isolation is implemented in `6d92402`. Launcher readiness now has event/clock-controlled success, early exit and deadline coverage (`83ba375`).

One confirmed review defect mattered: the parity strict xfail initially masked an AttributeError before running the script (`eb40301`). Repair `58d2083` patches the actual local-import dependencies and injects HTTP ConnectError so the real count collector executes. With `--runxfail`, the failure is now precisely `assert 'ok' != 'ok'`, not setup; normal embedding suite10pass/1skip/1xfail. `raises=AssertionError` limits the expected failure. This illustrates why strict xfail alone is insufficient evidence of the intended bug; failure location must be verified.

Journey tests now114pass in normal and reversed file order, and each of the six files passes alone (10/54/4/7/22/17). Raw `journey-determinism.log` records outputs. H7/H8/H12 reruns now assertion-kill all three targeted historical reversions. Each has113passing cases alongside the one intended failure; no hang. All coordinator-owned disposable mutation worktrees were removed.

Final static gates pass: engineering, global Ruff, stricter tooling subset, Python formatting, frontend ESLint and Prettier. Frontend896pass/5expected failures and production build pass (existing bundle warnings). Final backend rerun on updated test tree remains in progress. No remote publication performed.

## Full-suite outcome

The full backend run collected at `58d2083` completed: **3411passed,24subtests,16strict xfails,2skips**, three existing dependency deprecations,241.09seconds; raw `backend-final.log`. No hanging test reproduced. Frontend896pass/5expected failures and build/static gates passed. Later additions are narrowly targeted test-only mutation closures and receive supplemental focused runs; the full-run count must not be presented as a subsequent collection.

Prerequisite verification reconciled30specifications:26valid and4invalid anchors; original19assertion kills/7survivors. Chronology and3API regressions kill4more. One bool/range change is equivalent under minimum1024. Caller analysis of the other2publication survivors found valid-state witnesses rather than assuming equivalence, so final helper regression/rechecks are underway. No completed prerequisite mutation replay timeout is counted as an assertion kill; initial classifier parsing mistakes are preserved in raw logs and reconciled explicitly.

Progress8files each pass3standalone repeats and reversed collected-ID execution (32commands). M46 now fails2busy-lock assertions rather than hanging. Platform changed-file subset115pass/1skip/3xfail forward/reverse and per-file runs are stable. Six chat mutations,7historical journey reversions plus M15, and platform probes are documented separately; no aggregate claim that every possible bug is caught. Historic unidentified S3/S5/S7 cannot be recovered retroactively; fresh explicit mutants replace unverifiable identifiers.

Known design decisions remain strict expected failures or documented questions: control-character validation and compatibility, progress backup revision reuse, opt-in trace error-stage meaning, proficiency batch label swaps, stored section pages and route taxonomy inconsistencies. The parity-script false-success bug now has a verified strict expected failure. These are not silently fixed by this test-overhaul scope.

## Completion and residual decisions

Resumed implementation is complete locally in small checkpoints. The last three test additions (image cap `09a4c85`, vector pool `b4e2025`, publication retry identity `fae3c69`) landed after full-suite collection; **all three complete files pass together:98tests in3.08seconds** (`backend-supplemental.log`). The earlier full-run3411count and supplemental98overlap and must not be added. Final source changes are tests only; no production modules changed.

Publication uncertainty above is **superseded by verified evidence**: valid store state can hold a failed attempt and a completed retry with the same assessment ID. The new witness explicitly passes the production state validator and kills both helper mutations. Final prerequisite sweep:26valid mutants,25assertion-killed,1equivalent bool/range survivor;4invalid anchor specifications excluded. Chronology, busy import, section identity, stale revision and both helper survivors are all closed. Exact specs/raw outputs and corrected summary remain ignored under the verification folder.

Platform image-cap and vector-pool survivors are also closed. Exactly8MiB image bytes are attached, cap+1 omitted; retained citation metadata is independent. A discriminating keyword-rank5/vector-rank6 dataset makes vector-pool expansion change the winner. Both exact mutations now fail their tests, not merely a timeout. `platform-mutations.md` records initial survivors and final closure. The other selected platform probes (RRF, keyword pool, config normalization, atomic storage, engineering alias analysis, excerpt length, gateway tags and fallback bound) were killed. This is selected mutation coverage, not proof that all possible defects are detected.

Independent Sol Medium reviewer confirmed parity repair and inspected all final closure tests with no further findings. Review was read-only; outcomes come from the recorded executions, not inferred from inspection. Earlier claimed publication equivalence was deliberately disproved instead of retained as an assumption.

All task-created disposable mutation worktrees have been removed; pre-existing backend/frontend worktrees remain untouched. Git commits stayed local on dev and no remote push was performed, as the handoffs require. Raw logs stay ignored. User-facing walkthrough delivered baseline, decisions, red/green repairs, real mutation gaps and verification limitations throughout.

Remaining items require explicit product/design decisions already deferred in the handoffs, rather than more automatic test repairs: saved-input control-character compatibility, backup progress revisions, trace error-stage semantics, proficiency label swaps, stored section-page verification and inconsistent missing-resource refusal taxonomy. Expected failures remain visible and strict. No automatic model, parser-quality, browser or real network claims are made by this synthetic test overhaul.
