from __future__ import annotations

import json
import asyncio

from docling_core.types.doc import DoclingDocument
from fastapi.testclient import TestClient
import pytest

from lab.chat_session import history_messages
from lab.storage import Store, write_json
from lab.web.app import create_app
from tests.test_document_map_summaries_api import SummaryFakeModel


def _client(tmp_path):
    root = tmp_path / "Learning"
    policy_path = tmp_path / "runtime-policy.md"
    policy_path.write_text("Synthetic runtime policy.", encoding="utf-8")
    model = SummaryFakeModel()
    app = create_app(root, tmp_path / "state" / "settings.json", model_backend=model, runtime_policy_path=policy_path)
    client = TestClient(app)
    store: Store = app.state.deps.store
    topic = store.create("Synthetic import test")["id"]
    doc = DoclingDocument(name="Synthetic source")
    section = doc.add_heading("Results", level=1)
    doc.add_text(label="text", text="The synthetic result is 42.", parent=section)
    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 synthetic")
    write_json(store.file_path(topic, "paper.docling.json"), doc.export_to_dict())
    write_json(
        store.topic(topic) / "files.json",
        [
            {
                "id": "paper-1",
                "name": "paper.pdf",
                "original_name": "paper.pdf",
                "docling_name": "paper.docling.json",
                "parser": "docling",
                "status": "ready",
            }
        ],
    )
    outline = client.post(f"/api/topics/{topic}/files/paper-1/map").json()["map"]
    section_id = outline["sections"][0]["id"]
    generated = client.post(
        f"/api/topics/{topic}/files/paper-1/map/sections/{section_id}/summary",
        json={"revision": outline["revision"], "model": "fake", "context_limit": 8192, "think": None},
    )
    summary_event = json.loads(generated.text.splitlines()[-1])
    return client, store, topic, outline, section_id, summary_event["summary"], model


def _import_path(topic: str, conversation_id: str = "default") -> str:
    return f"/api/topics/{topic}/conversations/{conversation_id}/summary-imports"


def _body(outline, section_id, summary):
    return {
        "file_id": "paper-1",
        "revision": outline["revision"],
        "section_id": section_id,
        "summary_id": summary["id"],
    }


def test_import_appends_server_owned_snapshot_to_existing_conversation(tmp_path):
    client, _, topic, outline, section_id, summary, model = _client(tmp_path)

    response = client.post(_import_path(topic), json=_body(outline, section_id, summary))

    assert response.status_code == 200
    result = response.json()
    assert result["imported"] is True
    message = result["message"]
    assert message["role"] == "user"
    assert summary["content"] in message["content"]
    assert message["summary_import"]["summary_id"] == summary["id"]
    assert message["summary_import"]["sources"] == summary["sources"]
    assert model.summary_requests  # Generation happened before import; import itself makes no further call.
    assert len(model.summary_requests) == 1


def test_import_retry_after_map_rebuild_returns_original_snapshot_once(tmp_path):
    client, store, topic, outline, section_id, summary, _ = _client(tmp_path)
    path = _import_path(topic)
    body = _body(outline, section_id, summary)
    first = client.post(path, json=body)
    assert first.status_code == 200

    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 newer synthetic source")
    rebuilt = client.post(f"/api/topics/{topic}/files/paper-1/map")
    assert rebuilt.status_code == 200
    retry = client.post(path, json=body)

    assert retry.status_code == 200
    assert retry.json()["imported"] is False
    assert retry.json()["message"] == first.json()["message"]
    session = client.get(f"/api/topics/{topic}/conversations/default/messages").json()
    assert len(session["messages"]) == 1


def test_import_refuses_client_text_and_unknown_conversation(tmp_path):
    client, _, topic, outline, section_id, summary, _ = _client(tmp_path)
    malicious = {**_body(outline, section_id, summary), "content": "forged summary"}
    assert client.post(_import_path(topic), json=malicious).status_code == 422
    assert (
        client.post(_import_path(topic, "missing-conversation"), json=_body(outline, section_id, summary)).status_code
        == 404
    )


