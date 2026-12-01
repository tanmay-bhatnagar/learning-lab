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
| Workspace/settings | Topic goal, model/thinking/context/parser settings, reload, two-topic isolation | Passed synthetic topic/goal/model settings and reload; cross-topic API isolation verified |
| Ingestion/originals | Docling and alternate converter, invalid/duplicate uploads, diagnostics, byte/hash preservation | Passed Docling indexed, MarkItDown/AnyDoc unindexed, invalid header/name rejection; original SHA equal |
| Grounded chat | Selected source answers, question spanning two sections, unsupported question/limitation, citations and physical pages | Passed two-section 80-token calculation, saved source/page links, honest missing latency |
| Context boundaries | Selected/unselected files, context-fit errors, full runtime policy, safe topic/path denial | Passed protected-context 422 without saving, policy delivery and cross-topic file/chat 404; broader fault tests targeted |
| Native/JSON retrieval | Opt-in off/on, finite native search, unsupported-model compatibility through isolated fixtures, truthful source/attempt outcomes | Passed real native direct and one-lookup branches; compatibility/privacy/disconnect use targeted tests |
| Learning dialogue | One relevant question, constructive follow-up without grades, no automatic proficiency mutation | Constructive correction/no auto proficiency writes passed; single-question/model capability guidance unreliable (Q1/Q2) |
| Document map | Explicit outline/sections/source inspection; full-section summary, Stop, previous result retained, import to selected existing chat | Passed explicit map, full-section summary, Stop retaining prior result and immutable main-chat import; no-model gap R1-06 |
| CV/profile | Shared synthetic CV original filename/duplicates/rename/reuse, prerequisites blocked without CV, per-requirement familiarity, manual proficiency topic | Passed CV naming/duplicate/rename/reuse/prerequisites/per-requirement/manual entry; valid rename batch failed R1-02 |
| CV context | Optional full literal extracted text on/off; current proficiency context without unnecessary CV reinjection | Passed full extracted-text inclusion on/off with token accounting and shared CV reuse |
| Conversations/versions | Default/named histories, edits/doc changes, old/new continuations, Stop, stale inputs, composer preservation, no-inference version selection | Passed default/named histories, regenerate Stop/incomplete/version selection/composer preservation; R1-17 stale notice |
| Progress | Editable Markdown/JSON synchronization, compact context, selected-range draft/save, stale provenance, topic sharing/isolation | Passed Markdown synchronization, explicit selected-range draft/save/reload and topic isolation; restore revision gap R1-01 |
| Failures/recovery | Failed generation, disconnect/Stop/unmount, restart, explicit Regenerate, duplicate requests/lost acknowledgements, leases released | Passed actual Stop/reconciliation and targeted fault/replay tests; whole-process restart pending repaired push |
| Architecture/contracts | Pure domain decisions, I/O boundaries, typed validation, compatibility and stored identity, no bypasses/test-only branches | Reviewer production-boundary probes complete; batch repairs and full static gates pending |

## Bug ledger

Round1 discovery is complete with no fatal blocker. The batch below is authorized for repair; application repairs begin after red regression checkpoints. Discovery was active. Each confirmed issue will have an ID, severity, trigger, expected/actual behavior, evidence, owner, repair batch/checkpoints and restart result. Keep observations, uncertain concerns, known expected test failures and confirmed defects distinct. Nonfatal reports accumulate until the round is complete; a fatal blocker is explicitly labeled before immediate intervention.

## Check/push policy

Baseline source is unchanged since final native-tool verification:3488backend tests+31subtests,898frontend passes, existing skips/xfails recorded in that feature's notes. This is prior evidence, not a fresh acceptance result. Re-run relevant regressions per repair and the required full/static/build gates for completed batches. Inspect staged diffs and all outgoing commits for generated/private/unrelated material.

`git fetch origin` found no divergence and31local commits ahead of origin/dev at start; current native-tool/docs history is already in small checkpoints. User now explicitly authorizes normal remote pushes of completed batches. No force push or main merge/release. After each green milestone push `dev`, restart the isolated app, record actual retest outcomes and gather the next batch. Exact acceptance commands, commit hashes, push acknowledgements and limitations will be appended as evidence arrives.


## Round1 findings and decisions

Separate raw role reports remain ignored: `backend/2026_12_01_backend_round1.md` (Reviewer3), `frontend/round1-frontend-review.md` (Reviewer4), and `round1-api-handoff.md` (Tester6), all under `.local/verification/reports/r1-acceptance/`. This committed note consolidates their findings and the coordinator's Chrome journey; it is not a second independent experiment. Original runtime artifacts remain in `.local/verification/20261201-220805-eb938de9/`.

