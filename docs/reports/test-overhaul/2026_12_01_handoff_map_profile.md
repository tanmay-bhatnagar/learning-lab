# Test overhaul handoff: document map, summaries, imports, profile, proficiency, progress and prerequisites (worker 3)

Status on 2026-12-01: stopped at a user request so Codex can finish. Everything committed below is green. One unfinished edit is saved as a patch (see "Open problems").

## Goal

Make the backend test suite catch bugs automatically for this area. That means:

- Audit the existing tests for relevance and completeness.
- Delete irrelevant tests, but only with a named replacement.
- Write new tests.
- Prove the tests work by running mutation checks.

Area and owned files (all under `services/api/tests/`):

- **Document map and section summaries:** `test_document_map.py`, `test_document_map_store.py` (new), `test_document_maps_api.py`, `test_document_map_summaries_api.py`, `test_section_summary.py`, `test_workflow_summary_admission.py`, `test_workflow_summary_execution.py`.
- **Summary imports:** `test_summary_imports_api.py`, `test_import_path_attachment_api.py`.
- **Profile and proficiency:** `test_learner_profile*.py`, `test_profile*.py`, `test_proficiency*.py`.
- **Topic progress:** `test_topic_progress*.py`, `test_progress_recovery_range.py`.
- **Prerequisites:** `test_prerequisite*.py`, `test_web_prerequisite*.py`, `test_workflow_prerequisite*.py`.

Worker 2 owns `conftest.py`, `fakes.py`, `fixtures/` and `test_regression_round*.py`.

## Rules (keep following them)

- **Commits:**
  - Make bite-sized local commits on `dev` with a `test:`, `fix:` or `refactor(test):` prefix, and list the checks run in the body. Never push.
  - Other workers commit in the same tree, so always commit with an explicit pathspec: `git commit -m "..." -- <exact paths>`.
  - Never use `git add -A`, `git add .`, `git stash`, `git reset --hard`, rebase or amend, and never check out other workers' files. If `.git/index.lock` exists, wait and retry.
- **Mutation checks:** run them only in a disposable worktree outside the shared tree (`git worktree add --detach /tmp/ll-mut-<name> HEAD`). Remove it afterwards.
- **Product behavior:** don't change product intent. Tests describe documented behavior; flag disagreements between docs and code.
  - Production code must have no test-only branches.
  - Only `lab/config.py` may read the environment.
  - Use the error taxonomy in `lab/errors.py`.
- **Bugs:**
  - Obvious and contained: commit a `test:` reproduction, then a `fix:` commit.
  - Non-obvious or design-level: mark the test `pytest.mark.xfail(strict=True, reason="BUG: ...")` and report it.
  - Two known open design items must not be fixed: the proficiency batch, applied sequentially, rejects a label swap with 409; and stored section `pages` are not re-derived on read.
- **Deleting tests:** allowed only if the test is obsolete, a pure duplicate of a named stronger test, or tautological. Record every deletion in the commit body.
- **Summary validation:** `validate_source_markers` (used for saved summaries and import snapshots) must stay permissive. Only `validate_generated_source_markers` is strict.
- **Data and dependencies:** use synthetic data and temporary roots only, and never touch `../Learning/` or `../Profile/`. Use `Path(tmp).resolve()` on macOS, because Store rejects symlinked paths. Add no new dependencies.

## Done: commits in order

### Worker 3 (map, summaries, imports)