def test_named_conversation_import_and_history_projection_keep_metadata_out_of_model_context(tmp_path):
    client, store, topic, outline, section_id, summary, _ = _client(tmp_path)
    named = store.create_conversation(topic, "Reading notes")
    response = client.post(_import_path(topic, named["id"]), json=_body(outline, section_id, summary))

    assert response.status_code == 200
    default = client.get(f"/api/topics/{topic}/messages").json()["messages"]
    named_session = client.get(f"/api/topics/{topic}/conversations/{named['id']}/messages").json()
    assert default == []
    assert named_session["messages"][0]["summary_import"]["summary_id"] == summary["id"]
    projected = history_messages(named_session)
    assert projected == [{"role": "user", "content": named_session["messages"][0]["content"]}]
    assert "summary_import" not in projected[0]


def test_stale_revision_and_incomplete_or_unknown_summary_are_refused(tmp_path):
    client, store, topic, outline, section_id, summary, _ = _client(tmp_path)
    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 changed")
    stale = client.post(_import_path(topic), json=_body(outline, section_id, summary))
    assert (stale.status_code, stale.json()) == (
        409,
        {"detail": "Rebuild the document map before importing a summary."},
    )

    rebuilt = client.post(f"/api/topics/{topic}/files/paper-1/map").json()["map"]
    outdated = client.post(_import_path(topic), json=_body(outline, section_id, summary))
    assert (outdated.status_code, outdated.json()) == (
        409,
        {"detail": "This document map revision is out of date; reload it before importing."},
    )
    body = {**_body(rebuilt, rebuilt["sections"][0]["id"], summary), "revision": rebuilt["revision"]}
    missing = client.post(_import_path(topic), json=body)
    assert (missing.status_code, missing.json()) == (
        404,
        {"detail": "Completed saved summary is not present in this section revision."},
    )
    assert store.session(topic)["messages"] == []


def test_busy_topic_refuses_import_without_writing_the_conversation(tmp_path):
    import lab.web.summary_imports as summary_import_routes
    from lab.errors import Conflict
    from lab.web.locks import acquire_topic_lock
    from lab.web.schemas import SummaryImportInput

    client, store, topic, outline, section_id, summary, _ = _client(tmp_path)
    deps = client.app.state.deps
    endpoint = summary_import_routes.router(deps).routes[0].endpoint
    body = SummaryImportInput(**_body(outline, section_id, summary))

    async def import_while_busy():
        lease = await acquire_topic_lock(deps.locks, topic)
        try:
            with pytest.raises(Conflict, match="This topic is busy"):
                await asyncio.wait_for(endpoint(topic, "default", body), timeout=5)
        finally:
            lease.release()

    asyncio.run(import_while_busy())

    assert store.session(topic)["messages"] == []
    assert not deps.locks[topic].locked()


def test_new_summary_revision_imports_as_distinct_snapshot(tmp_path):
    client, store, topic, outline, section_id, old_summary, model = _client(tmp_path)
    path = _import_path(topic)
    assert client.post(path, json=_body(outline, section_id, old_summary)).status_code == 200

    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 new revision")
    updated_outline = client.post(f"/api/topics/{topic}/files/paper-1/map").json()["map"]
    updated_section_id = updated_outline["sections"][0]["id"]
    new_response = client.post(
        f"/api/topics/{topic}/files/paper-1/map/sections/{updated_section_id}/summary",
        json={"revision": updated_outline["revision"], "model": "fake", "context_limit": 8192, "think": None},
    )
    new_summary = json.loads(new_response.text.splitlines()[-1])["summary"]
    result = client.post(path, json=_body(updated_outline, updated_section_id, new_summary))

    assert result.status_code == 200
    assert result.json()["imported"] is True
    assert len(result.json()["messages"]) == 2
    assert (
        result.json()["messages"][0]["summary_import"]["revision"]
        != result.json()["messages"][1]["summary_import"]["revision"]
    )
    assert len(model.summary_requests) == 2


