# Test overhaul handoff: cross-feature journeys and contract sweeps (worker 5)

Date: 2026-12-01. Branch `dev`, local commits only. Models used: Claude Opus 5.5 High.

## Goal and rules

Worker 5 owned the cross-feature end-to-end journeys and contract-level sweeps of the backend:

- full learner journeys, including restart and re-upload consistency
- a route sweep that fails when a route is unclassified
- a corruption sweep over every persisted file
- crash, provider-fault and disconnect recovery
- same-topic concurrency

The whole new suite has to stay fast: no `slow` marker, about 60s at most.

Rules carried forward:

- **Commits.** Make bite-sized `test:`/`fix:` commits on `dev`, each with a body listing the checks run. Never push. Stage exact paths only; never use `git add -A`/`.`, `stash`, `reset --hard`, rebase or amend. If `index.lock` exists, wait and retry. Inspect `git diff --cached` before every commit.
- **Product behavior.** Don't change product intent; tests describe documented behavior. Flag doc/code disagreements instead of resolving them silently.
- **Real bugs.** If a fix is obvious and contained, commit a `test:` reproduction, then a `fix:`. Otherwise mark it `pytest.mark.xfail(strict=True, reason="BUG: ...")`.
- **Deletions.** A deleted test needs a named replacement or a stated reason.
- **Mutation checks.** Run them only in a disposable worktree outside the shared tree (`git worktree add /tmp/ll-mut-e2e HEAD`), reusing `Code/.venv/bin/python`. Remove it afterwards.
- **Isolation.** No personal data from `../Learning/` or `../Profile/`. No new dependencies (no Playwright, no hypothesis). Import worker 2's `tests/fakes.py`/`conftest.py`; don't edit them.

## Done, with commits in order

| Commit | Content |
| --- | --- |
| `2e5a729` | `tests/journeys.py` harness and `test_journey_learner.py` (6 tests) |
| `baaef87` | `test_journey_route_sweep.py` (route classification and contract sweeps) |
| `2dc9bfa` | `test_journey_corruption.py`, the persisted-file corruption sweep; reproduces the artifact-route 500s |
| `40a1534` | fix: `lab/web/files.py`: non-UTF-8 Markdown and malformed `chunks.jsonl` now raise `CorruptData` instead of a plain-text 500 |
| `fa714da` | `test_journey_recovery.py`: hard-kill, provider-fault and disconnect recovery; adds `async_client`, `wait_for` and `disconnect_after_first_chunk` to the harness |
| `3174db3` | `test_journey_concurrency.py` (8 tests) |
| `3d6d610` | `test_journey_eval_gold_sets.py`: every checked-in retrieval gold set loads against its tracked PDF |
| `0f98d06` | Hostile upload filenames (route sweep) and non-finite embeddings (recovery) |

`d1b5f29` belongs to worker 2. It fixed the two corruption-sweep bugs I had marked strict-xfail (a `files.json` holding a non-list and a `topic.json` holding a non-object) and emptied `KNOWN_BUGS` in `test_journey_corruption.py`. Both cases now pass. Nothing is left xfailed in my files.

### What each module covers

All modules live under `services/api/tests/`.

**`journeys.py`** (harness)
- Synthetic PDFs whose embedded JSON spec drives a fake structured parser that writes the real artifacts (Markdown, Docling JSON, chunks, manifest).
- A synthetic CV parser.
- `ScriptedGateway`: per-kind outputs (summary, prerequisites, decision, progress, chat) and per-kind faults: `raise`, `error`, `eof`, and `hold`, which parks after the first token until `release` is set.
- Workspace and app builders, `running()` (a TestClient with lifespan), stream helpers and view collectors.

**`test_journey_learner.py`**
- One full journey asserts every handoff in order: topic, goal, upload, map, summary, summary import, named conversation, opt-in search chat, regeneration (with replay and 409), path selection, CV, prerequisites, proficiency, include_cv, progress draft and save, final prompt contents, and traces.
- After a restart: identical views and bytes, and zero model calls.
- A second backend cannot own a live workspace.
- Re-upload and failed parse.
- An archived topic disappears from every route while its originals stay on disk.
- Topic isolation; separate app instances share no state.

**`test_journey_route_sweep.py`**
- All 55 operations (read from OpenAPI) are classified in `ROUTES`; the test fails in both directions.
- Unknown topic returns 404 and creates nothing.
- Unsafe IDs (percent-encoded traversal, NUL, RTL, 81 characters, and others) get a 4xx, never a 5xx, and never serve data from outside the workspace.
- Missing IDs return 404, except for four ratcheted deviations.
- Malformed JSON gets 422 with no state change; bodies over 2 MiB get 413.
- Upload routes accept about 3 MiB and reject 5 MiB.
- Hostile filenames get no 500 and never escape their folder.
- Foreign Origin gets 403; a non-local Host gets 400.

**`test_journey_corruption.py`**
- Every file a full journey writes is classified, so a new persisted file fails the test.
- Each visible store is damaged (truncated, wrong JSON type, garbage) on a copied workspace. The test requires:
  - a JSON 500 with a `detail` message, never plain text and never a 2xx with wrong data
  - restore guidance, except four messages in the ratchet `MESSAGES_WITHOUT_GUIDANCE`
  - damaged bytes are never overwritten by reads
  - another topic's views are unchanged, and health still works
