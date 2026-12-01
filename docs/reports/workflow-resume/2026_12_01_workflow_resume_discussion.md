# Workflow resume — discussion and decision path

1 December 2026. Coordinator synthesis for Tanmay; **deferred by Tanmay after discussion; no implementation**. Baseline `e8c1902`. Separate [research](2026_12_01_workflow_resume_research.md) and [design](2026_12_01_workflow_resume_design.md) records preserve actual partial agent findings and clearly marked coordinator completion. Both agents exhausted usage before final reports; no claim of completed independent design/research review. No application changes, installations, real inference or remote push in this task.

## What was learned

Research (Sol High) demonstrated five installed-library behaviors with synthetic in-memory graphs. A saver retains state, not runtime-context artifacts; result refs can support reuse; a side effect can still repeat across effect/save failure; pending successful writes and completed tasks can avoid some recomputation. This justifies a genuine LangGraph saver plus versioned staged artifacts, not a saver-only toggle or a second manual orchestrator. Local async SQLite remains an uninstalled candidate; disk/process proof must precede product wiring.

Design (Sol Medium) identified the canonical-history constraint: graceful disconnect/Stop currently publishes an incomplete assistant, and one operation may have only one assistant. A first rollout limited to hard backend interruption with no assistant yet published preserves that history contract. Supporting connection loss/graceful restart is a larger but potentially more useful behavioral change; it must be discussed rather than silently omitted or claimed.

Coordinator additionally challenged the benefit under strict invocation limits. Both agents agreed: hard-crash-only plus lifetime2generation/1lookup cap mainly rescues narrow between-stage/output-publication windows, since a crash during final generation may spend call2 without saving output. Building substantial infrastructure for that narrow result deserves explicit product scrutiny.

## Proposed user example

1. Ask a document question. The model requests search; completed search results are saved.
2. Backend crashes while the model writes its final answer. Missing RAM-only tokens cannot be recovered.
3. Reopen: “Search is saved; answer was interrupted.” No model call occurs on opening.
4. Explicit Resume reuses saved decision/search, restarts only the unfinished answer stage and publishes one answer when complete.

Step4 needs a new retry allowance if the earlier final call consumed the ordinary budget. If the complete answer had already been saved as a staged result, Resume could deliver/publish it with no new model call. If relevant context changed, use existing Regenerate instead.

## Actual alternatives and recommendation

**Budget:** preserve strict lifetime caps (simpler cost promise, common crash cannot resume), or preserve normal logical stages while authorizing a small extra physical retry on explicit Resume. Design proposed, coordinator recommends discussing, **one additional generation maximum per operation**: ordinary lifetime2, extra-search lifetime3, no automatic retries and no repeated search if its result was saved. Persist the allowance before dispatch; an ambiguous outcome consumes it. This is a proposed change, not covered by earlier two-call approval.

**Scope:** start with default/named ordinary/native/JSON chat after a hard backend crash, then extend later; or include network/tab loss and graceful backend restart now by redesigning partial-result finalization. The smaller branch preserves existing history but must visibly say those other interruptions still use Regenerate. Coordinator does not claim that narrow branch is universally sufficient. Other generation families remain separate adapters/validation rather than a global toggle.

**Interrupted lookup:** retain one physical lookup and block uncertain lookup recovery, or explicitly permit another bounded read with its embedding cost. Draft recommends conservative blocking first; this case needs agreement if it makes the feature too narrow.

## Shared technical commitments

- Same local model; no token continuation, exactly-once inference guarantee or hidden regeneration.
- Server-owned checkpoint identity, versioned refs/outputs and fresh capabilities. Full source-bound current policy/profile/progress/eligible literal CV are revalidated, not resurrected from serialized prompts.
- Stop must become an acknowledged durable control, including pre-accept races. AbortController alone cannot establish intent; unacknowledged Stop remains uncertain.
- Published session remains history authority. Handle app/checkpoint/artifact/diagnostic commit gaps explicitly; no duplicate assistant or silent old-trace rewrite.
- No code/web/device tools, arbitrary historical replay, new approval workflow, compaction or startup model execution in this increment.
- Private artifacts may include derived learner wording. Bounded expiry/discard, no pickle, no checkpoint telemetry and truthful deletion limits are part of storage design.

## Implementation sequence after discussion

Eight meaningful slices: characterize agreed behavior; real saver/codec spike; pure identity/control/budget contracts; staged artifacts/reconciliation; authoritative Stop; chat graph integration; explicit Resume API/UI; independent review plus actual SIGKILL/restart/local-model/browser proof and full regression. Each slice uses small red/WIP/repair/green commits with code→test→fix, rather than one final feature commit. See design for concrete contracts/fault matrix and still-unverified choices.

## Evidence and limits

Research probe script/results remain ignored under `.local/verification/reports/workflow-resume/2026_12_01_checkpoint_probes.py` and `.json`. No live parser/model/topic data was used. Coordinator inspected them, checked installed versions and current official framework/PyPI metadata. The probes do not establish SQLite persistence, crash recovery, production serialization, image replay or UI correctness. Documentation engineering/link/diff checks validate these saved notes, not a working resume feature.

Research checkpoint `68bb26a`; design checkpoint `66669bd`. This synthesis preserves attribution and actual alternatives rather than reconstructing unrecorded decisions. Complete independent agent reports remain outstanding after usage reset; user discussion can proceed from the verified findings without treating the proposals as approved.


## Final scope decision — deferred, 1 December 2026

Tanmay chose to defer checkpointing as a good-to-have until a concrete need arises. This supersedes the proposed implementation sequence and pending scope/retry choices above; they are preserved as history, not approved work. Existing Regenerate provides the desired fresh answer after interruption. No Resume button, saver dependency, staged-output store, extra generation allowance or new Stop endpoint will be implemented for this increment.

Decision evidence: our short workflows already have saved-state recovery and explicit fresh attempts. Checkpoint reuse would save some completed search/decision work, but needs extra storage, freshness checks, lifecycle controls and reconciliation. The user does not currently need that optimization. LangGraph remains the workflow orchestrator; a durable saver is not required merely to use it.

Revisit when a real longer/costly workflow makes repeated completed work material, or the user explicitly chooses to study checkpointing. That future owner must revalidate dependencies and unresolved crash/budget contracts rather than treat this draft as implementation-ready. No claims of completed disk persistence or independent agent final reports are added.

The next recommended current-scope work is full R1 acceptance: validate existing user flows together and repair observed gaps. Broader interrupt approvals still need a concrete operation requiring them; compaction remains separately deferred. Neither constitutes an automatic authorization to implement another feature. This decision changes documentation/roadmap only; app behavior is unchanged.
