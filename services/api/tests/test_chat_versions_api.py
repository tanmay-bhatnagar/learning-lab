"""HTTP contract for answer versions: validation, selection tokens and saved continuations."""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from lab.web.app import create_app
from lab.web.locks import acquire_topic_lock
from tests.fakes import FakeModel

LEGACY = {
    "messages": [
        {"role": "user", "content": "FIRST_QUESTION", "file_ids": []},
        {"role": "assistant", "content": "FIRST_ANSWER", "thinking": "FIRST_THINKING"},
        {"role": "user", "content": "SECOND_QUESTION", "file_ids": []},
        {"role": "assistant", "content": "SECOND_ANSWER"},
    ],
    "context": {"used": 40, "limit": 32768, "estimated": True, "truncated_messages": 0},
}


def _setup(tmp_path, *, named: bool = False):
    model = FakeModel(token_text="GENERATED_ANSWER")
    app = create_app(
        tmp_path / "Learning", tmp_path / "settings.json", profile_root=tmp_path / "Profile", model_backend=model
    )
    store = app.state.deps.store
    topic = store.create("Versions HTTP")["id"]
    conversation = store.create_conversation(topic, "Named")["id"] if named else "default"
    store.save_session(topic, json.loads(json.dumps(LEGACY)), conversation)
    base = f"/api/topics/{topic}" + (f"/conversations/{conversation}" if named else "")
    name = f"conversation_{conversation}.json" if named else "session.json"
    return TestClient(app, raise_server_exceptions=False), app, store, topic, conversation, base, model, name


def _view(client, base):
    response = client.get(base + "/messages?include_versions=true")
    assert response.status_code == 200, response.text
    return response.json()


def _body(view, index: int = 0, **updates):
    return {
        "request_id": str(uuid4()),
        "target_message_id": view["messages"][index]["id"],
        "path_id": view["active_path_id"],
        "session_revision": view["session_revision"],
        "question": "EDITED_QUESTION",
        "file_ids": [],
        "model": "fake",
        "context_limit": 32768,
        "extra_search": False,
        **updates,
    }


def _events(response):
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def _topic_files(store, topic):
    return {path.name: path.read_bytes() for path in store.topic(topic).iterdir() if path.is_file()}


def _session_files(store, topic):
    return {
        name: data
        for name, data in _topic_files(store, topic).items()
        if name.startswith(("session.json", "conversation_", "conversations.json"))
    }


@pytest.mark.parametrize(
    "updates",
    [
        pytest.param({"request_id": "not-a-uuid"}, id="request-id"),
        pytest.param({"target_message_id": "ABCDEF01-2345-4789-ABCD-EF0123456789"}, id="uppercase-target"),
        pytest.param({"path_id": "abcdef0123454789abcdef0123456789"}, id="unhyphenated-path"),
        pytest.param({"session_revision": "A" * 64}, id="uppercase-revision"),
        pytest.param({"session_revision": "a" * 63}, id="short-revision"),
        pytest.param({"question": ""}, id="empty-question"),
        pytest.param({"extra_search": "false"}, id="string-extra-search"),
        pytest.param({"context_limit": 512}, id="small-context"),
        pytest.param({"unexpected": True}, id="extra-field"),
        pytest.param({"session_revision": None}, id="null-revision"),
    ],
)
def test_reprocess_schema_violations_are_refused_before_any_effect(tmp_path, updates):
    client, _app, store, topic, _conversation, base, model, _name = _setup(tmp_path)
    view = _view(client, base)
    before = _topic_files(store, topic)

    response = client.post(base + "/reprocess", json=_body(view, **updates))

    assert response.status_code == 422
    assert _topic_files(store, topic) == before
    assert model.calls == []


def test_reprocess_requires_every_selection_field(tmp_path):
    client, _app, store, topic, _conversation, base, model, _name = _setup(tmp_path)
    view = _view(client, base)
    before = _topic_files(store, topic)

    for field in ("request_id", "target_message_id", "path_id", "session_revision", "question", "model"):
        body = _body(view)
        body.pop(field)
        assert client.post(base + "/reprocess", json=body).status_code == 422

    assert _topic_files(store, topic) == before
    assert model.calls == []


