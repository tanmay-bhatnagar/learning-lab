"""LangGraph prerequisite execution graph and publication tests."""

from __future__ import annotations

import asyncio
import inspect
import json
import uuid
from collections.abc import AsyncIterator

import pytest

from lab.prerequisite_store import get_prerequisite_state, validate_prerequisite_state, write_prerequisite_attempt
from lab.errors import Conflict, InvalidInput
from lab.workflows.prerequisite_publication import discard_if_unpublished, published_assessment
from lab.workflows.prerequisites import (
    PREREQUISITE_ADMISSION_RECURSION_LIMIT,
    PREREQUISITE_EXECUTION_RECURSION_LIMIT,
    PrerequisiteAdmissionCapabilities,
    PrerequisiteExecutionBundle,
    admit_prerequisite_generation,
    build_prerequisite_graph_run,
    compile_prerequisite_admission_graph,
    compile_prerequisite_execution_graph,
    finalize_prerequisite_run,
)
from tests.workflow_graph_introspection import draw_mermaid, graph_callables, graph_edge_set
from lab.workflows.runtime import PublishOnce
from tests.test_web_prerequisites import (
    PrerequisiteFakeModel,
    _model_response,
    _prepared,
    _request,
    _seed_model_requirement,
)
from tests.test_prerequisite_store import _assessment as _saved_assessment, _attempt as _saved_attempt

NOW = "2026-10-20T00:00:00+00:00"
GENERIC_FAILURE = "Prerequisite generation could not be completed."


def _patch_prerequisite_writes(monkeypatch, replacement) -> None:
    import lab.workflows.prerequisite_publication as prereq_publication
    import lab.workflows.prerequisites as prereq_workflow

    monkeypatch.setattr(prereq_workflow, "write_prerequisite_attempt", replacement)
    monkeypatch.setattr(prereq_publication, "write_prerequisite_attempt", replacement)


async def _execution_bundle(client, topic, outline, section, body, *, model: PrerequisiteFakeModel):
    deps = client.app.state.deps

    caps = PrerequisiteAdmissionCapabilities(
        store=deps.store,
        profile_store=deps.profile_store,
        runtime_policy_path=deps.config.runtime_policy_path,
        now=lambda: "2026-10-20T00:00:00+00:00",
        new_attempt_ids=lambda: (uuid.uuid4().hex, uuid.uuid4().hex),
        register_active=lambda _attempt_id: None,
    )
    admitted = await admit_prerequisite_generation(
        compile_prerequisite_admission_graph(),
        capabilities=caps,
        topic_id=topic,
        file_id="paper-1",
        section_id=section["id"],
        revision=body["revision"],
        model=body["model"],
        context_limit=body["context_limit"],
        think=body.get("think"),
        goal=body.get("goal"),
        active_attempt_ids=set(),
    )
    return PrerequisiteExecutionBundle(
        store=deps.store,
        profile_store=deps.profile_store,
        model_backend=model,
        generation_lock=deps.model_generation_lock,
        topic_id=topic,
        file_id="paper-1",
        section_id=section["id"],
        revision=body["revision"],
        model=body["model"],
        context_limit=body["context_limit"],
        think=body.get("think"),
        attempt_id=admitted.attempt_id,
        assessment_id=admitted.assessment_id,
        attempt=admitted.attempt,
        plan=admitted.plan,
        selected_cv=admitted.selected_cv,
        cv_text=admitted.cv_text,
        now=lambda: "2026-10-20T00:00:00+00:00",
    )


async def _run_execution(client, topic, outline, section, body, *, model: PrerequisiteFakeModel):
    bundle = await _execution_bundle(client, topic, outline, section, body, model=model)
    publish_once = PublishOnce()
    handle = build_prerequisite_graph_run(
        graph=compile_prerequisite_execution_graph(),
        bundle=bundle,
        publish_once=publish_once,
    )
    events: list[dict[str, object]] = []
    async for event in handle.run.events():
        events.append(dict(event))
    return events, handle, bundle


PREREQUISITE_EXECUTION_NODE_NAMES = (
    "generate_buffered",
    "publish_stream_failure",
    "check_current_inputs",
    "validate_requirements",
    "register_pending",
    "publish_assessment",
)