| Commit | Change |
|---|---|
| 1229b3a | New `test_document_map_store.py`. Covers 26 map and 22 summary corruption cases, each with its exact `CorruptData` detail and bytes unchanged. Also source failures, attempt transitions, recovery, and identical versus stale rebuilds. |
| d5829c2 | Reads and no-op recovery are proven not to rewrite, by comparing the inode as well as the bytes. **Mis-attributed:** this commit also contains worker 4's staged `apps/web/tests/setup.ts` change (removes an unused `format` import). The content is intended and was not rewritten. |
| 48c032b | Builder cases: skipped heading levels, title preamble, code items, group ownership, pictures and captions, page outline order (Unlocated last), empty document, identity validation, duplicate references, revision changes. |
| 17d0ba3 | Summary API: a 12-case stream and validation failure matrix, event identity matching the saved record, 8 KiB fragments, regeneration identity, request-body 422s, admission refusals with the lock released, empty sections, nested scope, busy topic. Removed 4 weak tests that these supersede. |
| 3b1b79e | Removed 6 workflow tests superseded by the summary API tests (replacements are named in the commit body). |
| fa3953b | Bounded the busy-topic summary request with `wait_for(timeout=5)` so a regression fails instead of hanging. |
| fffbbb8 | Summary imports: exact snapshot content and metadata, once per destination, history and context kept, 8 refusal cases with the file unchanged, versioned v2 path and stale token, a 13-case corruption matrix. Deleted `test_malformed_saved_import_metadata_fails_on_session_read`, a duplicate of the `negative_page` case. |
| 9b851e4 | Outdated-revision 409 versus missing-summary 404, and the busy-topic import refusal. Closes two mutation survivors. |
| 032b7a5 | Map HTTP: exact corruption details on GET, section GET and POST; readiness refusals; topic scoping, replacing an `in {400,404}` check; section read before build; idle, live and busy read-recovery tests. |
| 8f5ff26 | Pure section-summary plan: exact structure, digests and purity, `context_limit` and policy limits, the exact fit boundary, a 10-case malformed-scope matrix, and exact validator reasons. Deleted 2 tests superseded by named stronger ones (see the commit body). |

### w3a (profile, CV and My proficiency): 401 passed, 5 strict xfails

| Commit | Change |
|---|---|
| 72c505a | Pure filename, validation and transition rules (`test_learner_profile_rules.py`). |
| 31d1491 | Reproduction: proficiency rows without `notes` crash chat context and cleanup. |
| 6f03509 | **Fix** in `lab/learner_profile.py`: a missing `notes` field becomes `""`. |
| 5b15d66 | Profile store integrity; refusals leave files untouched (`test_profile_store.py`). |
| 80d853b | Shared CV lifecycle over HTTP (`test_profile_cv_api.py`). |
| 17db304 | Removed 5 superseded CV route tests. The old traversal test never reached the route, because the HTTP client rewrites `../`. |
| 2a77ee8 | Proficiency batch and manual routes with exact refusals (`test_proficiency_batch_api.py`). |
| abf1e8e | Removed 2 superseded proficiency tests: a one-sided capacity test and a misnamed "empty batch" test. |
| 2f497e3 | Removed 3 tautological or duplicate learner-profile store tests. |
| e100e8a | Strict xfail **BUG:** DEL and C1 control characters are accepted in CV names and in concept and notes text. |
| 8a3855c | Full-casefold-equivalent CV names (STRASSE and straße) are refused. |

### w3b (topic progress)

| Commit | Change |
|---|---|
| 1515b91 | Progress store validation and corruption coverage. |
| 0a92474 | Revision allocation log. |
| a3a0959 | Strict xfail **BUG:** restoring both progress files from backup reuses a revision number. |
| c1dad7d | Exact progress HTTP statuses, details and repair flow. |
| 8bd82b9 | Draft wire format, prompt, stream and lock contract (`test_topic_progress_draft_contract.py`). **Mis-attributed:** it swept in another worker's staged web test renames (`citations`, `controls`, `retrievalTrace`, `stream`: `.mjs` to `.ts`). The content is unchanged and was not rewritten. |
| d4b4ba1 | Every mismatched progress-draft selection token is refused. |
| 74a1783 | Draft eligibility for unfinished and recovered turns. |
| 1998d37 | Exact progress chat block and its failure modes. |
| 2f70acc | A running draft blocks saves but not reads. |
| 02c67b7 | Busy-topic checks fail fast (one-second guard); kills redundant-guard mutants. |
| f2acf49 | Reproduction: a FIFO progress lock escapes the error taxonomy. |
| 453a4f0 | **Fix** in `lab/topic_progress_store.py`: refuse a lock file that is not a regular file before opening it. |
| d4f92fd | Fail-fast progress tests that don't depend on burned revision counts. |