@pytest.mark.parametrize(
    "updates",
    [
        pytest.param({"path_id": "nope"}, id="path-not-uuid"),
        pytest.param({"session_revision": "nope"}, id="revision-not-hex"),
        pytest.param({"extra": 1}, id="extra-field"),
    ],
)
def test_path_selection_schema_violations_are_refused(tmp_path, updates):
    client, _app, store, topic, _conversation, base, _model, _name = _setup(tmp_path)
    view = _view(client, base)
    before = _topic_files(store, topic)

    response = client.put(
        base + "/path",
        json={"path_id": view["active_path_id"], "session_revision": view["session_revision"], **updates},
    )

    assert response.status_code == 422
    assert _topic_files(store, topic) == before


@pytest.mark.parametrize("named", [False, True])
@pytest.mark.parametrize(
    ("target", "status"),
    [
        pytest.param("assistant", 400, id="assistant-target"),
        pytest.param("unknown", 400, id="unknown-target"),
        pytest.param("hidden", 400, id="question-on-another-path"),
        pytest.param("inactive-path", 409, id="inactive-path"),
        pytest.param("unknown-path", 409, id="unknown-path"),
        pytest.param("stale", 409, id="stale-revision"),
    ],
)
def test_ineligible_targets_save_no_candidate_and_call_no_model(tmp_path, named, target, status):
    client, _app, store, topic, conversation, base, model, _name = _setup(tmp_path, named=named)
    first = client.post(base + "/reprocess", json=_body(_view(client, base), 2))
    assert first.status_code == 200
    view = _view(client, base)
    hidden = next(alternative for alternative in view["versions"][1]["alternatives"] if not alternative["selected"])
    updates = {
        "assistant": {"target_message_id": view["messages"][1]["id"]},
        "unknown": {"target_message_id": str(uuid4())},
        "hidden": {"target_message_id": hidden["message_id"]},
        "inactive-path": {"path_id": hidden["path_id"]},
        "unknown-path": {"path_id": str(uuid4())},
        "stale": {"session_revision": "0" * 64},
    }[target]
    saved = store.session(topic, conversation)
    calls = len(model.calls)

    response = client.post(base + "/reprocess", json=_body(view, **updates))

    assert response.status_code == status
    assert store.session(topic, conversation) == saved
    assert len(model.calls) == calls


def test_saved_summary_import_cannot_be_regenerated(tmp_path):
    from tests.test_summary_imports_api import _body as import_body
    from tests.test_summary_imports_api import _client, _import_path

    client, store, topic, outline, section_id, summary, model = _client(tmp_path)
    assert client.post(_import_path(topic), json=import_body(outline, section_id, summary)).status_code == 200
    base = f"/api/topics/{topic}"
    view = _view(client, base)
    imported = view["messages"][-1]
    assert "summary_import" in imported
    assert view["versions"] == []
    session_path = store.topic(topic) / "session.json"
    before = session_path.read_bytes()
    summary_calls = len(model.summary_requests)

    response = client.post(base + "/reprocess", json=_body(view, len(view["messages"]) - 1))

    assert response.status_code == 400
    assert session_path.read_bytes() == before
    assert not list(session_path.parent.glob("session.json.v1*"))
    assert len(model.summary_requests) == summary_calls


