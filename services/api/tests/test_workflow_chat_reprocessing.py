"""Admission behavior for explicit answer-version generation."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest

from lab.chat_paths import upgrade_session
from lab.errors import Conflict
from lab.chat_reprocessing import (
    ReprocessSpec,
    ReprocessingReplay,
    accept_reprocessing,
    canonical_view,
)
from lab.query_traces import list_traces, trace_path
from lab.web.app import create_app
from lab.web.locks import acquire_topic_lock
from lab.web.settings_store import load_settings
from lab.workflows.chat import admit_chat, build_chat_graphs
from tests.fakes import FakeModel


def _history() -> dict[str, object]:
    return {
        "messages": [
            {"role": "user", "content": "ORIGINAL_QUESTION_CANARY", "file_ids": []},
            {"role": "assistant", "content": "OLD_ANSWER_CANARY", "thinking": "OLD_THINKING_CANARY"},
            {"role": "user", "content": "LATER_QUESTION_CANARY", "file_ids": []},
            {"role": "assistant", "content": "LATER_ANSWER_CANARY"},
        ]
    }


def _resources(tmp_path: Path, *, model: FakeModel | None = None):
    app = create_app(
        tmp_path / "Learning",
        tmp_path / "settings.json",
        model_backend=model or FakeModel(),
        profile_root=tmp_path / "Profile",
    )
    deps = app.state.deps
    topic = deps.store.create("Workflow reprocessing")["id"]
    return deps, topic, model or deps.model_backend


def _spec(session: dict[str, object]) -> ReprocessSpec:
    view = canonical_view(session)
    return ReprocessSpec(
        request_id=str(uuid4()),
        target_message_id=view["messages"][0]["id"],
        path_id=view["active_path_id"],
        session_revision=view["session_revision"],
        question="EDITED_QUESTION_CANARY",
        file_ids=(),
        model="fake",
        think=None,
        context_limit=8192,
        extra_search=False,
    )


async def _admit(
    deps,
    topic: str,
    spec: ReprocessSpec,
    *,
    acquire_lease=None,
    reprocessing: ReprocessSpec | None = None,
    path_id: str | None = None,
    session_revision_value: str | None = None,
):
    async def acquire():
        return await acquire_topic_lock(deps.locks, topic, reject_if_busy=True)

    return await admit_chat(
        store=deps.store,
        profile_store=deps.profile_store,
        model_backend=deps.model_backend,
        retriever=deps.retriever,
        embedder=deps.embedder(),
        runtime_policy_path=deps.config.runtime_policy_path,
        acquire_lease=acquire_lease or acquire,
        load_settings_fn=load_settings,
        topic_id=topic,
        conversation_id="default",
        message=spec.question,
        file_ids=list(spec.file_ids),
        model=spec.model,
        think=spec.think,
        context_limit=spec.context_limit,
        extra_search=spec.extra_search,
        admission_graph=build_chat_graphs().admission,
        reprocessing=reprocessing,
        path_id=spec.path_id if path_id is None and reprocessing is not None else path_id,
        session_revision_value=(
            spec.session_revision
            if session_revision_value is None and reprocessing is not None
            else session_revision_value
        ),
    )


def test_admission_uses_exact_regeneration_prefix_but_keeps_full_session(tmp_path):
    deps, topic, model = _resources(tmp_path)
    original = upgrade_session(_history())
    deps.store.save_session(topic, original)
    spec = _spec(original)
    admitted = asyncio.run(_admit(deps, topic, spec, reprocessing=spec))
    try:
        prompt_text = "\n".join(str(message.get("content", "")) for message in admitted.plan["prompt"])
        saved = deps.store.session(topic)
        assert "EDITED_QUESTION_CANARY" in prompt_text
        assert "ORIGINAL_QUESTION_CANARY" not in prompt_text
        assert "OLD_ANSWER_CANARY" not in prompt_text
        assert "OLD_THINKING_CANARY" not in prompt_text
        assert "LATER_QUESTION_CANARY" not in prompt_text
        assert "LATER_ANSWER_CANARY" not in prompt_text
        assert [item["content"] for item in saved["messages"][:4]] == [item["content"] for item in original["messages"]]
        assert saved["active_path_id"] == spec.path_id
        assert len(saved["messages"]) == 5
        assert saved["messages"][-1]["content"] == spec.question
        assert saved["paths"][-1]["origin"] == {
            "path_id": spec.path_id,
            "question_message_id": spec.target_message_id,
        }
        assert model.calls == []
    finally:
        admitted.lease.release()
        admitted.trace.persist("cancelled", "preflight")


def test_duplicate_accepted_reprocessing_replays_before_trace_lease_or_model(tmp_path):
    deps, topic, model = _resources(tmp_path)
    session = upgrade_session(_history())
    spec = _spec(session)
    accepted = accept_reprocessing(session, spec, operation_id=str(uuid4()), turn_id=str(uuid4()))
    deps.store.save_session(topic, accepted)
    lease_acquisitions: list[bool] = []

    async def acquire():
        lease_acquisitions.append(True)
        return await acquire_topic_lock(deps.locks, topic, reject_if_busy=True)

    with pytest.raises(ReprocessingReplay) as replay:
        asyncio.run(_admit(deps, topic, spec, acquire_lease=acquire, reprocessing=spec))

    assert replay.value.operation["reprocessing"]["request_id"] == spec.request_id
    assert lease_acquisitions == []
    assert model.calls == []
    assert list_traces(trace_path(deps.store.topic(topic)), conversation_id="default", limit=10) == []
    assert deps.store.session(topic) == accepted


def test_locked_replay_check_catches_request_accepted_after_pretrace_check(tmp_path):
    deps, topic, model = _resources(tmp_path)
    session = upgrade_session(_history())
    deps.store.save_session(topic, session)
    spec = _spec(session)
    acquired = []

    async def acquire_and_accept():
        lease = await acquire_topic_lock(deps.locks, topic, reject_if_busy=True)
        accepted = accept_reprocessing(session, spec, operation_id=str(uuid4()), turn_id=str(uuid4()))
        deps.store.save_session(topic, accepted)
        acquired.append(lease)
        return lease

    with pytest.raises(ReprocessingReplay):
        asyncio.run(_admit(deps, topic, spec, acquire_lease=acquire_and_accept, reprocessing=spec))

    assert len(acquired) == 1
    assert deps.locks[topic].locked() is False
    assert model.calls == []
    traces = list_traces(trace_path(deps.store.topic(topic)), conversation_id="default", limit=10)
    assert len(traces) == 1
    assert traces[0]["status"] == "rejected"
    assert traces[0]["error"]["code"] == "already_accepted"


def test_normal_admission_requires_path_revision_for_versioned_session(tmp_path):
    deps, topic, model = _resources(tmp_path)
    session = upgrade_session(_history())
    deps.store.save_session(topic, session)
    spec = _spec(session)

    with pytest.raises(Conflict, match="(?i)conversation"):
        asyncio.run(_admit(deps, topic, spec, reprocessing=None))

    saved = deps.store.session(topic)
    assert saved == session
    assert model.calls == []
    traces = list_traces(trace_path(deps.store.topic(topic)), conversation_id="default", limit=10)
    assert len(traces) == 1
    assert traces[0]["user_saved"] is False
