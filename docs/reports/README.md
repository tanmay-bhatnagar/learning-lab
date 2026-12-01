# Research, design and implementation reports

Organized by feature on 12 October 2026. Feature folder names contain no more than three words, written as lowercase hyphenated slugs. Dated filenames and original/regenerated comparisons are preserved.

## Durable reports

| Feature folder | Saved records |
| --- | --- |
| [Workflow Resume](workflow-resume/) | Separate [1 December research findings](workflow-resume/2026_12_01_workflow_resume_research.md) and [design draft](workflow-resume/2026_12_01_workflow_resume_design.md), with [coordinator discussion](workflow-resume/2026_12_01_workflow_resume_discussion.md). Agents delivered partial findings/probes before usage limits; coordinator completed the provisional records. Scope/retry decisions await discussion; no application implementation. |
| [Test Overhaul](test-overhaul/) | Four separate [chat](test-overhaul/2026_12_01_handoff_chat.md), [platform](test-overhaul/2026_12_01_handoff_platform.md), [map/profile](test-overhaul/2026_12_01_handoff_map_profile.md) and [journey](test-overhaul/2026_12_01_handoff_journeys.md) handoffs, plus [resumed checkpoints and verification](test-overhaul/2026_12_01_resumption.md). |
| [Bug Audit](bug-audit/) | Consolidated [1 December audit and fixes](bug-audit/2026_12_01_bug_audit.md): six parallel read-only reviews plus diff verification, 13 reproduced bug fixes in test/fix commit pairs, decisions, a disputed finding and deferred items. |
| [Retrieval Tools](retrieval-tools/) | Separate [2 November research](retrieval-tools/2026_11_02_retrieval_tools_research.md) and [design proposal](retrieval-tools/2026_11_02_retrieval_tools_design.md), with [coordinator discussion and decision path](retrieval-tools/2026_11_02_retrieval_tools_discussion.md). Approved1December; [implementation checkpoints and verification](retrieval-tools/2026_12_01_retrieval_tools_implementation.md), covering native protocol, JSON compatibility and selected-document authorization. |
| [Message Reprocessing](message-reprocessing/) | Separate completed [29 October research](message-reprocessing/2026_10_29_message_reprocessing_research.md) and [design proposal](message-reprocessing/2026_10_29_message_reprocessing_design.md). [29–30 October implementation and verification](message-reprocessing/2026_10_29_message_reprocessing_implementation.md), completed locally in small checkpoints; module study path, actual model/browser and crash evidence included. |
| [Restart Recovery](restart-recovery/) | Separate [23 October research](restart-recovery/2026_10_23_restart_recovery_research.md) and [design](restart-recovery/2026_10_23_restart_recovery_design.md); scope finalized29October: recovery points1–3, expanded point4 next; [29 October implementation and verification](restart-recovery/2026_10_29_restart_recovery_implementation.md), completed locally in scoped checkpoints. |
| [Topic Progress](topic-progress/) | Separate [20 October research](topic-progress/2026_10_20_topic_progress_research.md) and [design](topic-progress/2026_10_20_topic_progress_design.md), preserving superseded proposals; [20 October implementation checkpoints](topic-progress/2026_10_20_topic_progress_implementation.md) and [21 October completion and verification](topic-progress/2026_10_21_topic_progress_implementation.md). |
| [Document Map](document-map/) | [Original consolidated research/design plan](document-map/2026_10_05_document_map_plan.md), [regenerated plan](document-map/2026_10_05_document_map_plan_regenerated.md), [implementation decisions and validation](document-map/2026_10_05_document_map_implementation.md) |
| [Personalized Prerequisites](personalized-prerequisites/) | Separate [research](personalized-prerequisites/2026_10_12_personalized_prerequisites_research.md) and [design](personalized-prerequisites/2026_10_12_personalized_prerequisites_design.md) reports, plus [consolidated plan](personalized-prerequisites/2026_10_12_personalized_prerequisites_plan.md) and [12 October implementation checkpoints](personalized-prerequisites/2026_10_12_personalized_prerequisites_implementation.md) and [13 October continuation](personalized-prerequisites/2026_10_13_personalized_prerequisites_implementation.md) |
| [Evidence Retrieval](evidence-retrieval/) | Separate [research](evidence-retrieval/2026_10_15_evidence_retrieval_research.md) and [design](evidence-retrieval/2026_10_15_evidence_retrieval_design.md), plus [consolidated discussion/decisions](evidence-retrieval/2026_10_15_evidence_retrieval_discussion.md); [16 October implementation checkpoints](evidence-retrieval/2026_10_16_evidence_retrieval_implementation.md) and [18 October continuation](evidence-retrieval/2026_10_18_evidence_retrieval_implementation.md) and [19 October implementation, review and end-to-end verification](evidence-retrieval/2026_10_19_evidence_retrieval_implementation.md) |
| [LangGraph Pivot](langgraph-pivot/) | Implemented 20 October; [pivot plan](langgraph-pivot/pivot_to_langgraph.md), plus separate [20 October research](langgraph-pivot/2026_10_20_langgraph_research.md) and [design](langgraph-pivot/2026_10_20_langgraph_design.md); separate executed [validation research](langgraph-pivot/2026_10_20_langgraph_validation_research.md) and [validation design](langgraph-pivot/2026_10_20_langgraph_validation_design.md); consolidated [implementation record](langgraph-pivot/2026_10_20_langgraph_implementation.md); completed separate [independent audit and repairs](langgraph-pivot/2026_10_20_langgraph_audit.md) |
| [Architecture](architecture/) | [Architecture research/review and refactor proposals](architecture/architecture-review.md) |
| [Conversations](conversations/) | [Multi-conversation review, implementation and verification](conversations/2026_10_03_resume_validation.md) |
| [Retrieval Evaluation](retrieval-evaluation/) | [Three-paper methodology and validation](retrieval-evaluation/retrieval_eval_validation.md) |
| [Parser Skills](parser-skills/) | [Parser-skill provenance and review](parser-skills/skills-review.md) |
| [Foundation](foundation/) | [Initial foundation validation and follow-ups](foundation/validation.md) |