def test_session_revision_changes_exactly_when_saved_content_changes(tmp_path):
    client, _app, store, topic, conversation, base, _model, _name = _setup(tmp_path)
    first = _view(client, base)
    assert _view(client, base)["session_revision"] == first["session_revision"]

    assert client.post(base + "/reprocess", json=_body(first)).status_code == 200
    regenerated = _view(client, base)
    assert regenerated["session_revision"] != first["session_revision"]
    assert _view(client, base)["session_revision"] == regenerated["session_revision"]

    same = client.put(
        base + "/path",
        json={"path_id": regenerated["active_path_id"], "session_revision": regenerated["session_revision"]},
    )
    assert same.status_code == 200
    assert same.json()["session_revision"] == regenerated["session_revision"]
    assert _view(client, base)["session_revision"] == regenerated["session_revision"]

    switched = client.put(
        base + "/path", json={"path_id": first["active_path_id"], "session_revision": regenerated["session_revision"]}
    )
    assert switched.status_code == 200
    assert switched.json()["session_revision"] != regenerated["session_revision"]
    assert switched.json() == _view(client, base)


def test_selecting_the_active_path_keeps_context_and_writes_nothing(tmp_path):
    client, _app, store, topic, _conversation, base, _model, _name = _setup(tmp_path)
    assert client.post(base + "/reprocess", json=_body(_view(client, base))).status_code == 200
    view = _view(client, base)
    assert "context" in view
    before = _session_files(store, topic)

    response = client.put(
        base + "/path", json={"path_id": view["active_path_id"], "session_revision": view["session_revision"]}
    )

    assert response.status_code == 200
    assert response.json()["context"] == view["context"]
    assert _session_files(store, topic) == before


def test_selecting_a_legacy_projection_path_does_not_upgrade_storage(tmp_path):
    client, _app, store, topic, _conversation, base, _model, name = _setup(tmp_path)
    view = _view(client, base)
    before = _topic_files(store, topic)

    response = client.put(
        base + "/path", json={"path_id": view["active_path_id"], "session_revision": view["session_revision"]}
    )
    other = client.put(base + "/path", json={"path_id": str(uuid4()), "session_revision": view["session_revision"]})

    assert response.status_code == 200
    assert response.json()["context"] == LEGACY["context"]
    assert other.status_code == 400
    assert _topic_files(store, topic) == before
    assert not list(store.topic(topic).glob(name + ".v1*"))


@pytest.mark.parametrize("named", [False, True])
def test_switching_paths_clears_context_and_stale_or_unknown_selection_changes_nothing(tmp_path, named):
    client, _app, store, topic, conversation, base, model, _name = _setup(tmp_path, named=named)
    original = _view(client, base)
    assert client.post(base + "/reprocess", json=_body(original)).status_code == 200
    current = _view(client, base)
    saved = store.session(topic, conversation)

    stale = client.put(
        base + "/path", json={"path_id": original["active_path_id"], "session_revision": original["session_revision"]}
    )
    unknown = client.put(
        base + "/path", json={"path_id": str(uuid4()), "session_revision": current["session_revision"]}
    )
    assert stale.status_code == 409
    assert unknown.status_code == 400
    assert store.session(topic, conversation) == saved

    switched = client.put(
        base + "/path", json={"path_id": original["active_path_id"], "session_revision": current["session_revision"]}
    )
    assert switched.status_code == 200
    assert "context" not in switched.json()
    assert "context" not in store.session(topic, conversation)
    assert [message["content"] for message in switched.json()["messages"]] == [
        message["content"] for message in LEGACY["messages"]
    ]
    assert len(model.calls) == 1


def test_busy_topic_refuses_selection_and_regeneration_without_changes(tmp_path):
    client, app, store, topic, conversation, base, model, _name = _setup(tmp_path)
    assert client.post(base + "/reprocess", json=_body(_view(client, base))).status_code == 200
    view = _view(client, base)
    original_path = next(path["id"] for path in view["paths"] if path.get("origin") is None)
    saved = store.session(topic, conversation)

    async def exercise():
        lease = await acquire_topic_lock(app.state.deps.locks, topic)
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
                selection = await http.put(
                    base + "/path", json={"path_id": original_path, "session_revision": view["session_revision"]}
                )
                regeneration = await http.post(base + "/reprocess", json=_body(view))
            return selection, regeneration
        finally:
            lease.release()

    selection, regeneration = asyncio.run(exercise())

    assert selection.status_code == 409
    assert regeneration.status_code == 409
    assert store.session(topic, conversation) == saved
    assert len(model.calls) == 1