# Documented in docs/workflows.md (conditional generate_buffered branches)
PREREQUISITE_EXECUTION_EDGES = frozenset(
    {
        ("__start__", "generate_buffered", None, False),
        ("generate_buffered", "check_current_inputs", "success", True),
        ("generate_buffered", "publish_stream_failure", "stream_failure", True),
        ("publish_stream_failure", "__end__", None, False),
        ("check_current_inputs", "validate_requirements", None, False),
        ("validate_requirements", "register_pending", None, False),
        ("register_pending", "publish_assessment", None, False),
        ("publish_assessment", "__end__", None, False),
    }
)


@pytest.mark.anyio
async def test_execution_compiled_graph_matches_documented_topology() -> None:
    compiled = compile_prerequisite_execution_graph()
    text = draw_mermaid(compiled)
    for name in PREREQUISITE_EXECUTION_NODE_NAMES:
        assert name in text
    assert graph_edge_set(compiled) == PREREQUISITE_EXECUTION_EDGES


def test_execution_callables_are_async() -> None:
    compiled = compile_prerequisite_execution_graph()
    assert all(inspect.iscoroutinefunction(fn) for _name, fn in graph_callables(compiled))


@pytest.mark.anyio
async def test_success_registers_pending_then_publishes_assessment(tmp_path) -> None:
    client, topic, outline, model, _cv = _prepared(tmp_path)
    section = outline["sections"][0]
    body = _request(outline)
    events, handle, bundle = await _run_execution(client, topic, outline, section, body, model=model)

    state = get_prerequisite_state(client.app.state.deps.store, topic, "paper-1")
    profile = client.app.state.deps.profile_store.read_proficiency()
    assert events == [
        {"type": "progress", "attempt_id": bundle.attempt_id, "phase": "generating"},
        {
            "type": "done",
            "attempt_id": bundle.attempt_id,
            "assessment": state["assessments"][-1],
            "proficiency_revision": profile["revision"],
            "attempt": state["attempts"][-1],
        },
    ]
    assert state["attempts"][-1] == {**bundle.attempt, "status": "completed", "finished_at": NOW, "diagnostic": None}
    assessment = state["assessments"][-1]
    assert assessment["finished_at"] == NOW
    assert assessment["sources"] == bundle.plan["source_metadata"]
    assert [entry["requirement_id"] for entry in profile["entries"]] == [
        item["requirement_id"] for item in assessment["requirements"]
    ]
    assert {entry["assessment_id"] for entry in profile["entries"]} == {bundle.assessment_id}
    assert handle.context.artifacts.terminal is True
    assert model.stream_closed is True
    assert handle.context.artifacts.stream is None


@pytest.mark.anyio
async def test_late_graph_failure_after_assessment_publication_does_not_emit_done(tmp_path, monkeypatch) -> None:
    import lab.workflows.prerequisites as prerequisite_workflow

    original = prerequisite_workflow.publish_assessment

    async def fail_after_publication(state, runtime):
        await original(state, runtime)
        raise RuntimeError("synthetic late graph failure")

    monkeypatch.setattr(prerequisite_workflow, "publish_assessment", fail_after_publication)
    client, topic, outline, model, _cv = _prepared(tmp_path)
    section = outline["sections"][0]
    events, _handle, bundle = await _run_execution(client, topic, outline, section, _request(outline), model=model)
    durable = get_prerequisite_state(client.app.state.deps.store, topic, "paper-1")

    assert len(durable["assessments"]) == 1
    assert durable["attempts"][-1]["status"] == "completed"
    assert events[-1] == {
        "type": "error",
        "attempt_id": bundle.attempt_id,
        "message": "The assessment was saved, but a workflow error occurred afterward.",
    }
    assert all(event["type"] != "done" for event in events)


