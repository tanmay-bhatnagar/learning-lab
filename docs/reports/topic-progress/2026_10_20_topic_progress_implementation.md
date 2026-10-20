# Topic progress implementation — 20 October 2026

Consolidated coordinator record, attributed to coder (backend), coder2 (frontend), reviewer and later usage. The separate research/design now lead with user-approved simplification and retain superseded history. Implementation remains in progress.

## Decisions and first checkpoints

Approved: one freeform note of discussed material and expressed confusion. Editable `progress.md` is source; exact cache fields are `version`, `revision`, `updated_at`, `progress`. Only compact `{"progress":"…"}` reaches topic chat. No categories, basis labels, agenda, inferred mastery, automatic proficiency writes or compaction. Explicit app saves and optional same-model drafting remain separate.

Coordinator compared background watching with boundary reconciliation and chose synchronization at progress/chat/draft reads: no watcher lifecycle, preserves external editing and request-scoped architecture. External editors need not honor the app's lock, so this detects completed edits at read/validation points rather than promising arbitrary external writes are transactional. Markdown deletion clears cached memory; no resurrection from stale JSON. Cache failures must be visible and repairable from surviving Markdown.

All workers receive the complete policy at ignored `.local/verification/reports/topic-progress/assignment-policy.md` and contracts.md. Root owns Git/docs/integration. Existing local code suffices for known patterns, with further investigation required for consequential uncertainty. No personal topics are permitted.

| Checkpoint | Evidence |
| --- | --- |
| `290382d` | Updated research/design with current simplified contract; engineering/diff pass; application pending. |
| `c5c9f21` | Backend red tests: missing lab.topic_progress fails collection; schema, byte limit, Markdown sync/deletion, corruption, CAS, cache repair, symlinks and independent processes specified. Coder Ruff/format pass. Reviewer asks safe domain error on cache failure and sync-before-CAS without intervening GET. |
| `8fec077` | Frontend red API tests: missing API module. Pins strict record/nullable timestamp schema, URLs/bodies/signals and unchanged saves. |
| `f11e461` | Frontend WIP client:20 pass1 fail across3API suites. Oversize save throws synchronously before returning Promise; async repair required. No UI readiness claim. |

The initial raw-OSError test expectation is not the final error contract. A16KiB UTF-8 ceiling is a safety limit, not exact token accounting or a guarantee of fit. Whole prompt preflight must protect progress without hidden truncation.

## Remaining verification

Storage/API repairs, all chat context/freshness paths, draft provider/disconnect lifecycle, UI abort/conflict/dirty state, full tests/static/build, independent review and isolated actual usage remain pending. Schema success is not evidence of draft factual quality. Subsequent checkpoints must record these results before completion.