def test_prompts_for_nested_regenerations_use_only_the_selected_prefix(tmp_path):
    client, _app, _store, _topic, _conversation, base, model, _name = _setup(tmp_path)
    assert (
        client.post(base + "/reprocess", json=_body(_view(client, base), 2, question="SECOND_EDIT")).status_code == 200
    )
    second_prompt = json.dumps(model.calls[-1])
    assert "FIRST_QUESTION" in second_prompt and "FIRST_ANSWER" in second_prompt
    assert "SECOND_QUESTION" not in second_prompt and "SECOND_ANSWER" not in second_prompt
    assert "FIRST_THINKING" in second_prompt

    view = _view(client, base)
    assert client.post(base + "/reprocess", json=_body(view, 2, question="SECOND_AGAIN")).status_code == 200
    again_prompt = json.dumps(model.calls[-1])
    assert "SECOND_EDIT" not in again_prompt and "SECOND_QUESTION" not in again_prompt
    assert "GENERATED_ANSWER" not in again_prompt

    view = _view(client, base)
    assert client.post(base + "/reprocess", json=_body(view, 0, question="FIRST_EDIT")).status_code == 200
    first_prompt = json.dumps(model.calls[-1])
    assert all(
        canary not in first_prompt
        for canary in ("FIRST_QUESTION", "FIRST_ANSWER", "FIRST_THINKING", "SECOND_QUESTION", "SECOND_EDIT")
    )
    final = _view(client, base)
    assert [message["content"] for message in final["messages"]] == ["FIRST_EDIT", "GENERATED_ANSWER"]
    assert len(final["paths"]) == 4
    assert [len(version["alternatives"]) for version in final["versions"]] == [2]
    for version in final["versions"]:
        assert [alternative["selected"] for alternative in version["alternatives"]].count(True) == 1


def test_selecting_an_old_version_does_not_rewind_topic_progress(tmp_path):
    client, _app, _store, topic, _conversation, base, _model, _name = _setup(tmp_path)
    saved_progress = client.put(
        f"/api/topics/{topic}/progress", json={"expected_revision": 0, "progress": "Learned the first idea."}
    )
    assert saved_progress.status_code == 200
    original = _view(client, base)
    assert client.post(base + "/reprocess", json=_body(original)).status_code == 200
    current = _view(client, base)

    switched = client.put(
        base + "/path", json={"path_id": original["active_path_id"], "session_revision": current["session_revision"]}
    )

    assert switched.status_code == 200
    assert client.get(f"/api/topics/{topic}/progress").json() == saved_progress.json()


def test_context_overflow_refuses_regeneration_without_migration(tmp_path):
    client, _app, store, topic, _conversation, base, model, name = _setup(tmp_path)
    view = _view(client, base)
    before = _session_files(store, topic)

    response = client.post(base + "/reprocess", json=_body(view, question="word " * 20000, context_limit=1024))

    assert response.status_code == 422
    assert _session_files(store, topic) == before
    assert not list(store.topic(topic).glob(name + ".v1*"))
    assert model.calls == []


def test_extra_search_regeneration_without_indexed_scope_is_refused_before_saving(tmp_path):
    client, _app, store, topic, _conversation, base, model, _name = _setup(tmp_path)
    view = _view(client, base)
    before = _session_files(store, topic)

    response = client.post(base + "/reprocess", json=_body(view, extra_search=True))

    assert response.status_code == 400
    assert _session_files(store, topic) == before
    assert model.calls == []