@pytest.mark.anyio
@pytest.mark.parametrize("behavior", ["error", "eof"], ids=["provider-error", "early-eof"])
async def test_provider_error_or_eof_terminal_without_assessment(tmp_path, behavior: str) -> None:
    model = PrerequisiteFakeModel(behavior=behavior)
    client, topic, outline, model, _cv = _prepared(tmp_path, model=model)
    section = outline["sections"][0]
    events, _handle, bundle = await _run_execution(client, topic, outline, section, _request(outline), model=model)

    assert events[-1]["type"] == "error"
    if behavior == "error":
        assert events[-1]["message"] == "The local model could not complete prerequisite generation."
    else:
        assert events[-1]["message"] == "The model stream ended before completion."
    state = get_prerequisite_state(client.app.state.deps.store, topic, "paper-1")
    assert state["assessments"] == []
    assert state["attempts"][-1]["status"] == "error"
    assert client.app.state.deps.profile_store.read_proficiency()["entries"] == []
    assert bundle.attempt_id == events[-1]["attempt_id"]


@pytest.mark.anyio
async def test_cv_changed_during_generation_prevents_registration(tmp_path) -> None:
    model = PrerequisiteFakeModel()
    client, topic, outline, model, _cv = _prepared(tmp_path, model=model)
    profile_store = client.app.state.deps.profile_store
    next_cv = profile_store.register_cv(
        "Next CV.pdf", b"second original", "Changed synthetic background", {"status": "ready"}
    )

    def change_selection() -> None:
        profile = profile_store.read_profile()
        profile_store.select_cv(next_cv["id"], expected_revision=profile["revision"])

    model.on_done = change_selection
    section = outline["sections"][0]
    events, _, _ = await _run_execution(client, topic, outline, section, _request(outline), model=model)

    assert events[-1]["type"] == "error"
    assert events[-1]["message"] == "The selected CV changed while prerequisites were generating; retry."
    assert profile_store.read_proficiency()["entries"] == []


@pytest.mark.anyio
async def test_ambiguous_save_recognizes_published_assessment(tmp_path, monkeypatch) -> None:
    client, topic, outline, model, _cv = _prepared(tmp_path)
    section = outline["sections"][0]
    bundle = await _execution_bundle(client, topic, outline, section, _request(outline), model=model)

    def publish_then_raise(*args, assessment=None, **kwargs) -> None:
        write_prerequisite_attempt(*args, assessment=assessment, **kwargs)
        if assessment is not None:
            raise OSError("synthetic post-publish acknowledgement loss")

    _patch_prerequisite_writes(monkeypatch, publish_then_raise)
    publish_once = PublishOnce()
    handle = build_prerequisite_graph_run(
        graph=compile_prerequisite_execution_graph(),
        bundle=bundle,
        publish_once=publish_once,
    )
    events = [dict(event) async for event in handle.run.events()]

    state = get_prerequisite_state(client.app.state.deps.store, topic, "paper-1")
    assert events[-1] == {
        "type": "done",
        "attempt_id": bundle.attempt_id,
        "assessment": state["assessments"][-1],
        "proficiency_revision": client.app.state.deps.profile_store.read_proficiency()["revision"],
        "attempt": state["attempts"][-1],
    }
    assert state["attempts"][-1]["status"] == "completed"


def test_publication_recovery_matches_attempt_and_preserves_published_retry(tmp_path) -> None:
    client, topic, _outline, _model, cv = _prepared(tmp_path)
    deps = client.app.state.deps
    assessment_id = "assessment-1"
    failed_start = {
        **_saved_attempt(attempt_id="failed-attempt", assessment_id=assessment_id),
        "topic_id": topic,
        "file_id": "paper-1",
    }
    failed = {
        **failed_start,
        "status": "error",
        "finished_at": NOW,
        "diagnostic": GENERIC_FAILURE,
    }
    completed_start = {
        **_saved_attempt(attempt_id="completed-attempt", assessment_id=assessment_id),
        "topic_id": topic,
        "file_id": "paper-1",
    }
    completed = {**completed_start, "status": "completed", "finished_at": NOW}
    assessment = {
        **_saved_assessment(attempt_id="completed-attempt", assessment_id=assessment_id),
        "topic_id": topic,
        "file_id": "paper-1",
        "finished_at": NOW,
    }
    write_prerequisite_attempt(deps.store, topic, "paper-1", failed_start)
    write_prerequisite_attempt(deps.store, topic, "paper-1", failed)
    write_prerequisite_attempt(deps.store, topic, "paper-1", completed_start)
    write_prerequisite_attempt(deps.store, topic, "paper-1", completed, assessment=assessment)

    state = get_prerequisite_state(deps.store, topic, "paper-1")
    assert validate_prerequisite_state(state, topic_id=topic, file_id="paper-1") == state
    assert [(item["id"], item["status"], item["assessment_id"]) for item in state["attempts"]] == [
        ("failed-attempt", "error", assessment_id),
        ("completed-attempt", "completed", assessment_id),
    ]
    assert published_assessment(state, "failed-attempt", assessment_id) is None
    assert published_assessment(state, "completed-attempt", assessment_id) == assessment

    _seed_model_requirement(deps.profile_store, cv, topic, assessment_id)
    discard_if_unpublished(
        deps.profile_store,
        deps.store,
        topic,
        "paper-1",
        "failed-attempt",
        assessment_id,
    )

    entries = deps.profile_store.read_proficiency()["entries"]
    assert len(entries) == 1
    assert entries[0]["assessment_id"] == assessment_id
    assert entries[0]["concept"] == "Synthetic pending concept"