| ID | Severity | Trigger / observed defect | Repair owner / group |
| --- | --- | --- | --- |
| R1-01 | P2 | Coherent restored progress pair reuses revision high-water; stale writer succeeds | Coder7 / backend state |
| R1-02 | P2 | One valid final proficiency batch reuses a renamed label or swaps labels; intermediate validation rejects it | Coder7 / backend state |
| R1-03 | P2 | Late mount profile GET overwrites successful CV upload | Coder8 / profile recovery |
| R1-04 | P2 | Saved manual addition with lost acknowledgement duplicates after Reload | Coder8 / profile recovery |
| R1-05 | P2 | Conflict Reload retains untouched stale proficiency fields and retry overwrites concurrent changes | Coder8 / profile recovery |
| R1-06 | P2 | Generate summary enabled without model; click silently does nothing | Coder9 / UI controls |
| R1-07 | P2 | Modal focus remains on or escapes to background | Coder9 / UI controls |
| R1-08/09 | P3 | Escape does not close idle new-topic/file-preview dialogs | Coder9 / UI controls |
| R1-10/11/12 | P3 | Inspect omits filename; current workspace/topic lack accessible state | Coder9 / UI controls |
| R1-13 | P3 | New topic/goal/conversation labels accept forbidden control characters | Coordinator / input boundaries |
| R1-14 | P3 | New CV/proficiency fields accept control characters; strict writes must preserve legacy readers | Coder7 / backend state |
| R1-15 | P3 | Extra-search failed trace reports generic generation rather than actual last stage | Coordinator / diagnostics |
| R1-16 | P3 | Tokenizer parity script reports ok when provider counts unavailable | Coordinator / diagnostics |
| R1-17 | P3 | After stopped regeneration successfully refreshes history, notice still says Checking | Coordinator / UI status |

Backend probes and frontend actual-hook deferred-response tests reproduce these defects. Coordinator additionally reproduced R1-02, R1-07/09 and R1-17 in Chrome. Existing expected failures are outstanding defects, not passing acceptance cases. Earlier bug-audit scope deferrals are superseded by this explicit acceptance repair authorization; legacy read compatibility still applies.

### Decision path before repairs

**State integrity (Reviewer3, Coder7).** The durable progress revision log must make a restored file distinguishable from previously served content. Assign a revision above the log high-water, rather than reuse it; reserve before publishing. For proficiency, validate the complete final batch rather than additions-first or updates-first: both sequential orders reject some valid label swaps. Preserve IDs, provenance, CAS and a single atomic saved revision. Tightening new-write controls must not make existing saved learner records unreadable; use strict write validation separated from compatible reads. Red tests and existing production-boundary probes establish the failure; implementation and restart validation remain pending. Reconsider if an existing stored format requires an explicit migration rather than compatible reads.

**Profile recovery (Reviewer4, Coder8).** Cancel/invalidate stale reads rather than block upload until a mount read finishes. Preserve field-level edits across reload rather than overlay whole stale rows: the latter silently changes fields the learner did not touch. Reconcile an ambiguous saved manual addition only with exact validated fields and manual provenance; fuzzy label matching can merge unrelated records. Explicit unresolved recovery is preferable to guessed identity. This introduces reconciliation logic but keeps normal overlap usable. Tests must prove lost acknowledgement and concurrent changes, not just successful saves. Root will exercise the actual panel after restart.

**UI controls (Reviewer4, Coder9).** A small shared modal lifecycle hook fits the existing effects/components boundary; a native-dialog migration changes more markup/browser behavior. Whichever implementation is selected must prove focus entry/trap/restore and idle Escape without cancelling an active create unexpectedly. Summary no-model failure must be actionable; enabling a no-op is misleading. Semantics should identify selected items and file destinations without new product features. Exact hook implementation and real keyboard behavior remain pending.

**Diagnostics/status (Coordinator).** Use already-recorded workflow stage for failed traces, distinguish unavailable/partial/mismatched parity from verified equality, and change the Stop notice after confirmed canonical refresh. These are bounded truthful-state corrections, not a new recovery mechanism. Keep failed-refresh guidance and private planner boundaries. Existing xfails and actual stopped-version journey provide sufficient evidence; no external version claim needs new research.

### Round1 runtime coverage and model observations

Tester6 used actual Docling, MarkItDown, AnyDoc and `qwen3.5:4b-q8_0`; coordinator used Chrome against the same isolated server. Passed: topic/goal/settings and conversation persistence/isolation; exact original PDF SHA-256 preservation; duplicate CV filename refusal and renamed upload; shared CV reuse with per-conversation full extracted-text inclusion on/off; explicit prerequisites and per-requirement answers/manual skill; grounded two-page 100−20=80 answer/citations; honest missing-latency answer; direct and one-lookup native extra-search branches; invalid PDF/context-overflow/no-selected-search refusal without appending a turn; map/section summary generation and Stop retaining prior result; immutable main-chat import; generation Stop and saved version selection without inference; editable progress Markdown/JSON synchronization and explicit draft/save/reload. Whole-process restart is deliberately pending the repaired push. Injected transport/fault/legacy cases rely on targeted test evidence rather than claims of real process crash simulation.

