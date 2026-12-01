# Testing overhaul — resumed implementation

Date: 1 December 2026. Coordinator record continuing the four separate handoffs in this folder. Existing dated handoffs remain historical evidence; this note records new checkpoints and verification. No remote pushes, dependencies, real network/Ollama or personal data are authorized for this task.

## Scope and choices

The clean starting commit was `55e2e84`. Three Luna Medium coders own separate chat, platform and map/profile test areas; coordinator owns journey tests, integration and Git. All read root policy and role procedures. Existing repository contracts and recorded mutation evidence suffice for the initial work; no fresh external API assumptions are needed.

Continue documented TODOs rather than restart the audit. Preserve strict xfails for design decisions, especially saved-data control-character compatibility, progress backup revisions, label swaps and stored pages. A timeout in mutation testing is failure evidence, not proof of a useful assertion; equivalent mutations must be labeled separately. Mutation edits occur only in disposable worktrees with raw specifications/logs ignored under `.local/verification/reports/test-overhaul/`.

## Checkpoints

- `cbb839f`: coder3 completed prerequisite admission exact refusal assertions and restored direct `recover_file_state` behavior coverage. Removed redundant no-model-call test because existing successful admission test checks the same invariant. Focused file10passed; coordinator Ruff/format pass. Chosen exact domain/HTTP outputs expose wrong refusal causes rather than merely matching an exception class.
- `e44610f`: coordinator added deleted retrieval-index and native-artifact journeys. Baseline six journey modules106passed; new cases2passed, Ruff/format pass. Existing corruption sweep damaged bytes but did not delete files. Tests now require exact409 restore guidance for missing index,404 for missing parsed artifact, no recreation/inference and unchanged control-topic views. This is contract coverage, not parser/model quality proof.

Full-suite, mutation/determinism and final integration gates remain in progress. No product behavior changes in these first slices. Known design-level findings remain unresolved rather than silently changing intent.