@pytest.mark.anyio
async def test_unreadable_state_keeps_rows_and_emits_uncertainty(tmp_path, monkeypatch) -> None:
    client, topic, outline, model, _cv = _prepared(tmp_path)
    section = outline["sections"][0]
    bundle = await _execution_bundle(client, topic, outline, section, _request(outline), model=model)
    deps = client.app.state.deps

    def corrupt_after_write(*args, assessment=None, **kwargs) -> None:
        if assessment is not None:
            path = deps.store.file_path(topic, "paper-1.prerequisites.json")
            path.write_text("{unreadable", encoding="utf-8")
            raise OSError("synthetic state readback failure")
        return write_prerequisite_attempt(*args, assessment=assessment, **kwargs)

    _patch_prerequisite_writes(monkeypatch, corrupt_after_write)
    publish_once = PublishOnce()
    handle = build_prerequisite_graph_run(
        graph=compile_prerequisite_execution_graph(),
        bundle=bundle,
        publish_once=publish_once,
    )
    events = [dict(event) async for event in handle.run.events()]

    assert events[-1] == {
        "type": "error",
        "attempt_id": bundle.attempt_id,
        "message": "Could not verify whether prerequisites were saved; retry after checking the saved state.",
    }
    assert len(deps.profile_store.read_proficiency()["entries"]) == 2


@pytest.mark.anyio
async def test_failure_cleanup_preserves_manual_and_answered_rows(tmp_path, monkeypatch) -> None:
    client, topic, outline, model, _cv = _prepared(tmp_path)
    section = outline["sections"][0]
    deps = client.app.state.deps
    deps.profile_store.add_proficiency(
        concept="Manual Python",
        comfort="refresher",
        notes="Keep my own note",
        expected_revision=0,
    )
    response = json.loads(_model_response())
    response["requirements"].append(
        {
            "concept": "Statistics",
            "reason": "The section interprets likelihoods.",
            "source_labels": ["S1"],
            "cv_background": "not_stated",
            "cv_source_labels": [],
            "cv_quote": "",
        }
    )
    model.output = json.dumps(response)
    bundle = await _execution_bundle(client, topic, outline, section, _request(outline), model=model)

    def fail_publication(*args, assessment=None, **kwargs) -> None:
        if assessment is not None:
            profile = deps.profile_store.read_proficiency()
            generated = [entry for entry in profile["entries"] if entry.get("assessment_id") == bundle.assessment_id]
            deps.profile_store.save_proficiency_batch(
                additions=[],
                updates=[
                    {"id": generated[0]["id"], "comfort": "comfortable"},
                    {"id": generated[1]["id"], "notes": "Learner added this"},
                ],
                expected_revision=profile["revision"],
            )
            raise OSError("synthetic unpublished assessment write failure")
        return write_prerequisite_attempt(*args, assessment=assessment, **kwargs)

    _patch_prerequisite_writes(monkeypatch, fail_publication)
    publish_once = PublishOnce()
    handle = build_prerequisite_graph_run(
        graph=compile_prerequisite_execution_graph(),
        bundle=bundle,
        publish_once=publish_once,
    )
    events = [dict(event) async for event in handle.run.events()]

    failed = {**bundle.attempt, "status": "error", "finished_at": NOW, "diagnostic": GENERIC_FAILURE}
    assert events[-1] == {
        "type": "error",
        "attempt_id": bundle.attempt_id,
        "message": GENERIC_FAILURE,
        "attempt": failed,
    }
    assert get_prerequisite_state(deps.store, topic, "paper-1")["attempts"][-1] == failed
    profile = deps.profile_store.read_proficiency()
    rows = [entry for entry in profile["entries"] if entry["source_kind"] == "model_requirement"]
    assert sorted((entry["concept"], entry["comfort"], entry["notes"]) for entry in rows) == [
        ("Basic programming", "comfortable", ""),
        ("Probability", None, "Learner added this"),
    ]
    manual = [entry for entry in profile["entries"] if entry["source_kind"] == "user_manual"]
    assert [(entry["concept"], entry["notes"]) for entry in manual] == [("Manual Python", "Keep my own note")]