### w3c (prerequisites)

| Commit | Change |
|---|---|
| cba7cb1 | Exact prerequisite plan and response validation contracts. |
| 70ada52 | Store transitions and an exact no-rewrite corruption matrix (`test_prerequisite_store_corruption.py`). |
| 9d3855f | Reproduction: CV revocation mid-generation reported as a CV-preview error. |
| 0155d85 | **Fix** in `lab/workflows/prerequisites.py`: compare the active CV before reading its text, so the user gets "The selected CV changed while prerequisites were generating; retry." |
| a60eec1 | New `test_web_prerequisite_generation.py` (55 tests): exact HTTP refusals, event identity, failure publication. |
| 8a0e925 | Deleted 7 `test_web_prerequisites.py` tests. Each named replacement in `test_web_prerequisite_generation.py` was committed and green first. The deletion is complete, not aborted. |
| a8f19dc | Execution publication, cancellation and graph-failure contracts. Replaced the tests that used `time.sleep(2)` and `asyncio.sleep(0.05)`. |

(4f224fc and 0e7fef2 in this area predate this overhaul; they are bug-audit fix 11.)

## Bugs

- **Fixed:**
  - 6f03509: a proficiency row without `notes` raised `KeyError`.
  - 453a4f0: a FIFO or other non-regular progress lock escaped the error taxonomy.
  - 0155d85: CV revocation mid-generation got the wrong refusal reason.
- **Strict xfail, needs a decision:**
  - DEL and C1 control characters are accepted in CV filenames and in concept and notes text (e100e8a). Tightening the rule could invalidate saved records, because the stored-data validators reuse it.
  - Restoring both progress files from backup reuses a revision (a3a0959). Proposed fix: allocate the high-water revision + 1. Mutation M50 applied it, and only the xfail flipped.

## Mutation results

- **Worker 3: 92 of 93 killed.** Harness: `.local/handoff/w3probe/mutate.py` plus `spec_*.json`.
  - Map store and recovery: 29 of 29.
  - Builder: 12 of 12. The old suite missed 8 of these.
  - Summary workflow, publication and route: 16 of 16.
  - Summary imports: 12 of 12, after closing the outdated-revision and `reject_if_busy` survivors.
  - Map routes: 8 of 8.
  - Section-summary plan and validators: 15 of 16. The survivor `limit-bool-ok` (`type() is int` to `isinstance`) is equivalent and can't be detected: `True` is 1, which is already below 1024.
- **w3a: 29 of 30 killed.** The survivor M18 drops the duplicate-name scan inside `register_cv`. It is redundant on macOS, because APFS refuses case- and Unicode-equivalent hard links. The scan only matters on case-sensitive volumes. No test covers it; a fake filesystem would be needed.
- **w3b: M1–M50, 49 of 50 killed, plus M45b.** Harness `.local/handoff/w3b_mut.py`, logs in `w3b_mut_out*.txt`.
  - First-run survivors M19, M38 and M39 are now killed. Closing M19 found the FIFO bug.
  - **M45 ("disconnect does not cancel the draft") survives but is equivalent.** The `finally` block cancels the generation anyway. M45b, which removes both cancel paths, is killed. Leave it unless that code is refactored.
  - **M46 was first "killed" only by a hang.** Since 02c67b7 the busy tests call the endpoints directly behind a one-second guard, and M46 now fails fast. Re-verify once to confirm.
  - M50 is the proposed backup-restore fix described under Bugs.
- **w3c: no mutation checks were run.** This is the top TODO.

## Docs and code disagreements

These are flagged only; none was changed.