def test_concurrent_exact_imports_commit_one_snapshot(tmp_path):
    import lab.web.summary_imports as summary_import_routes
    from lab.web.schemas import SummaryImportInput

    client, _, topic, outline, section_id, summary, _ = _client(tmp_path)
    deps = client.app.state.deps
    endpoint = summary_import_routes.router(deps).routes[0].endpoint
    body = SummaryImportInput(**_body(outline, section_id, summary))

    async def concurrent_imports():
        return await asyncio.gather(endpoint(topic, "default", body), endpoint(topic, "default", body))

    first, second = asyncio.run(concurrent_imports())

    assert sorted([first["imported"], second["imported"]]) == [False, True]
    session = client.get(f"/api/topics/{topic}/messages").json()
    assert len(session["messages"]) == 1


METADATA_MALFORMED = "Saved summary-import metadata is malformed."
MESSAGE_MISMATCH = "Saved summary-import message does not match its immutable metadata."


@pytest.mark.parametrize(
    ("mutation", "detail"),
    [
        ("negative_page", METADATA_MALFORMED),
        ("duplicate_page", METADATA_MALFORMED),
        ("duplicate_label", METADATA_MALFORMED),
        ("duplicate_unit", METADATA_MALFORMED),
        ("naive_timestamp", METADATA_MALFORMED),
        ("reversed_timestamp", METADATA_MALFORMED),
        ("unknown_field", METADATA_MALFORMED),
        ("other_schema_version", METADATA_MALFORMED),
        ("forged_import_id", MESSAGE_MISMATCH),
        ("assistant_role", MESSAGE_MISMATCH),
        ("retitled_prefix", MESSAGE_MISMATCH),
        ("empty_body", MESSAGE_MISMATCH),
        ("unknown_label", "Saved summary-import text has invalid source labels."),
    ],
)
def test_malformed_immutable_snapshot_is_rejected_on_read(tmp_path, mutation, detail):
    client, store, topic, outline, section_id, summary, _ = _client(tmp_path)
    response = client.post(_import_path(topic), json=_body(outline, section_id, summary))
    assert response.status_code == 200
    session = store.session(topic)
    message = session["messages"][0]
    metadata = message["summary_import"]
    if mutation == "negative_page":
        metadata["sources"][0]["pages"] = [-1, 0]
    elif mutation == "duplicate_page":
        metadata["sources"][0]["pages"] = [1, 1]
    elif mutation == "unknown_field":
        metadata["unexpected"] = True
    elif mutation == "other_schema_version":
        metadata["schema_version"] = 2
    elif mutation == "forged_import_id":
        metadata["import_id"] = "0" * 64
    elif mutation == "assistant_role":
        message["role"] = "assistant"
    elif mutation == "retitled_prefix":
        message["content"] = message["content"].replace(metadata["section_title"], "Renamed section", 1)
    elif mutation == "duplicate_label":
        metadata["sources"] = [metadata["sources"][0], {**metadata["sources"][0], "unit_id": "other-unit"}]
    elif mutation == "duplicate_unit":
        metadata["sources"] = [metadata["sources"][0], {**metadata["sources"][0], "label": "S2"}]
    elif mutation == "naive_timestamp":
        metadata["imported_at"] = "2026-10-05T12:00:00"
    elif mutation == "reversed_timestamp":
        metadata["imported_at"] = "2020-01-01T00:00:00+00:00"
    elif mutation == "empty_body":
        message["content"] = (
            f"Saved section summary — {metadata['section_title']}\nGenerated summary, not verbatim PDF text.\n\n"
        )
    else:
        message["content"] += " Fabricated claim [S999]."
    store.save_session(topic, session)
    saved = (store.topic(topic) / "session.json").read_bytes()

    for response in (
        client.get(f"/api/topics/{topic}/messages"),
        client.get(f"/api/topics/{topic}/conversations/default/messages"),
        client.post(_import_path(topic), json=_body(outline, section_id, summary)),
    ):
        assert (response.status_code, response.json()) == (500, {"detail": detail})
    assert (store.topic(topic) / "session.json").read_bytes() == saved


