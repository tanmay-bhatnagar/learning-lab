# Test overhaul handoff — worker 1, backend chat stack (1 December 2026)

Self-contained resume note for whoever continues this slice. Worker 1 split the area into three parallel sub-workers: **w1a** handled opt-in evidence search, **w1b** handled conversation persistence, versions, recovery and the catalog, and **w1c** handled HTTP/NDJSON streaming, admission, runtime, disconnects, traces and prompt context. All three were interrupted by the user's close-up instruction before they sent their final reports. Everything below is reconstructed from the committed history, commit bodies and a final test run, not from those reports.

## Goal and rules

The user wants the suite to catch bugs automatically, without manual bug hunts. The assigned work was to audit the existing chat tests for relevance and completeness, delete irrelevant ones, write new ones, and test the tests with mutation checks.

Rules in force:

- **Commits:** make bite-sized local commits on `dev` with `test:`, `fix:` or `refactor(test):` prefixes. Each body lists the checks that ran. Never push. In the shared tree, stage exact paths only: `git add <new files>` then `git commit -m … -- <paths>`. Never use `git add -A`, `stash`, `reset --hard`, rebase, or amend.
- **Product intent:** do not change it. Tests follow docs/API.md, docs/*.md, docstrings and docs/reports. Where docs and code disagree, flag it.
- **Bugs a new test exposes:** if the bug is obvious and contained, commit a `test:` reproduction and then a `fix:`. If it is non-obvious, design-level or in a file owned by someone else, commit the test as `pytest.mark.xfail(strict=True, reason="BUG: …")`.
- **Deletions:** a test may be deleted only if it is obsolete, a pure duplicate of a named stronger test, or tautological. Regression tests stay unless an equal-or-stronger replacement is named. Record each deletion with its reason.
- **Mutation checks:** run them only in disposable worktrees under `/tmp` (`git worktree add --detach /tmp/ll-mut-<name> HEAD`). Never leave a mutation in the shared tree. Remove the worktree afterwards.
- **Isolation:** no new third-party dependencies. No personal data from `../Learning/` or `../Profile/`. Use synthetic tmp roots only. No real network or Ollama. No correctness that depends on sleeps.
- **Ownership:** `tests/conftest.py` and `tests/fakes.py` belong to worker 2. `lab/storage.py`, `web/middleware.py`, `web/locks.py`, `workflows/runtime.py` and `workflows/events.py` are shared, so a bug there gets a strict xfail, not a fix.
- **Checks:** run `.venv/bin/python scripts/check_engineering.py`, `ruff check .`, the strict Ruff subset from docs/engineering.md, `ruff format --check`, and the owned pytest files.

## State at handoff

- No worker 1 processes or subagents are running.
- No uncommitted worker 1 edits remain. The remaining dirty files, `tests/test_journey_recovery.py` and `tests/test_journey_route_sweep.py`, belong to worker 5.
- No worker 1 mutation worktree remains: `/tmp/ll-mut-w1a`, `/tmp/ll-mut-w1b` and `/tmp/ll-mut-w1c` are gone, and `git worktree prune` was run.
- No patch file was needed.
- Full owned-area run on `a8f19dc` (command below): **1488 passed, 7 xfailed, 110 s, no hang.**
- In isolation, `test_workflow_runtime.py` (9 passed, 1.1 s), `test_chat_stream_disconnect_matrix.py` (18 passed, 3 s) and `test_chat_stream_contract.py` (36 passed, 3.9 s) are fast.

## Done: commits in order

Test commits, helper refactors and fixes, all on `dev`:

```
9c45f79 test: check conversation path invariants over generated operation sequences
aa7742f test: tabulate chat path and operation validation refusals
f4273f6 test: reproduce dangling saved operation path reported as a conflict
106da7f test: pin ordinary chat NDJSON vocabulary, terminal discipline and saved-answer agreement
42673a6 fix: report a saved operation's missing path as CorruptData
8be0ffd test: reproduce ordinary chat ending without a terminal event when the completed answer save fails
529e1e1 test: pin every opt-in evidence search path at the HTTP boundary
40634f7 fix: report an unconfirmed save when a completed ordinary chat answer cannot be saved
eb54314 test: pin reprocessing fingerprints, selection tokens and version families
700f1dc test: pin opt-in admission, refusal codes and app-owned search scope
fa80d40 test: pin chat route error taxonomy, trace boundary and no-side-effect refusals
9aa8b9d test: cover the answer-version HTTP contract end to end
53a5960 test: refuse corrupt saved conversations on every conversation route
c197b2d test: pin where opt-in turns detect prompt-relevant changes
a4c3f77 test: cover conversation catalog titles, identities, isolation and recovery
db76fa4 test: pin final source alternation, top_k cap and label mapping over HTTP
a67dd49 test: pin restart reconciliation warnings, fields and idempotency
da84573 test: cover pure opt-in workflow helpers directly
ebe524f test: pin session codec envelope and backup boundaries
c69513f test: pin evidence action limits, label and manifest boundaries
7f6e145 test: check regeneration publication atomicity and ambiguous saves
4c252f2 refactor(test): share the indexed chat topic and synthetic hit helpers
1b53350 test: reproduce disconnects after provider completion being traced as generation failures
1d6c939 test: pin snapshot file-record, scope, digest and image binding rules
3671603 test: keep chat bookkeeping out of model history
7d0f932 test: tighten reprocessing API backup and failed-candidate assertions
3e69873 fix: trace an undelivered completed ordinary answer as cancelled even before publication is prepared
bc2e8b9 test: assert the cancelled trace and empty run registry after a before-headers disconnect
304e81e test: document non-printable conversation titles as a storage bug
668a6d0 test: pin topic lease and generation lock behavior under overlapping chats
f555cf0 refactor(test): drop duplicated opt-in route tests and pin graph shape exactly
99c36b8 test: replace tautological and sleep-timed opt-in graph assertions
a4f3594 test: pin the documented trace record shape, content privacy and read-only list route
9eb64c5 refactor(test): remove opt-in chat tests superseded by exact path tables
a8ae4b5 test: pin source alternation when one side runs out and limit typing
0c45ddb test: add seeded property checks for prompt budgeting and chat prompt assembly
4e96e23 test: pin exact chat graph topology, recursion limits and producer bounding
22ba4d6 test: keep stale, failed and pending indexes out of the bindable scope
4e850f4 test: tighten retained-citation alignment and learner-context route contracts
8e6d7fe test: make event sink capacity checks deterministic and pin 8 KiB greedy fragmentation
915781e test: prove PublishOnce runs publication once and holds cancelled callers until it finishes
0495104 test: close codec and ledger gaps found by mutation checks
f46560c test: catch a complete save of an undelivered prepared done and fail loudly on ASGI hangs
6470cae test: check lease release before history reads so a leaked lease fails instead of hanging
edd6c02 test: fail fast on a leaked lease in the remaining stream contract history reads
36f97b6 test: count non-ASCII trace output and thinking characters
```

### New test modules

- **Helpers:** `chat_stream_support.py`, `conversation_support.py`, `evidence_search_support.py`.
- **Streaming and HTTP:** `test_chat_stream_contract.py`, `test_chat_stream_disconnect_matrix.py` (before headers, admission, first token, silent provider and after done, across ASGI 2.3/2.4, with and without middleware), `test_chat_http_errors.py`, `test_chat_http_concurrency.py`.
- **Prompt budgeting:** `test_chat_context_budget.py`, with 40 seeded property histories.
- **Traces:** `test_query_traces_contract.py`, covering record shape, canary privacy scans and the list route.
- **Conversations and versions:** `test_chat_path_sequences.py` (seeded operation-sequence invariants), `test_chat_session.py`, `test_chat_session_corruption.py`, `test_chat_versions_api.py`, `test_conversation_catalog.py`.
- **Opt-in evidence search:** `test_evidence_result.py`, `test_evidence_search_admission.py`, `test_evidence_search_freshness.py`, `test_evidence_search_paths.py`, `test_evidence_search_sources.py`.

### Strengthened existing modules

`test_chat_ambiguous_save`, `test_chat_operation_workflows`, `test_chat_operations`, `test_chat_operations_paths`, `test_chat_paths`, `test_chat_recovery`, `test_chat_reprocessing`, `test_chat_reprocessing_api`, `test_session_paths_storage`, `test_reprocessing_recovery`, `test_evidence_request`, `test_evidence_prompt`, `test_evidence_snapshot`, `test_protected_chat_context`, `test_conversation_learner_context`, `test_workflow_chat_admission`, `test_workflow_chat_ordinary`, `test_workflow_chat_evidence_graph`, `test_workflow_chat_optin`, `test_workflow_events`, `test_workflow_runtime`, `test_chat_disconnect`.

The main themes:

- Weak `>=` and substring checks became exact values. Recursion limits are now pinned at 9/4/12, and graph edge sets are exact.
- The tautology `x or y == z` was replaced in `test_workflow_chat_evidence_graph`.
- Sleep-timed stop tests became event-driven, and a 200 ms sleep was replaced with a fake monotonic clock.
- Lease and run-registry checks now run before every history read, so a leaked lease fails the test instead of hanging it.

The area grew by roughly +8,050 / −470 lines, and the owned tests went from 461 to 1,488 passing.

### Deletions, each with its named replacement

From `f555cf0`, in `test_workflow_chat_optin.py`:

| Deleted test | Replacement |
| --- | --- |
| `test_extra_search_direct_answer_via_graph` | `test_evidence_search_paths` completed[direct_answer], plus characterization test `test_extra_search_direct_answer_concatenated_token_text_and_metadata` |
| `test_extra_search_invalid_action_fallback_via_graph` | paths completed[invalid_*], plus `test_extra_search_invalid_action_fallback_second_generation_zero_lookups` |
| `test_extra_search_lookup_path_two_generations_one_lookup` | Identical copy of the characterization test with the same name |
| `test_extra_search_decision_provider_error_traces_provider_failed` | paths failed[decision_provider_error_event], plus `test_extra_search_decision_provider_error_event_no_repair` |
| `test_named_conversation_extra_search_route` | `test_evidence_search_admission::test_named_opt_in_turn_saves_only_in_its_conversation` |
| `test_full_read_optin_direct_completes_trace_and_assistant` and `test_save_before_trace_on_optin_success` | Merged into `test_optin_answer_is_saved_before_the_trace_is_finalized` |
| `test_trace_finalize_failure_preserves_optin_answer` | `test_evidence_chat::test_opted_in_trace_finalize_failure_is_reported_after_answer_save` |

From `9eb64c5`, in `test_evidence_chat.py`:

| Deleted test | Replacement |
| --- | --- |
| `test_opt_in_requires_an_indexed_selection_before_saving_user_message` | `test_evidence_search_admission::test_opt_in_without_a_ready_indexed_selection_is_refused_before_saving` |
| `test_invalid_structured_action_falls_back_to_one_ordinary_answer` | paths completed[invalid_*]; the deleted test only asserted that some warning existed |
| `test_named_conversation_supports_the_same_explicit_opt_in` | `test_named_opt_in_turn_saves_only_in_its_conversation` |

From `a4c3f77`, in `test_conversations.py`: one redundant default-ID assertion that repeated the preceding full-listing equality.

### Product bugs fixed, each reproduced first

1. **Saved operation with a missing path.** A stored operation whose `path_id` names no saved path returned 409 Conflict instead of CorruptData. Reproduced in `f4273f6`, fixed in `lab/chat_operations.py` by `42673a6`.
2. **Ordinary chat save failure without a terminal event.** When the completed ordinary answer's save failed, the stream ended with no terminal event. It now sends the documented "save could not be confirmed" error, as opt-in chat already did. Reproduced in `8be0ffd`, fixed in `lab/workflows/chat_publication.py` by `40634f7`.
3. **Undelivered answer traced as a generation failure.** A provider-completed answer whose `done` event never reached the consumer was traced as error/generation_failed/Unknown when the disconnect came before `prepare_publication` returned. The documented outcome is cancelled. Reproduced in `1b53350`, fixed in `chat_publication.py` by `3e69873`.

### Bugs documented as strict xfail (7 xfailed cases)

- **Opt-in error traces lose their stage.** `test_evidence_search_paths.py::test_error_trace_preserves_last_known_workflow_stage` has 3 cases. docs/query_traces.md and API.md say opt-in error records preserve the last known deciding/searching/answering stage. `chat_publication.commit_optin_publication` stores `stage:'generation'` for every workflow error. This is a design-level choice of which stage to record, so it was left for a decision.
- **Non-printable conversation titles are accepted.** `test_conversation_catalog.py::test_non_printable_control_and_separator_titles_are_refused` has 4 cases. `Store._conversation_title` in `lab/storage.py` refuses only code points below 32, so DEL, C1 controls and U+2028/U+2029 pass, contrary to its "1–120 printable characters" message. The file is owned by worker 2.

## Mutation results recorded in commit bodies

All of these survivors were closed by the commits named:

- **Duplicate ledger IDs and codec gaps** (`0495104`). Survivors: duplicate ledger message IDs were accepted, decode skipped operation-link validation, unknown flat schema versions were accepted, and legacy decode aliased its input. All are now caught.
- **Prepared done saved as complete without delivery** (`f46560c`). This survived the disconnect matrix. A new blocked-consumer case catches it, and `run_asgi` no longer swallows its 5 s timeout.
- **Skipped `release_lease`** (`6470cae`, `edd6c02`). This made the suites hang on GET messages. They now fail immediately: 29 contract tests fail fast.
- **Non-`unindexed` file treated as indexed** (`22ba4d6`). This survived every owned test. Stale, failed and pending index cases now catch it.
- **UTF-8 byte counts recorded as `output_chars`** (`36f97b6`). This survived. A non-ASCII trace test now catches it.

**Survivors named S3/S5/S7 cannot be reconstructed.** Their identifiers came from a sub-worker's interim report that was never delivered because of the interruption. Nothing in the repository or `/tmp` records which mutations they were or whether later commits closed them.

## Open problems

1. **The S3/S5/S7 survivors are unidentified** (see above). To recover them, rerun mutation sweeps over `chat_publication.py`, `chat_stream.py`, `web/chat.py`, `query_traces.py`, `evidence_request.py`, `chat_paths.py` and `chat_reprocessing.py` with the harness below.
2. **Hanging and slow tests: no current reproduction.**
   - The hangs were reported while lease-release mutations were applied. History reads wait on the topic lock, so a leaked lease blocks forever. `6470cae` and `edd6c02` moved lock checks ahead of those reads.
   - On `a8f19dc`, the three suspect files are fast both in isolation and in the full area run.
   - Hypothesis: any remaining hang appears only under a mutation that leaks the lease or registry on a path not yet guarded by a pre-read check, or under machine load with the 5 s `run_asgi` timeout.
   - Suggested fix: guard every remaining `GET …/messages` in the owned tests with a non-blocking lock assertion first, and run mutation runs under `timeout 300` with `-x`, as `mut.sh` does.
3. **Final sub-worker gates were not rerun after the interruption.** This means `check_engineering.py`, `ruff check .`, the strict Ruff subset and `ruff format --check` on the new files. Each commit body records a per-file Ruff check and format.
4. **Determinism was checked only partly.** The sub-workers ran their files repeatedly per their commit bodies. Reversed-order and per-file-alone runs for the whole area were not confirmed after the interruption.

## Remaining TODO in priority order

Run every command from `Code/`.

1. Run the full owned-area suite (recorded result: 1488 passed and 7 xfailed in about 110 s):

   ```
   cd services/api && PYTHONPATH=. ../../.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_chat_*.py tests/test_conversation*.py tests/test_evidence_*.py tests/test_protected_chat_context.py tests/test_query_traces*.py tests/test_stream_disconnect.py tests/test_session_paths_storage.py tests/test_reprocessing_recovery.py tests/test_context.py tests/test_workflow_chat_*.py tests/test_workflow_events.py tests/test_workflow_privacy.py tests/test_workflow_response_construction.py tests/test_workflow_runtime.py tests/test_workflow_asgi.py tests/test_workflow_admission_cleanup.py tests/test_workflow_characterization.py
   ```

2. Run the static gates:

   ```
   .venv/bin/python scripts/check_engineering.py && .venv/bin/python -m ruff check . && .venv/bin/python -m ruff check --select E4,E7,E9,F,I scripts/check_engineering.py scripts/verify_workspace.py services/api/tests/test_verify_workspace.py && .venv/bin/python -m ruff format --check services/api/tests
   ```

3. Check determinism: run the same file list in reverse order, and run each new module alone. Loop: `for f in <files>; do …pytest -q $f; done`.
4. Re-sweep mutations to rediscover S3/S5/S7 (open problem 1). Priority candidates:
   - emit `done` before the save;
   - opt-in `generation_count` off by one;
   - accept an unknown `source_label`;
   - skip the `session_revision` check in `require_selection`;
   - `select_path` that keeps the context meter;
   - query text leaked into `retrieval_warning`.
5. Decide on the opt-in error stage xfail: either record the last workflow stage in `commit_optin_publication` or correct docs/query_traces.md. If code changes, remove the xfail in the same `fix:` commit.
6. Worker 2 should handle the title-validation xfail in `lab/storage.py`.
7. Audit items not reached:
   - `test_workflow_asgi.py`, `test_workflow_admission_cleanup.py` and `test_workflow_response_construction.py` were only lightly touched.
   - `test_context.py` and `test_conversation_profile.py` got no dedicated pass beyond the new `test_chat_context_budget.py`.
   - `ChatInput` does not forbid extra fields, while `ReprocessInput` and `PathSelectionInput` do. No test pins either choice; it needs a decision, not a test.

## Mutation harness

The scripts are copied to the ignored `.local/handoff/w1c_mutate/` directory:

- `mutate.py <path-under-services/api> <old> <new> [count]` applies a text mutation inside `/tmp/ll-mut-w1c`.
- `mut.sh <name> <tests…>` runs pytest with `-x` and a 300 s timeout, prints the last line, then reverts the worktree with `git checkout -- .`.
- `exp1–5.py` are w1c's scratch experiments (disconnect/ASGI probes), kept for reference only.

Setup and teardown:

```
git worktree add --detach /tmp/ll-mut-w1c HEAD
cp .local/handoff/w1c_mutate/* /tmp/w1c_exp/
python /tmp/w1c_exp/mutate.py lab/workflows/chat_publication.py '<old>' '<new>'
/tmp/w1c_exp/mut.sh M1 tests/test_chat_stream_contract.py
git worktree remove --force /tmp/ll-mut-w1c
```

Create `/tmp/w1c_exp` first if it is missing; both scripts hard-code `/tmp/ll-mut-w1c`. The w1a and w1b harness scripts were not found in `/tmp` and were not recovered.

## Doc/code disagreements and proposals

- **Opt-in error trace stage.** docs/query_traces.md and API.md say "Opt-in interruption traces preserve the last known deciding/searching/answering stage". The code stores `generation` (strict xfail above).
- **Conversation titles.** The storage message promises printable titles, but DEL, C1 controls and Unicode line/paragraph separators are accepted (strict xfail above).
- **Ordinary chat save failure.** Before `40634f7`, it emitted no terminal event, contrary to the documented terminal discipline. Fixed, with no intent change.
- **Dependency proposal.** None was added. `hypothesis` would replace the hand-seeded generators in `test_chat_path_sequences.py` and `test_chat_context_budget.py` if the user ever approves it.

## Models used

Claude Opus 5.5 High ran worker 1 and its three sub-workers (w1a, w1b, w1c).