1. A corrupt saved map's detail says "rebuild it to continue", but `POST .../map` refuses the same corrupt record with that 500 and leaves it in place. Either the message or the rebuild behavior should change.
2. Generating a summary for an unknown section returns 400 (`InvalidInput` from `build_section_summary_plan`), while reading the section returns 404. The same happens with CVs: select and revoke of an unknown CV ID return 409, but reading its text or original returns 404. The taxonomy says a missing resource is `NotFound`.
3. `SectionSummaryInput` accepts unknown extra fields, while `SummaryImportInput` is strict. The docs don't say either way.
4. Event attempts serialize timestamps with "+00:00", but saved records use "Z". They are equal as instants; clients must parse rather than compare strings.
5. When the source changes during generation, the terminal write fails and the attempt stays `generating` until a later read recovers it as `interrupted` (an existing test pins this). The docs describe recovery but not this path.

Other items from the helpers:

- `expected_revision: true` is accepted as revision 1, because pydantic coerces the boolean.
- An empty `original_name` form field falls back to the uploaded filename.
- The route's `parser not in {...}` check can never run; the schema rejects unknown parsers first.
- `ProfileStore.register_cv` doesn't require a `.pdf` suffix; only the route enforces it.
- An oversized `progress.md` returns 413; it arguably should be `CorruptData` (500).
- NUL characters are accepted in progress notes.
- `docs/topic_progress.md` omits the draft selection fields that `docs/API.md` documents.
- A draft with `context_limit` 1024 is accepted on the wire but always fails the fit check.
- The progress file lock is taken on the event-loop thread.
- `docs/proficiency.md` lists outdated test file names.

## Open problems

- **Unfinished w3c patch:** `.local/handoff/w3c_prerequisites.patch` (admission file only; the shared tree has it restored).
  - It tightens `test_workflow_prerequisite_admission.py` refusals to exact messages and imports `PREREQUISITE_ADMISSION_RECURSION_LIMIT`, which is not yet used.
  - It deletes `test_admission_never_calls_stream_chat`, because other admission tests already assert `model.requests == []`.
  - It also deletes `test_recover_file_state_byte_identical_to_workflow_helper`. a8f19dc already removed the execution-file duplicate, so **a `recover_file_state` test must be re-added before this deletion lands**. Otherwise coverage is lost.
  - **Known wrong expectation:** the `DoesNotFit` message must be "The complete section, CV and runtime policy do not fit this model context. Choose a smaller section or a larger supported context." The patch expects "The section, CV, goal and policy do not fit".
  - Apply and verify it with:
    `git apply .local/handoff/w3c_prerequisites.patch && PYTHONPATH=services/api .venv/bin/python -m pytest services/api/tests/test_workflow_prerequisite_admission.py -q -p no:cacheprovider`
- **The "aborted deletion of 7 tests" in `test_web_prerequisites.py` was not aborted.** It landed as 8a0e925, after its replacements in a60eec1 were green.
- **Hangs and slow tests:**
  - None known now. Busy-topic tests in summaries, imports, maps and progress use `asyncio.wait_for` or a one-second guard.
  - `test_workflow_summary_execution.py::test_execution_slow_consumer_backpressure_and_no_queue_leaks` still uses `asyncio.sleep(0.05)`. It is weak but has not been flaky; replace it with an event-driven consumer.
  - When running mutations, always use a per-mutation timeout and count a timeout as killed (the harness does this).
- **Section pages not re-derived:** stored section `pages` are not re-derived on read. This is a known open design item: no test pins it, and it must not be fixed without a design decision.
- **Proficiency label swap:** applying the batch sequentially rejects a label swap or rename-plus-add with 409. Known open item, untested by design.

## TODO, in priority order

1. Mutation-check the prerequisites slice (none done): `lab/prerequisites.py`, `lab/prerequisite_store.py`, `lab/prerequisite_import.py`, `lab/workflows/prerequisites.py`, `lab/workflows/prerequisite_publication.py`, `lab/web/prerequisites.py`, `lab/web/prerequisite_imports.py`. Aim for 20 or more mutants, for example:
   - `reject_if_busy=False`
   - skipped revision or CV-hash checks
   - publication-once
   - registry unregister
   - leaked provider text
   - parse limits
   - transitions

   Write a spec in the `.local/handoff/w3probe/spec_*.json` format, then run `.venv/bin/python -u .local/handoff/w3probe/mutate.py <spec>` after creating the worktree (see "How to run"). Close any survivors with tests.
