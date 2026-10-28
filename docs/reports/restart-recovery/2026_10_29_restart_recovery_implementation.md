# Restart recovery implementation — 29 October 2026

Consolidated coordinator implementation/decision record, separate from the preserved [research](2026_10_23_restart_recovery_research.md) and [design](2026_10_23_restart_recovery_design.md). Implementation authorized by Tanmay on 29 October. Raw verification evidence belongs under ignored `.local/verification/reports/restart-recovery/` and isolated launcher run directories.

## Scope and checkpoints

Implement the finalized first three recovery responsibilities: stable chat identity, one backend per canonical learning root, and idempotent reconciliation of durable results. Existing family attempts remain authoritative. General message reprocessing is the next separate feature; no new Retry controls, automatic inference, token snapshots, completed-output staging or durable graph-step resume are included.

Planned cohesive checkpoints: ownership regression tests; ownership implementation; additive chat admission/publication identity; reconciliation and legacy/corrupt-state tests; existing-surface interruption display; independent review, repairs and isolated process-crash verification. Each consequential red/green/repair checkpoint is committed before dependent work. The coordinator owns Git and documentation; coder owns the current implementation slice. No additional design round is needed.

## Ownership decision

Question: when is it safe to classify saved generating work as abandoned? Existing active sets are process-local ([dependencies](../../../services/api/lab/web/deps.py)); they cannot identify another backend's live request. Following the approved design, acquire a nonblocking OS-held lock before serving and retain it until owned runs finish cancellation. A persistent lock file is an inode anchor, not an indication of a live owner; do not unlink it.

Alternatives already considered in the design were PID/age checks and distributed leases with fencing. The OS lock is smaller and matches the current single-machine backend; it deliberately rejects a second backend on the same root while allowing multiple browser tabs. Cross-host/shared-filesystem operation would reopen this choice. Existing research verified an own-child lock/SIGKILL experiment; coder must now verify the actual resource interface and app lifetime, including exceptional teardown. Process crashes do not establish power-loss durability. Root resolution must preserve existing path-safety boundaries rather than accidentally making symlinked topic access permissible.

Implementation and full crash validation remain pending at this opening checkpoint. No completion claim is made.

## Ownership implementation checkpoint

Coder implemented the stable no-follow `flock` adapter and app-lifespan ownership. The coordinator inspected resource acquisition/cleanup and preserved Store symlink rejection. Red tests were committed as `00b0a46`; coder reports 34 focused ownership, progress-API and ordinary-chat lifecycle checks passing, plus Ruff/format, engineering and diff checks. The original 18 family recovery/cache/trace checks also pass on the baseline. Test subprocess SIGKILL establishes kernel release; it is not yet a whole API-crash walkthrough. Both current launchers omit Uvicorn reload, so reload support is unclaimed. Remaining validation: independent review, real API process crash and later chat integration. No new source research was needed: the existing research plus direct local tests address this bounded OS behavior.

## Chat identity compatibility decision

Coder2 inspected admission, publication and session persistence; the coordinator selected an embedded operation marker over a separate operation database. The accepted user and marker are saved together in the existing atomic session replacement. The marker has schema version 1, operation ID (the existing diagnostic trace UUID), distinct turn ID, and status. A linked assistant carries both IDs, and assistant publication updates the user marker in the same session replacement. This eliminates an additional dual-write acceptance gap; diagnostic traces remain separately repairable metadata. A trace inserted before preflight is not proof of an accepted question. Rejected input must not create an operation marker. No raw prompts, CVs, policies or source text are duplicated in metadata.

Legacy unlinked records remain readable without forced migration or guessed associations. Recovery must preserve factual saved completion even if diagnostics are missing/conflicting: diagnostic uncertainty is separate from answer status. Malformed/duplicate identity evidence must surface without overwriting the original. A separate turn ID costs one small field but preserves the approved distinction between a question and an attempt for the later reprocessing feature; no retry behavior is implemented here. Existing terminal-delivery gates stay in effect. Coder2 owns identity tests/implementation; coder investigates exact trace repair separately, read-only until interface agreement.

Recovery is lazy under the topic lock on message reads and before a new admitted turn, after lifespan ownership excludes other backends. This avoids global startup failure from one corrupt topic. It must not append fake assistant messages or perform inference. Progress-range validation also needs to exclude a known interrupted user-only turn; otherwise it could mislabel that unfinished exchange as completed learning evidence. Exact trace lookup, ambiguous write handling, UI integration and full crash verification remain pending. Implementation tests, not schema reasoning alone, must establish these claims.

## Existing-surface integration

The coordinator's regression checkpoint `202941c` exposed three web failures and one backend range failure: an interrupted user-only turn had no visible notice, operation metadata was unvalidated, and progress drafting treated the unfinished turn as eligible. The selected repair adds optional validated identity metadata, a notice on the existing user message, and matching frontend/backend progress guards. No assistant message is fabricated, and no Retry action is added. Later complete exchanges remain eligible by their original indices. This follows the existing completed-range rule rather than introducing another recovery screen or changing learning-memory policy. Initial focused results: seven web checks and twenty backend draft/range checks pass; production build passes. Full regression, actual browser recovery and independent review remain pending.

Independent reviewer inspected ownership checkpoint `3c891bf`, found no confirmed defect and independently reran all eight owner/lifespan tests successfully. External lock-file replacement, network filesystem behavior and arbitrary descendant-process lifetime remain outside the verified local-backend guarantee.