def test_versioned_chat_requires_current_path_and_revision(tmp_path):
    client, _app, store, topic, conversation, base, model, _name = _setup(tmp_path)
    original = _view(client, base)
    assert client.post(base + "/reprocess", json=_body(original)).status_code == 200
    current = _view(client, base)
    saved = store.session(topic, conversation)
    message = {"message": "Follow-up", "file_ids": [], "model": "fake"}

    for tokens in (
        {"path_id": current["active_path_id"]},
        {"session_revision": current["session_revision"]},
        {"path_id": original["active_path_id"], "session_revision": current["session_revision"]},
        {"path_id": current["active_path_id"], "session_revision": original["session_revision"]},
    ):
        assert client.post(base + "/chat", json={**message, **tokens}).status_code == 409
    assert store.session(topic, conversation) == saved
    assert len(model.calls) == 1

    accepted = client.post(
        base + "/chat",
        json={**message, "path_id": current["active_path_id"], "session_revision": current["session_revision"]},
    )
    assert _events(accepted)[-1]["type"] == "done"
    after = _view(client, base)
    original_path = next(path for path in after["paths"] if path["id"] == original["active_path_id"])
    assert original_path["message_ids"] == [message["id"] for message in original["messages"]]
    assert [message["content"] for message in after["messages"]][-2:] == ["Follow-up", "GENERATED_ANSWER"]


def test_new_request_id_for_the_same_edit_creates_another_version(tmp_path):
    client, _app, store, topic, conversation, base, model, _name = _setup(tmp_path)
    first = _view(client, base)
    body = _body(first)
    assert client.post(base + "/reprocess", json=body).status_code == 200
    current = _view(client, base)

    stale_new_request = client.post(base + "/reprocess", json={**body, "request_id": str(uuid4())})
    assert stale_new_request.status_code == 409
    fresh = client.post(
        base + "/reprocess",
        json=_body(current, request_id=str(uuid4()), question=body["question"]),
    )

    assert _events(fresh)[-1]["type"] == "done"
    assert len(model.calls) == 2
    final = _view(client, base)
    assert [alternative["status"] for alternative in final["versions"][0]["alternatives"]] == [
        "saved",
        "completed",
        "completed",
    ]
    assert len(store.session(topic, conversation)["messages"]) == 8


def test_replay_with_changed_inputs_conflicts_without_generation(tmp_path):
    client, _app, store, topic, conversation, base, model, _name = _setup(tmp_path)
    body = _body(_view(client, base))
    assert client.post(base + "/reprocess", json=body).status_code == 200
    saved = store.session(topic, conversation)

    for changes in ({"question": "Other"}, {"file_ids": ["other"]}, {"model": "other"}, {"context_limit": 8192}):
        assert client.post(base + "/reprocess", json={**body, **changes}).status_code == 409

    replay = client.post(base + "/reprocess", json=body)
    assert replay.status_code == 200
    assert replay.headers["content-type"].startswith("application/json")
    operation_id = saved["messages"][4]["chat_operation"]["operation_id"]
    assert replay.json() == {"already_accepted": True, "operation_id": operation_id, "status": "completed"}
    assert store.session(topic, conversation) == saved
    assert len(model.calls) == 1


def test_operation_and_path_bookkeeping_never_reaches_model_prompts(tmp_path):
    client, _app, store, topic, conversation, base, model, _name = _setup(tmp_path)
    assert client.post(base + "/reprocess", json=_body(_view(client, base), 2)).status_code == 200
    current = _view(client, base)
    assert (
        client.post(
            base + "/chat",
            json={
                "message": "Follow-up",
                "file_ids": [],
                "model": "fake",
                "path_id": current["active_path_id"],
                "session_revision": current["session_revision"],
            },
        ).status_code
        == 200
    )
    saved = store.session(topic, conversation)
    identities = {message["id"] for message in saved["messages"]} | {path["id"] for path in saved["paths"]}
    identities |= {message["chat_operation"]["turn_id"] for message in saved["messages"] if "chat_operation" in message}

    for call in model.calls:
        prompt = json.dumps(call)
        assert not any(identity in prompt for identity in identities)
        for key in ("chat_operation", "operation_id", "turn_id", "reprocessing", "path_id", "session_revision"):
            assert key not in prompt