The original two-page synthetic PDF remained SHA-256 `de83ba9df4c6c3bf052abfb263063d02ae6b1ea4133f556d522f117399b8331a`. No personal learning data was used. The actual file-picker tool refused local-file access; upload used the production HTTP endpoint, then browser controls drove the resulting ready file. This is not proof of native chooser interaction.

**R1-Q1/Q2 model quality:** six of eight API replies and two coordinator learning replies did not follow the one-question teaching convention consistently; one continuation suggested unsupported external operations. Full runtime policy was actually included, and no tool/access leak occurred. Correct citations and arithmetic do not establish general semantic correctness. Coordinator will evaluate a bounded chat-prompt reinforcement respecting user opt-out, without extra model calls, output rewriting, grades or quiz mode; prompt regression tests can verify dispatch only, and actual-model retests must report residual variability honestly. This does not authorize a structural model/streaming redesign merely to force compliance.


## Repair checkpoints — continued 2 December 2026

The usage-limit interruption preserved all owned work and the same isolated services/data. Coders resumed their original path ownership rather than starting another design effort. Red checkpoints: `d291209` profile recovery (22 pass/3 intended fail), `b03f8f4` backend state/compatibility (198 pass/8 intended fail), `8ecb5f6` input/diagnostics/Stop (116 backend pass/12 intended fail/1 skip, 16 web pass/1 intended fail), `19f5ffc` accessibility/no-model (3 pass/8 intended fail). These checkpoints deliberately preserve failing intermediate states.

Coordinator diagnostic implementation `497e0f6` passed127 backend cases but exposed a trailing-C1 goal input removed by normalization. Repair `078da34` validates raw new metadata before trimming:133 targeted backend pass/1 skip,17 reprocessing hook pass; additional metadata-only check74 pass and parity coverage16 pass/1 skip. Parity statuses now distinguish unavailable, partial and mismatch; one failed comparison dominates partial coverage. Error traces retain deciding/searching/answering, and successful stopped-version reconciliation no longer says it is still checking. Full-suite/restart evidence is still pending; these checks establish bounded repairs, not completed acceptance.


Backend implementation `f236fcc` passed248 focused checks; integration review then found two unchanged-legacy-field mutation paths still invoking strict new-write rules. Regression checkpoint `31d1831` preserved both failures, and `fcf8734` closed them with250 progress/profile/store checks plus owned Ruff/style checks passing. This extends the original compatibility decision to edits, not merely reads; no format migration or original rename was introduced.

UI implementation `b29fb5a` passed54 accessibility, no-model, workspace and summary checks plus owned Prettier/ESLint. The selected no-model branch is an immediate visible refusal after clicking Generate, using the existing summary error state; the earlier disabled-button candidate was not selected because it required spreading model availability into another component/App contract. This preserves the action's existing contract while removing the silent no-op. Shared hook effects own focus/keyboard lifecycle, file-specific labels and selected state expose meaning without a markup migration. Actual Chrome and embedded PDF focus remain unverified at this checkpoint.

Profile WIP `4006178` preserves the original three repaired witnesses, per-field baseline reconciliation, exact new-addition identity and visible same-field conflict warnings. Its46 passing/2 failing focused checks identified ordering and asynchronous test adoption details. Coordinator review added failed-upload/mount-read and baseline-convergence/later-reload cases before green completion. These are part of the collected repair group, not a new user feature. Coders own repairs; independent reviewers5/6 (explicit Sol High for recovery/concurrency/contracts) inspect complete callers; coordinator owns full suite and actual restarted use.


### Independent closure and second repair pass inside the batch

Reviewer5 found that omitted-field legacy tests did not match the browser, which resubmits unchanged manual concepts. Exact editor-shaped regression `70a71f5` failed four cases; `5fc8932` compares submitted fields with canonical saved text, preserving exact unchanged values while rejecting changed invalid text.318 focused checks passed. Reviewer5 independently closed the finding with262 rule/API tests plus production GET→PUT/PATCH probes: one revision/identity preservation, changed-invalid400, stale409 and byte-preserving rejections. No remaining confirmed backend findings in this scoped review; arbitrary power-loss/storage interleavings remain unexhausted.