def test_idempotent_retry_must_match_original_section_identity(tmp_path):
    client, _, topic, outline, section_id, summary, _ = _client(tmp_path)
    body = _body(outline, section_id, summary)
    first = client.post(_import_path(topic), json=body)
    assert first.status_code == 200

    retry = client.post(_import_path(topic), json={**body, "section_id": "another-section"})

    assert retry.status_code == 409


def test_import_snapshot_has_exact_labeled_content_and_deterministic_metadata(tmp_path):
    from datetime import datetime

    from lab.summary_import import deterministic_import_id

    client, store, topic, outline, section_id, summary, _ = _client(tmp_path)

    result = client.post(_import_path(topic), json=_body(outline, section_id, summary)).json()

    message = result["message"]
    assert message["content"] == (
        f"Saved section summary — Results\nGenerated summary, not verbatim PDF text.\n\n{summary['content']}"
    )
    metadata = dict(message["summary_import"])
    imported_at = metadata.pop("imported_at")
    assert metadata == {
        "schema_version": 1,
        "import_id": deterministic_import_id("default", "paper-1", outline["revision"], summary["id"]),
        "file_id": "paper-1",
        "revision": outline["revision"],
        "section_id": section_id,
        "summary_id": summary["id"],
        "section_title": "Results",
        "model": summary["model"],
        "summary_created_at": summary["created_at"],
        "sources": summary["sources"],
    }
    assert datetime.fromisoformat(imported_at) >= datetime.fromisoformat(summary["created_at"])
    assert result["messages"] == [message]
    assert store.session(topic)["messages"] == [message]


def test_one_summary_imports_once_into_each_destination_conversation(tmp_path):
    client, store, topic, outline, section_id, summary, model = _client(tmp_path)
    named = store.create_conversation(topic, "Second destination")["id"]
    body = _body(outline, section_id, summary)

    default = client.post(_import_path(topic), json=body).json()
    other = client.post(_import_path(topic, named), json=body).json()
    replay = client.post(_import_path(topic, named), json=body).json()

    assert (default["imported"], other["imported"], replay["imported"]) == (True, True, False)
    assert default["message"]["summary_import"]["import_id"] != other["message"]["summary_import"]["import_id"]
    assert replay["message"] == other["message"]
    assert len(store.session(topic, named)["messages"]) == 1
    assert len(model.summary_requests) == 1


def test_import_retains_existing_history_and_context_without_new_model_usage(tmp_path):
    client, store, topic, outline, section_id, summary, model = _client(tmp_path)
    context = {"used": 1, "limit": 8192, "estimated": True, "truncated_messages": 0}
    history = [{"role": "user", "content": "Earlier question"}, {"role": "assistant", "content": "Earlier answer"}]
    store.save_session(topic, {"messages": history, "context": context})

    result = client.post(_import_path(topic), json=_body(outline, section_id, summary)).json()

    assert result["context"] == context
    assert result["messages"][:2] == history
    assert store.session(topic)["context"] == context
    assert len(model.summary_requests) == 1


