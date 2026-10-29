"""Public regeneration paths preserve history, scope, and explicit inference."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from lab.web.app import create_app
from tests.fakes import FakeModel


def setup(tmp_path, *, named=False, fail=False):
    model = FakeModel(token_text="NEW_ANSWER_CANARY", fail=fail)
    app = create_app(
        tmp_path / "Learning", tmp_path / "settings.json", profile_root=tmp_path / "Profile", model_backend=model
    )
    store = app.state.deps.store
    topic = store.create("Reprocess HTTP")["id"]
    conversation = store.create_conversation(topic, "Named")["id"] if named else "default"
    legacy = {
        "messages": [
            {"role": "user", "content": "Original question", "file_ids": []},
            {"role": "assistant", "content": "OLD_ANSWER_CANARY", "thinking": "OLD_THINKING_CANARY"},
            {"role": "user", "content": "LATER_QUESTION_CANARY", "file_ids": []},
            {"role": "assistant", "content": "LATER_ANSWER_CANARY"},
        ]
    }
    store.save_session(topic, legacy, conversation)
    base = f"/api/topics/{topic}" + (f"/conversations/{conversation}" if named else "")
    return TestClient(app), store, topic, conversation, base, model, legacy


def payload(view, **updates):
    return {
        "request_id": str(uuid4()),
        "target_message_id": view["messages"][0]["id"],
        "path_id": view["active_path_id"],
        "session_revision": view["session_revision"],
        "question": "Edited question",
        "file_ids": [],
        "model": "fake",
        "context_limit": 32768,
        "extra_search": False,
        **updates,
    }


def read(client, base):
    response = client.get(base + "/messages?include_versions=true")
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("named", [False, True])
def test_regeneration_keeps_original_continuation_and_new_followups_use_selected_path(tmp_path, named):
    client, store, topic, conversation, base, model, legacy = setup(tmp_path, named=named)
    original = read(client, base)
    response = client.post(base + "/reprocess", json=payload(original))
    assert response.status_code == 200
    assert json.loads(response.text.splitlines()[-1])["type"] == "done"
    selected = read(client, base)
    assert [m["content"] for m in selected["messages"]] == ["Edited question", "NEW_ANSWER_CANARY"]
    assert len(store.session(topic, conversation)["messages"]) == 6
    assert len(selected["versions"][0]["alternatives"]) == 2
    prompt = json.dumps(model.calls[0])
    assert "Edited question" in prompt
    assert all(
        canary not in prompt
        for canary in ["OLD_ANSWER_CANARY", "OLD_THINKING_CANARY", "LATER_QUESTION_CANARY", "LATER_ANSWER_CANARY"]
    )
    followup = client.post(
        base + "/chat",
        json={
            "message": "Follow new answer",
            "file_ids": [],
            "model": "fake",
            "path_id": selected["active_path_id"],
            "session_revision": selected["session_revision"],
        },
    )
    assert followup.status_code == 200
    assert len(model.calls) == 2
    assert "NEW_ANSWER_CANARY" in json.dumps(model.calls[-1])
    assert "OLD_ANSWER_CANARY" not in json.dumps(model.calls[-1])
    latest = read(client, base)
    switched = client.put(
        base + "/path", json={"path_id": original["active_path_id"], "session_revision": latest["session_revision"]}
    )
    assert switched.status_code == 200
    assert [m["content"] for m in switched.json()["messages"]] == [m["content"] for m in legacy["messages"]]
    assert len(model.calls) == 2
    assert "context" not in switched.json()


def test_duplicate_action_reuses_exact_result_without_generation_or_reselection(tmp_path):
    client, store, topic, conversation, base, model, _ = setup(tmp_path)
    original = read(client, base)
    body = payload(original)
    assert client.post(base + "/reprocess", json=body).status_code == 200
    selected = read(client, base)
    assert (
        client.put(
            base + "/path",
            json={"path_id": original["active_path_id"], "session_revision": selected["session_revision"]},
        ).status_code
        == 200
    )
    repeated = client.post(base + "/reprocess", json=body)
    assert repeated.json()["already_accepted"] is True
    assert repeated.json()["status"] == "completed"
    assert len(model.calls) == 1
    assert read(client, base)["active_path_id"] == original["active_path_id"]
    assert client.post(base + "/reprocess", json={**body, "question": "Different payload"}).status_code == 409
    assert len(store.session(topic, conversation)["messages"]) == 6


def test_stale_target_or_missing_documents_do_not_accept_or_upgrade(tmp_path):
    client, store, topic, conversation, base, model, _ = setup(tmp_path)
    view = read(client, base)
    path = store.topic(topic) / "session.json"
    original = path.read_bytes()
    assert client.post(base + "/reprocess", json=payload(view, session_revision="0" * 64)).status_code == 409
    assert client.post(base + "/reprocess", json=payload(view, file_ids=["missing-document"])).status_code == 404
    assert path.read_bytes() == original
    assert not path.with_name(path.name + ".v1.bak").exists()
    assert model.calls == []


def test_failed_candidate_preserves_old_selected_answer_and_can_be_inspected(tmp_path):
    client, store, topic, conversation, base, model, legacy = setup(tmp_path, fail=True)
    original = read(client, base)
    response = client.post(base + "/reprocess", json=payload(original))
    assert response.status_code == 200
    assert json.loads(response.text.splitlines()[-1])["type"] == "error"
    selected = read(client, base)
    assert selected["active_path_id"] == original["active_path_id"]
    assert [m["content"] for m in selected["messages"]] == [m["content"] for m in legacy["messages"]]
    alternatives = selected["versions"][0]["alternatives"]
    assert alternatives[-1]["status"] == "incomplete"
    assert store.session(topic, conversation)["messages"][-1]["incomplete"] is True
    assert len(model.calls) == 1


def test_legacy_writer_is_refused_after_upgrade_without_path_tokens(tmp_path):
    client, store, topic, conversation, base, model, _ = setup(tmp_path)
    original = read(client, base)
    assert client.post(base + "/reprocess", json=payload(original)).status_code == 200
    saved = store.session(topic, conversation)
    response = client.post(base + "/chat", json={"message": "Unsafe old client", "model": "fake"})
    assert response.status_code == 409
    assert store.session(topic, conversation) == saved
    assert len(model.calls) == 1