def _leaked_queue_get_tasks() -> list[asyncio.Task[object]]:
    return [
        item
        for item in asyncio.all_tasks()
        if item is not asyncio.current_task() and not item.done() and "Queue.get" in repr(item)
    ]


@pytest.mark.anyio
async def test_execution_consumer_leaves_no_queue_get_tasks(tmp_path) -> None:
    client, topic, outline, model, _cv = _prepared(tmp_path)
    section = outline["sections"][0]
    events, handle, _ = await _run_execution(client, topic, outline, section, _request(outline), model=model)
    assert events[-1]["type"] == "done"
    await handle.run.cancel_and_wait()
    assert _leaked_queue_get_tasks() == []


def test_recursion_limits_cover_each_documented_graph_with_two_spare_steps() -> None:
    assert PREREQUISITE_ADMISSION_RECURSION_LIMIT == 8
    assert PREREQUISITE_EXECUTION_RECURSION_LIMIT == len(PREREQUISITE_EXECUTION_NODE_NAMES) + 2 == 8


@pytest.mark.anyio
async def test_execution_handle_streams_through_a_bounded_progress_only_sink(tmp_path) -> None:
    client, topic, outline, model, _cv = _prepared(tmp_path)
    bundle = await _execution_bundle(client, topic, outline, outline["sections"][0], _request(outline), model=model)
    handle = build_prerequisite_graph_run(
        graph=compile_prerequisite_execution_graph(),
        bundle=bundle,
        publish_once=PublishOnce(),
    )
    sink = handle.context.sink

    assert handle.run._sink is sink
    assert sink._queue.maxsize == 8
    for kind in ("token", "thinking", "done", "error", "started"):
        with pytest.raises(TypeError):
            await sink.send({"type": kind, "attempt_id": bundle.attempt_id})
    assert sink._queue.empty()


def _graph_run(bundle):
    return build_prerequisite_graph_run(
        graph=compile_prerequisite_execution_graph(),
        bundle=bundle,
        publish_once=PublishOnce(),
    )


async def _consume(handle) -> list[dict[str, object]]:
    return [dict(event) async for event in handle.run.events()]


@pytest.mark.anyio
async def test_stop_after_durable_publication_never_relabels_the_completed_attempt(tmp_path, monkeypatch) -> None:
    client, topic, outline, model, _cv = _prepared(tmp_path)
    deps = client.app.state.deps
    bundle = await _execution_bundle(client, topic, outline, outline["sections"][0], _request(outline), model=model)
    handle = _graph_run(bundle)
    consumer: asyncio.Task[list[dict[str, object]]] | None = None

    def publish_then_stop(*args, assessment=None, **kwargs) -> None:
        write_prerequisite_attempt(*args, assessment=assessment, **kwargs)
        if assessment is not None:
            assert consumer is not None
            consumer.cancel()

    _patch_prerequisite_writes(monkeypatch, publish_then_stop)
    consumer = asyncio.create_task(_consume(handle))
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(consumer, timeout=5)
    unregistered: list[str] = []
    await asyncio.wait_for(
        finalize_prerequisite_run(handle, unregister_active=unregistered.append, attempt_id=bundle.attempt_id),
        timeout=5,
    )

    state = get_prerequisite_state(deps.store, topic, "paper-1")
    assert [item["status"] for item in state["attempts"]] == ["completed"]
    assert [item["assessment_id"] for item in state["assessments"]] == [bundle.assessment_id]
    assert len(deps.profile_store.read_proficiency()["entries"]) == 2
    assert unregistered == [bundle.attempt_id]