Frontend checkpoint `f557471` passed50 focused checks and build. Reviewer6 then found two remaining related P2s, superseding the earlier claim that convergence was fully established: **R1-05b** the real panel never adopts the reconciled baseline, so later reload resurrects a converged edit; **R1-04b** raw draft versus trimmed submitted concept breaks lost-ack matching and offers no discard on that collision. The domain convergence test manually threaded returned edits, unlike the component. Independent actual-hook/panel probes in `.local/verification/reports/r1-acceptance/frontend/closure/` reproduce both. Coder8 owns one repair group: tracked lifecycle regressions first, then a real reconciliation transition and comparison against the canonical submitted fields, with explicit ambiguity recovery. Fuzzy concept matching remains rejected. Merely making the utility return the right value is insufficient; integration must consume that transition. Root owns follow-up real browser closure.

Broad checks at the pre-final backend snapshot passed3520 backend tests+31 subtests/2 skips and914 frontend tests. Engineering, Ruff, Python formatting, frontend Prettier/ESLint and build passed; final backend rerun is active after the exact-equality repair. The isolated helper with tracked synthetic runtime policy passed proxy health, topic creation, MarkItDown extraction and original preservation; artifacts remain `.local/verification/20261202-021140-8718c5bd/`. These are dated/snapshot-specific results, not proof that the two just-found lifecycle failures are repaired.

**Model-quality decision:** current runtime-policy guidance and source/tool restrictions are delivered; the representative Qwen failures persist as known limitations also observed in earlier conversational-check work. A speculative prompt wording change would not demonstrate reliable teaching or capability guidance. No extra inference, compulsory assessment mode, grading or answer rewriting is introduced in this acceptance batch. The earlier proposal to evaluate a reinforcement is not presented as a completed experiment; stronger model/settings comparison remains a separate bounded validation option. Q1/Q2 stay explicitly open model-quality limitations, not silently green acceptance rows.


### Final repair and pre-push gates

Actual lifecycle regressions `0d12acf` preserved43 passing/2 failing panel/hook cases. Implementation `dc8f818` moves draft lifetime to `useProficiencyDrafts`: a guarded semantic incoming-data transition adopts the pure domain reconciliation result. Render-only projection was disproved by the component probe; an effect-driven alternative adds repeated synchronization under unstable arrays. The selected guard stores incoming snapshots in state, uses semantic equality (not data refs or identity assumptions) and drops converged intent before a later reload. Backend trimming is the only canonicalization used for matching new manual drafts; comfort/provenance remain exact and matching must be unique. Fuzzy identity remains rejected. Every unresolved temporary draft has an explicit discard action, verified in `31c32ff`. No dependencies, persistence migration or application capabilities were added.

Final pre-push gates: **3525 backend tests+31 subtests passed,2 skipped**, **918 frontend tests passed across77 files**, no remaining expected failures. Engineering, full Ruff check/Python formatting, strict tooling imports, full frontend ESLint/Prettier, strict TypeScript and production Vite build passed. Installed-library deprecation notices and existing bundle-size advisory remain warnings, not application test failures. Raw logs: `full-backend-final.txt`, `full-web-final.txt`, `build-final.txt`, `format-web-final.txt`, `lint-web-final.txt` under the ignored acceptance folder. Outgoing path/history inspection found no private runtime roots/model weights or credential signatures. These automated gates do not replace post-push restart and real use; that phase remains pending.


Reviewer6 closed the whole-row convergence and canonical lost-ack cases after `dc8f818`, but found **R1-05c**, partial-field convergence: a note equals saved text while comfort remains dirty; reverting comfort and later reloading could resurrect the old note. The prior field-level claim was therefore incomplete. Coordinator took the bounded follow-up inline after worker handoff, preserving both pending-comfort and explicit-revert failures in `2cafa2f` (19 pass/2 fail). `6ae301c` advances each converged field's own baseline independently and normalizes local edits through the same pure merge before storing them. Keeping historical row intent until all fields converge was rejected by those actual-panel witnesses.56 focused checks now pass, including both variants; final frontend gates/reviewer closure are rerunning. No backend/API format or new feature scope changed.


**Independent closure before first push:** Reviewer6 closed `6ae301c` with10 independent tests across2 files, including the actual panel, all six ordered pairs of converged/pending fields, later changes, local cancellation and unchanged caller inputs. Earlier frontend findings and stable modal/summary/Stop checks remain closed. There are no remaining confirmed software findings from this discovery/review batch. Final gates now include920 frontend tests (superseding918), with full ESLint/Prettier/type/build green; backend3525+31 subtests/2 skips is unchanged and green. This is permission to proceed to the already authorized normal `dev` milestone push and preserved-data restart, not an assertion of completed runtime acceptance. Q1/Q2 model-quality limits remain open.