- Opaque or lock files only must not cause problems.
- A changed original or Docling artifact marks the map stale until it is rebuilt.

**`test_journey_recovery.py`**
- A hard kill is simulated by copying the workspace while a request is parked, then starting a new backend on the copy.
  - **Chat:** the trace stays `started` until a message read, which marks the question interrupted (no blank assistant) and repairs the trace. Recovery is idempotent and makes no model calls; drafts exclude the turn with 400.
  - **Summary:** the attempt becomes interrupted and the previous summary is kept; a retry replaces it.
  - **Prerequisites:** an interrupted attempt, no assessment, no proficiency change.
  - **Upload:** an interrupted error record; the original bytes are kept; re-upload works.
- Provider `raise`/`error`/`eof` for chat, summary and prerequisites end with a single error event (same `attempt_id`), save the partial record and close every provider stream. The topic is freed afterwards. A failed progress draft saves nothing.
- A disconnect keeps the partial text, cancels the trace or attempt, and frees the lease.
- Non-finite embeddings give index_status `error`, a retrieval trace 409 and chat over the document text.

**`test_journey_concurrency.py`**
- While a reply is running, same-topic writers (chat, reprocess, path selection, summary, prerequisites, progress save) get an exact busy 409, while reads stay available. Afterwards there is exactly one new turn.
- Message reads and goal edits queue behind the reply; archiving waits until the answer is saved.
- A chat in another topic is admitted, then waits on the shared generation lock.
- Parallel uploads serialize without lost records.
- Racing optimistic writes (progress, proficiency) accept exactly one.
- Parallel topic and conversation creation loses nothing.
- When several CVs with the same name upload at once, one wins and the losers never overwrite its bytes.

**`test_journey_eval_gold_sets.py`**
- `whisper`, `janus` and `caviar` go through the production `load_manifest`, which checks registry membership, byte count, SHA-256 and case shape.
- Each registered PDF has exactly one gold set, and the README lists each set.

### Root `tests/` and `evals/` audit

- **Root `tests/`:** it held only a git-ignored `__pycache__` of stale `.pyc` files for tests that moved to `services/api/tests` (context, models, launcher, check_engineering, verify_workspace). I deleted it locally. Nothing was tracked, so there is no commit.
- **`evals/retrieval`:** this directory is tracked. `make test` runs only `services/api/tests` and `npm test`. The harness is covered by `test_retrieval_eval.py`, which uses small fixtures and reads only `whisper.v1.json`. That was a wiring gap: malformed `janus` or `caviar` gold sets surfaced only in a manual real-PDF run. `3d6d610` closes it; the benchmark PDFs are tracked, so the check is deterministic. Nothing was deleted, and the Makefile is unchanged.

## Mutation results

The harness is `.local/handoff/worker5_mutation_harness.py` and raw output is in `.local/handoff/worker5_mutation_results.txt`.

The run used worktree `a80dffb`, which predates `0f98d06`. It reverse-applies each historical fix commit's production diff (`git show <fix> -- services/api/lab | git apply -R`) or applies a single-line edit. Then it runs the six `test_journey_*.py` files.

**Historical audit bugs** (`docs/reports/bug-audit/2026_12_01_bug_audit.md`):

| Bug | Result | Caught by |
| --- | --- | --- |
| 1: CV upload capped at 2 MiB | Caught | route sweep upload limits |
| 2: retrieval trace with missing index returns 200 | Missed | |
| 3: gateway accepts NaN embeddings | Missed (gateway level; the fake bypasses it) | |
| 4: TopicIndex accepts non-finite vectors | Missed in the run | Closed by `0f98d06`; not re-verified |
| 5: `/parsed` returns 200 null | Missed | |
| 6: schema-invalid settings give a plain 500 | Caught | corruption sweep |
| 7: nested regeneration reports a non-active path_id | Missed | |
| 8: unterminated `[S0` marker | Not applicable (`64081f8` has no `lab/` diff; reverting only `9053017` was not tried) | |
| 9: map hashes one read and builds from another | Missed | |
| 10: overlong CV filename gives 500 | Missed in the run | Closed by `0f98d06` (hostile filenames); not re-verified |
| 11: prerequisite section_id gives 400 | Missed | |
| 12: late summary error lacks attempt_id | Missed (faults are pre-publication; the late path needs a save failure after publication) | |
| 13: frontend only | Not applicable | |

**My own fix:** reverting `40a1534` was caught by three corruption cases.

**Targeted mutations:** all were caught.

| Mutation | Caught by |
| --- | --- |
| M1: busy topic not rejected | concurrency |
| M2: message GET skips the topic lock | concurrency queued reads |
| M3: chat recovery ignores running ops | recovery |
| M4: summary recovery disabled | recovery |
| M5: upload recovery disabled | recovery |
| M6: drafts accept unfinished turns | recovery |
| M7: CorruptData reported as 400 | 34 corruption cases |
| M8: archived topics stay visible | learner and concurrency |
| M9: progress ignores expected_revision | concurrency |
| M10: any Host accepted | route sweep |
| M11: foreign Origin accepted | route sweep |
| M12: JSON body cap raised to 8 MiB | route sweep |
| M13: workspace not exclusively owned | learner |
| M14: runtime policy dropped from chat | learner and corruption |

