# Restart recovery implementation — 29 October 2026

Consolidated coordinator implementation/decision record, separate from the preserved [research](2026_10_23_restart_recovery_research.md) and [design](2026_10_23_restart_recovery_design.md). Implementation authorized by Tanmay on 29 October. Raw verification evidence belongs under ignored `.local/verification/reports/restart-recovery/` and isolated launcher run directories.

## Scope and checkpoints

Implement the finalized first three recovery responsibilities: stable chat identity, one backend per canonical learning root, and idempotent reconciliation of durable results. Existing family attempts remain authoritative. General message reprocessing is the next separate feature; no new Retry controls, automatic inference, token snapshots, completed-output staging or durable graph-step resume are included.

Planned cohesive checkpoints: ownership regression tests; ownership implementation; additive chat admission/publication identity; reconciliation and legacy/corrupt-state tests; existing-surface interruption display; independent review, repairs and isolated process-crash verification. Each consequential red/green/repair checkpoint is committed before dependent work. The coordinator owns Git and documentation; coder owns the current implementation slice. No additional design round is needed.

## Ownership decision

Question: when is it safe to classify saved generating work as abandoned? Existing active sets are process-local ([dependencies](../../../services/api/lab/web/deps.py)); they cannot identify another backend's live request. Following the approved design, acquire a nonblocking OS-held lock before serving and retain it until owned runs finish cancellation. A persistent lock file is an inode anchor, not an indication of a live owner; do not unlink it.

Alternatives already considered in the design were PID/age checks and distributed leases with fencing. The OS lock is smaller and matches the current single-machine backend; it deliberately rejects a second backend on the same root while allowing multiple browser tabs. Cross-host/shared-filesystem operation would reopen this choice. Existing research verified an own-child lock/SIGKILL experiment; coder must now verify the actual resource interface and app lifetime, including exceptional teardown. Process crashes do not establish power-loss durability. Root resolution must preserve existing path-safety boundaries rather than accidentally making symlinked topic access permissible.

Implementation and full crash validation remain pending at this opening checkpoint. No completion claim is made.
