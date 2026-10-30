# Restart recovery

Recovery identifies saved facts after a backend stops. It never calls the model on startup, opening a conversation, or reading saved state. General message reprocessing is implemented separately; see its [module study path](message_reprocessing.md).

## Ownership

The API lifespan holds an exclusive OS lock at `<learning-root>/.learning-lab-workspace.lock`. A second backend using the same canonical root fails startup. Multiple browser tabs using the same backend remain supported. The file remains after shutdown; its existence does not mean an owner is alive. The kernel-held descriptor is the authority, and the application never unlinks the lock file. Existing path-safety rules still apply.

The supported guarantee is a single local POSIX backend using the application protocol. External lock-file replacement, network filesystems, and machine power loss are not established by process-crash tests.

## Chat records

New accepted user messages carry a versioned `chat_operation` marker with separate operation and turn UUIDs and a status. The operation ID is also the diagnostic trace ID. The marker and question are written in one atomic session replacement after prompt preflight succeeds. Rejected requests do not become accepted turns merely because a diagnostic trace exists.

Assistant messages carry matching operation and turn IDs. Saving the answer updates the user marker in the same session replacement. The existing completion gate remains: output that was not published through the normal terminal path is incomplete. Metadata is excluded from model history; no second prompt, CV or source-text copy is stored in the marker.

Old messages without identity metadata remain readable. Recovery does not guess their associations using matching question text, array positions or timestamps.

## Reconciliation

Message reads and new admission reconcile the selected conversation while holding its topic lock. Backend ownership excludes other processes; the topic lock excludes active work in this backend. Lazy recovery avoids making every startup depend on every topic being readable.

- Exact saved complete answer: preserve it and repair compatible stale diagnostics.
- Saved incomplete answer: preserve its text and incomplete classification.
- Accepted question without an answer: mark it interrupted and show a notice beneath the original question.
- Missing or conflicting diagnostics: preserve saved answer facts and show separate diagnostic uncertainty.
- Malformed or duplicate links: fail visibly and preserve the original records.

Repeated recovery must not append user or assistant messages. RAM-only streamed tokens can be lost after a hard kill. No token snapshots, automatic regeneration or saved-step LangGraph resume are included. Progress drafting excludes known unfinished turns, including a question with no saved assistant.

## Other operations

Existing summary attempts and results, prerequisite attempts/assessments/profile cleanup, upload processing records, and progress Markdown/cache/revision recovery retain their own authorities. Workspace ownership makes their process-local active sets meaningful; a universal replacement journal would duplicate those records. Originals and prior successful results remain preserved. Unsaved editor text and unapproved generated progress candidates are outside recovery.

Implementation checkpoints, executed tests and remaining limits are recorded in the [dated implementation note](reports/restart-recovery/2026_10_29_restart_recovery_implementation.md); the original separate [research](reports/restart-recovery/2026_10_23_restart_recovery_research.md) and [design](reports/restart-recovery/2026_10_23_restart_recovery_design.md) remain available. The verification record distinguishes completed automated/browser/process-crash checks from untested provider and power-loss behavior.