M15 (the lease leaks only after a failed reply) was killed mid-run, so it has no result.

## Runtime and determinism

- The six journey files run in about 37s (102 tests, before `0f98d06`), plus about 2s for the newest tests. The slowest single test is the unsafe-ID sweep at about 2.5s. The full corruption parametrization takes about 15s.
- There are no hanging tests. A `hold` fault times out after 10s if a test forgets `release`, so look for 10s outliers.
- In the reverse-order run with `.local/handoff/worker5_determinism_guard.py`, all non-xfail tests passed. That plugin blocks non-Unix sockets and `time.sleep`, and reverses order with `LL_REVERSE=1`. The run predated `d1b5f29`; the two cases flagged then were worker 2's in-progress fixes making my strict xfails XPASS.
- Each file also passed three repeated runs.
- The only timed waits are the 0.1s negative "still queued" checks in the concurrency tests. They can only miss a regression; they cannot flake on a correct backend.

## Bugs

- **Fixed by me:** plain-text 500s from GET `.../markdown` (invalid UTF-8) and GET `.../chunks` (malformed JSONL). Test `2dc9bfa`, fix `40a1534`.
- **Fixed by worker 2 (`d1b5f29`)** after my strict xfails reported them: a non-list `files.json` listed as empty and broke upload with a plain 500; a non-object `topic.json` made the topic silently vanish.
- **Open xfails in my files:** none.

## Known open problems and observations, not fixed

1. **A corrupt `query_traces.sqlite` makes the messages GET return CorruptData for every conversation.** Diagnostics gate the history, and `trace_unavailable` is used only for finalize OSError. That is consistent with "fail visibly" but harsh; it is a design question for the chat owner.
2. **One invalid `topic.json` breaks GET `/api/topics` for all topics.** Worker 2's fix keeps raising, which is a design question.
3. **Four CorruptData messages lack restore guidance**, ratcheted in `MESSAGES_WITHOUT_GUIDANCE`:
   - Docling artifact object
   - prerequisites "unsupported or belong to a different topic or file"
   - topic progress
   - learner-context preferences
4. **Missing-ID taxonomy deviations**, ratcheted in `MISSING_ID_DEVIATIONS`: select and revoke CV with an unknown `cv_id` give 409; summary and prerequisite generation with an unknown `section_id` give 400. API.md says only that prerequisite GET returns 404 for missing IDs.
5. **Missing `retrieval.sqlite` and a missing `/parsed` artifact are not swept**, because the corruption sweep has no "deleted file" kind.
6. **`parse.json` is never read by any route.** FastAPI `/docs` and `/redoc` are exposed.
7. **Undocumented but sensible:** map build and archive wait for the topic lock instead of returning busy 409.

## Remaining TODO, in priority order

1. **Re-verify mutations H4 and H10 and run M15 against the current HEAD.** Edit `WT`/`only` in the harness if needed:
   ```sh
   git worktree add /tmp/ll-mut-e2e HEAD --detach
   .venv/bin/python .local/handoff/worker5_mutation_harness.py "H4" "H10" "M15"
   git worktree remove --force /tmp/ll-mut-e2e
   ```
   For bug 8, revert only `9053017`.
2. **Close the remaining historical gaps at journey level where it's cheap:**
   - a "deleted" corruption kind for `retrieval.sqlite` (expect 409 with guidance) and for the Docling JSON (expect `/parsed` 404); this catches bugs 2 and 5
   - a nested regeneration step in the learner journey (bug 7)
   - a late summary error via a save failure after publication (bug 12)
3. **Ask the owners** about observations 1–4. Shrink the ratchets (`MESSAGES_WITHOUT_GUIDANCE`, `MISSING_ID_DEVIATIONS`) as owners fix them; the tests fail when an entry becomes stale only for the routes enumerated.
4. **Concurrency extras:** a lifespan shutdown while a reply is held (`cancel_all`), and concurrent reprocess replays with the same `request_id`.
5. **Final gates:** run `make test` in full. It was not run after the last commits because other workers were mid-edit.

## How to run

```sh
cd Code
PYTHONPATH=services/api .venv/bin/python -m pytest services/api/tests/test_journey_*.py -q
LL_REVERSE=1 PYTHONPATH=services/api:.local/handoff .venv/bin/python -m pytest services/api/tests/test_journey_*.py -q -p worker5_determinism_guard
.venv/bin/python scripts/check_engineering.py && .venv/bin/python -m ruff check . && .venv/bin/python -m ruff format --check .
```

Point pytest at the files directly. Using `-k journey` collects the whole suite and roughly doubles the runtime.

There is no handoff patch: everything is committed and the tree is clean of worker-5 edits. The mutation worktree `/tmp/ll-mut-e2e` has been removed.