@pytest.mark.anyio
async def test_stop_mid_stream_publishes_one_cancelled_attempt_and_closes_the_provider(tmp_path, monkeypatch) -> None:
    model = PrerequisiteFakeModel()
    model.hold_after_token = True
    client, topic, outline, model, _cv = _prepared(tmp_path, model=model)
    deps = client.app.state.deps
    bundle = await _execution_bundle(client, topic, outline, outline["sections"][0], _request(outline), model=model)
    handle = _graph_run(bundle)
    writes: list[str] = []

    def record_write(*args, assessment=None, **kwargs) -> None:
        writes.append(args[3]["status"])
        write_prerequisite_attempt(*args, assessment=assessment, **kwargs)

    _patch_prerequisite_writes(monkeypatch, record_write)
    consumer = asyncio.create_task(_consume(handle))
    await asyncio.wait_for(model.token_sent.wait(), timeout=5)
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(consumer, timeout=5)
    unregistered: list[str] = []
    for _ in range(2):
        await asyncio.wait_for(
            finalize_prerequisite_run(handle, unregister_active=unregistered.append, attempt_id=bundle.attempt_id),
            timeout=5,
        )

    cancelled = {
        **bundle.attempt,
        "status": "cancelled",
        "finished_at": NOW,
        "diagnostic": "Generation was cancelled before completion.",
    }
    state = get_prerequisite_state(deps.store, topic, "paper-1")
    assert state["attempts"] == [cancelled]
    assert state["assessments"] == []
    assert writes == ["cancelled"]
    assert model.stream_closed is True
    assert handle.context.artifacts.terminal is True
    assert unregistered == [bundle.attempt_id, bundle.attempt_id]
    assert deps.profile_store.read_proficiency()["entries"] == []


@pytest.mark.anyio
async def test_cancellation_save_failure_leaves_the_attempt_recoverable_and_still_unregisters(
    tmp_path, monkeypatch
) -> None:
    model = PrerequisiteFakeModel()
    model.hold_after_token = True
    client, topic, outline, model, _cv = _prepared(tmp_path, model=model)
    deps = client.app.state.deps
    bundle = await _execution_bundle(client, topic, outline, outline["sections"][0], _request(outline), model=model)
    handle = _graph_run(bundle)

    def refuse_write(*_args, **_kwargs) -> None:
        raise OSError("synthetic cancellation save failure")

    _patch_prerequisite_writes(monkeypatch, refuse_write)
    consumer = asyncio.create_task(_consume(handle))
    await asyncio.wait_for(model.token_sent.wait(), timeout=5)
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(consumer, timeout=5)
    unregistered: list[str] = []
    await asyncio.wait_for(
        finalize_prerequisite_run(handle, unregister_active=unregistered.append, attempt_id=bundle.attempt_id),
        timeout=5,
    )

    assert get_prerequisite_state(deps.store, topic, "paper-1")["attempts"] == [bundle.attempt]
    assert handle.context.artifacts.terminal is False
    assert unregistered == [bundle.attempt_id]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "message"),
    [
        (Conflict("Synthetic conflict reason."), "Synthetic conflict reason."),
        (InvalidInput("Synthetic invalid reason."), "Synthetic invalid reason."),
        (RuntimeError("PRIVATE runtime detail"), GENERIC_FAILURE),
        (OSError("PRIVATE os detail"), GENERIC_FAILURE),
        (KeyError("PRIVATE key"), GENERIC_FAILURE),
    ],
    ids=["conflict", "invalid-input", "runtime-error", "os-error", "key-error"],
)
async def test_graph_exceptions_publish_only_domain_reasons(tmp_path, monkeypatch, error, message) -> None:
    import lab.workflows.prerequisites as prerequisite_workflow

    ran: list[str] = []

    async def fail(state, runtime):
        ran.append(runtime.context.bundle.attempt_id)
        del state
        raise error

    monkeypatch.setattr(prerequisite_workflow, "check_current_inputs", fail)
    client, topic, outline, model, _cv = _prepared(tmp_path)
    events, handle, bundle = await _run_execution(
        client, topic, outline, outline["sections"][0], _request(outline), model=model
    )

    failed = {**bundle.attempt, "status": "error", "finished_at": NOW, "diagnostic": message}
    assert events == [
        {"type": "progress", "attempt_id": bundle.attempt_id, "phase": "generating"},
        {"type": "error", "attempt_id": bundle.attempt_id, "message": message, "attempt": failed},
    ]
    assert ran == [bundle.attempt_id]
    assert get_prerequisite_state(client.app.state.deps.store, topic, "paper-1")["attempts"] == [failed]
    assert client.app.state.deps.profile_store.read_proficiency()["entries"] == []
    assert handle.context.artifacts.terminal is True