The index identifies separate role reports, historical handoffs and consolidated records. Current API/architecture/engineering documentation stays at its canonical location. Additional combined decision/validation material remains in [runtime policy](../runtime_policy.md) and [query traces](../query_traces.md).

## Older local reports

Twenty-five raw research, review, design, usage and stocktake reports are organized under ignored `.local/verification/reports/`, with their own `README.md` index. Feature folders: `conversations`, `engineering-policy`, `ingestion`, `project-roadmap`, `query-traces`, `retrieval-evaluation`, `runtime-policy`, and `workspace-verification`.

This includes the three paper-specific research reports, runtime-policy design/review, ingestion reviews, conversation/trace reviews and older usage evidence. Originals' related logs, PDFs, fixture policies and extraction artifacts stay in the source verification directories; relocation notes identify them. Raw/local reports are not added to Git. Copies inside older worktrees are not treated as additional canonical reports.

## Completeness and history

Not every historical agent response was saved as a separate file. The Document Map's original research/design messages were synthesized into its consolidated plans; the newer prerequisite reports are separately saved coordinator records. Earlier completed handoff/task-brief files were removed on 3 October at Tanmay's request, as recorded in the R1 snapshot; tracked versions remain in Git history and were not recreated. This index lists reports currently present rather than inventing missing originals.

## Filing future reports

Save dated feature research/design reports and consolidated decision notes in `docs/reports/<feature>/`, and add them here. Use a feature name of at most three words. Explain whether role findings are separate reports or consolidated; preserve earlier dated versions. Keep raw/local evidence under ignored `.local/verification/reports/<feature>/`, with pointers to its original run artifacts.

Former report locations contain short location notices so links in earlier chats and external project notes continue to resolve. Report bodies live only in the feature folders.