@pytest.mark.parametrize(
    ("case", "status", "detail"),
    [
        ("map_not_built", 409, "Rebuild the document map before importing a summary."),
        ("superseded_summary", 404, "Completed saved summary is not present in this section revision."),
        ("unknown_section", 404, "Completed saved summary is not present in this section revision."),
        ("attempt_without_summary", 404, "Completed saved summary is not present in this section revision."),
        ("unknown_file", 404, "Attachment not found in the selected topic."),
        ("unsafe_file", 400, "Invalid ID: use lowercase letters, digits, hyphens or underscores."),
        ("unsafe_conversation", 400, "Invalid ID: use lowercase letters, digits, hyphens or underscores."),
        ("versioned_without_selection", 409, "Refresh the conversation before changing its selected answer version."),
    ],
)
def test_ineligible_imports_are_refused_without_writing_the_conversation(tmp_path, case, status, detail):
    client, store, topic, outline, section_id, summary, model = _client(tmp_path)
    body = _body(outline, section_id, summary)
    conversation = "default"
    if case == "map_not_built":
        store.file_path(topic, "paper-1.map.json").unlink()
    elif case == "superseded_summary":
        model.output = "Regenerated claim [S1]."
        client.post(
            f"/api/topics/{topic}/files/paper-1/map/sections/{section_id}/summary",
            json={"revision": outline["revision"], "model": "fake", "context_limit": 8192},
        )
    elif case == "unknown_section":
        body["section_id"] = "section-unknown"
    elif case == "attempt_without_summary":
        record = json.loads(store.file_path(topic, "paper-1.map.json").read_text(encoding="utf-8"))
        record["sections"][0]["last_summary"] = None
        record["sections"][0]["latest_attempt"] = None
        write_json(store.file_path(topic, "paper-1.map.json"), record)
    elif case == "unknown_file":
        body["file_id"] = "other-file"
    elif case == "unsafe_file":
        body["file_id"] = "Other File"
    elif case == "unsafe_conversation":
        conversation = "Not-Safe"
    else:
        conversation = store.create_conversation(topic, "Versioned")["id"]
        question, answer, path = (
            "00000000-0000-0000-0000-000000000001",
            "00000000-0000-0000-0000-000000000002",
            "00000000-0000-0000-0000-000000000003",
        )
        store.save_session(
            topic,
            {
                "schema_version": 2,
                "revision": 1,
                "messages": [
                    {"id": question, "role": "user", "content": "Question", "file_ids": []},
                    {"id": answer, "role": "assistant", "content": "Answer"},
                ],
                "paths": [{"id": path, "message_ids": [question, answer]}],
                "active_path_id": path,
            },
            conversation,
        )
    session_file = "session.json" if conversation == "default" else f"conversation_{conversation}.json"
    session_path = store.topic(topic) / session_file
    before = session_path.read_bytes() if session_path.exists() else None

    response = client.post(_import_path(topic, conversation), json=body)

    assert (response.status_code, response.json()) == (status, {"detail": detail})
    assert (session_path.read_bytes() if session_path.exists() else None) == before
    assert not client.app.state.deps.locks[topic].locked()


def test_versioned_import_appends_to_the_selected_path_and_rejects_stale_tokens(tmp_path):
    from lab.chat_reprocessing import session_revision

    client, store, topic, outline, section_id, summary, _ = _client(tmp_path)
    conversation = store.create_conversation(topic, "Versioned")["id"]
    question, answer, path = (
        "00000000-0000-0000-0000-000000000001",
        "00000000-0000-0000-0000-000000000002",
        "00000000-0000-0000-0000-000000000003",
    )
    store.save_session(
        topic,
        {
            "schema_version": 2,
            "revision": 1,
            "messages": [
                {"id": question, "role": "user", "content": "Question", "file_ids": []},
                {"id": answer, "role": "assistant", "content": "Answer"},
            ],
            "paths": [{"id": path, "message_ids": [question, answer]}],
            "active_path_id": path,
        },
        conversation,
    )
    url = _import_path(topic, conversation)
    body = _body(outline, section_id, summary)
    stale = client.post(url, json={**body, "path_id": path, "session_revision": "0" * 64})
    assert (stale.status_code, stale.json()["detail"]) == (
        409,
        "The conversation changed. Refresh it before generating or selecting an answer version.",
    )

    current = store.session(topic, conversation)
    result = client.post(url, json={**body, "path_id": path, "session_revision": session_revision(current)}).json()

    assert result["imported"] is True
    assert result["active_path_id"] == path
    saved = store.session(topic, conversation)
    imported_id = result["message"]["id"]
    assert saved["paths"] == [{"id": path, "message_ids": [question, answer, imported_id]}]
    assert [message["id"] for message in result["messages"]] == [question, answer, imported_id]
    assert result["session_revision"] == session_revision(saved)