@pytest.mark.anyio
async def test_long_domain_reason_is_streamed_whole_but_saved_within_the_diagnostic_limit(
    tmp_path, monkeypatch
) -> None:
    import lab.workflows.prerequisites as prerequisite_workflow

    reason = "R" * 2100

    async def fail(state, runtime):
        del state, runtime
        raise Conflict(reason)

    monkeypatch.setattr(prerequisite_workflow, "validate_requirements", fail)
    client, topic, outline, model, _cv = _prepared(tmp_path)
    events, _handle, bundle = await _run_execution(
        client, topic, outline, outline["sections"][0], _request(outline), model=model
    )

    saved = get_prerequisite_state(client.app.state.deps.store, topic, "paper-1")["attempts"][-1]
    assert events[-1]["message"] == reason
    assert saved["diagnostic"] == "R" * 2000
    assert events[-1]["attempt"] == saved


@pytest.mark.anyio
async def test_graph_exception_after_another_writer_finished_the_attempt_reuses_that_record(
    tmp_path, monkeypatch
) -> None:
    import lab.workflows.prerequisites as prerequisite_workflow

    client, topic, outline, model, _cv = _prepared(tmp_path)
    deps = client.app.state.deps
    bundle = await _execution_bundle(client, topic, outline, outline["sections"][0], _request(outline), model=model)
    interrupted = {
        **bundle.attempt,
        "status": "interrupted",
        "finished_at": "2026-10-19T00:00:00+00:00",
        "diagnostic": "Generation ended before completion. Retry the prerequisite assessment.",
    }

    async def finish_elsewhere_then_fail(state, runtime):
        del state, runtime
        write_prerequisite_attempt(deps.store, topic, "paper-1", interrupted)
        raise Conflict("Synthetic late conflict.")

    monkeypatch.setattr(prerequisite_workflow, "check_current_inputs", finish_elsewhere_then_fail)
    events = await _consume(_graph_run(bundle))

    assert events[-1] == {
        "type": "error",
        "attempt_id": bundle.attempt_id,
        "message": "Synthetic late conflict.",
        "attempt": interrupted,
    }
    assert get_prerequisite_state(deps.store, topic, "paper-1")["attempts"] == [interrupted]


@pytest.mark.anyio
async def test_unsaveable_graph_failure_reports_uncertainty_and_stays_recoverable(tmp_path, monkeypatch) -> None:
    import lab.workflows.prerequisites as prerequisite_workflow

    async def fail(state, runtime):
        del state, runtime
        raise Conflict("Synthetic conflict reason.")

    def refuse_write(*_args, **_kwargs) -> None:
        raise OSError("synthetic failure save error")

    client, topic, outline, model, _cv = _prepared(tmp_path)
    deps = client.app.state.deps
    bundle = await _execution_bundle(client, topic, outline, outline["sections"][0], _request(outline), model=model)
    monkeypatch.setattr(prerequisite_workflow, "check_current_inputs", fail)
    _patch_prerequisite_writes(monkeypatch, refuse_write)
    handle = _graph_run(bundle)
    events = await _consume(handle)

    assert events[-1] == {
        "type": "error",
        "attempt_id": bundle.attempt_id,
        "message": "Prerequisites could not be saved; retry after checking the saved state.",
    }
    assert get_prerequisite_state(deps.store, topic, "paper-1")["attempts"] == [bundle.attempt]
    assert handle.context.artifacts.terminal is False