2. Finish `test_workflow_prerequisite_admission.py` from the patch:
   - Correct the `DoesNotFit` message.
   - Add an exact generating-attempt record.
   - Show the attempt is registered only after it is written.
   - Re-add a `recover_file_state` test.
   - Commit with an exact pathspec.
3. Strengthen `test_prerequisite_import.py` and `test_prerequisite_import_api.py`: exact refusal details, unchanged session bytes on refusal, v2 `path_id` and `session_revision` (stale token 409), busy topic, and the corruption matrix on read. Mirror `test_summary_imports_api.py`. Keep the `_payload`, `_prepared`, `_assessment` and `_attempt` helpers stable.
4. Finish w3b's each-file-alone determinism runs for `test_topic_progress*.py` and `test_progress_recovery_range.py`.
5. Re-verify M46 fails fast:
   `.venv/bin/python .local/handoff/w3b_mut.py` (check its argument handling at the top of the file first).
6. Decide the two strict-xfail bugs (control characters; backup revision reuse) and the five disagreements above. Update the docs or code accordingly.
7. Optional: replace the `asyncio.sleep(0.05)` backpressure test with an event-driven one. Add a builder test that pins saved `pages` behavior only once the design decision is made.
8. Final gates, run from `Code/`:

   ```
   .venv/bin/python scripts/check_engineering.py
   .venv/bin/python -m ruff check .
   .venv/bin/python -m ruff check --select E4,E7,E9,F,I scripts/check_engineering.py scripts/verify_workspace.py services/api/tests/test_verify_workspace.py
   .venv/bin/python -m ruff format --check <changed files>
   ```

## How to run

- **One file:**
  `cd Code && PYTHONPATH=services/api .venv/bin/python -m pytest services/api/tests/<file> -q -p no:cacheprovider`
- **Files that import helpers from this area** (run them after any helper change):
  - `test_workflow_characterization.py`
  - `test_workflow_response_construction.py`
  - `test_conversation_learner_context.py`
  - `test_import_path_attachment_api.py`
  - `test_workflow_prerequisite_*.py`
- **Determinism:** run each file three times, alone, and with test IDs reversed. Collected IDs are relative to `services/api`, so run from there:

  ```
  pytest ... --collect-only -q | rg '::' | tail -r > /tmp/rev.txt
  cd services/api && PYTHONPATH=. ../../.venv/bin/python -m pytest @/tmp/rev.txt -q -p no:cacheprovider
  ```

- **Mutation harness** (`.local/handoff/w3probe/mutate.py`):
  1. Create the worktree: `git worktree add --detach /tmp/ll-mut-w3 HEAD`.
  2. Run the harness. For each mutation it resets the worktree to the current `dev` HEAD and applies one exact-string replacement (`{"id","file","old","new","tests",["k"]}`). It runs pytest with a 240-second timeout (a timeout counts as KILLED), prints KILLED or SURVIVED, and restores the file.
  3. If `old` is not found, the harness reports it; fix the spec.
  4. Remove the worktree afterwards: `git worktree remove --force /tmp/ll-mut-w3`.
- **w3b's harness:** `.local/handoff/w3b_mut.py`, logs in `w3b_mut_out*.txt`. Probe scripts are in `.local/handoff/w3probe/probe*.py`.
- `.local/` is git-ignored. The mutation worktrees `/tmp/ll-mut-w3`, `w3a`, `w3b` and `w3c` have all been removed.

## Proposals

- Align the "missing resource" refusals to `NotFound`: unknown summary section, unknown CV on select and revoke.
- Make the corrupt-map message match the behavior, for example "restore a backup", or allow an explicit rebuild to replace an unreadable map while keeping it as history.
- Progress revision allocation should use the high-water revision + 1 after a backup restore.
- Decide whether control characters (DEL and C1) are refused for new input only, keeping saved records readable.
- Consider `extra="forbid"` on `SectionSummaryInput` for consistency with `SummaryImportInput`.

## Models used

Claude Opus 5.5 High: worker 3 and the subagents w3a, w3b and w3c.
