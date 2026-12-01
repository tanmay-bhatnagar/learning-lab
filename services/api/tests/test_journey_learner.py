"""End-to-end learner journeys through the real ASGI app with synthetic parsers and a scripted model gateway."""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from lab.workspace_owner import WorkspaceOwner
from tests.journeys import (
    CONTEXT_LIMIT,
    MODEL,
    ScriptedGateway,
    build_app,
    build_map,
    chat_body,
    create_topic,
    generation_body,
    learner_views,
    new_request_id,
    ok,
    prompt_text,
    running,
    saved_json_files,
    select_cv,
    selection,
    stream,
    summarize,
    synthetic_pdf,
    upload_cv,
    upload_pdf,
    versions,
    workspace,
)

POLICY = "Synthetic journey runtime policy: cite sources."
GOAL = "Understand instrument calibration."


@dataclass(frozen=True)
class Journey:
    topic: str
    file_id: str
    revision: str
    section_id: str
    named: str
    summary_id: str
    assessment_id: str


def _event_types(events: list[dict]) -> list[str]:
    return [event["type"] for event in events]


def _chat(client, topic: str, conversation: str, body: dict) -> list[dict]:
    status, events = stream(client, f"/api/topics/{topic}/conversations/{conversation}/chat", body)
    assert status == 200, events
    assert events[-1]["type"] == "done", events
    return events


def run_learner_journey(client, gateway: ScriptedGateway) -> Journey:
    """Drive every learner feature in order, asserting each documented cross-feature handoff."""
    topic = create_topic(client, "Calibration study")
    assert ok(client.put(f"/api/topics/{topic}/learning-goal", json={"learning_goal": GOAL})) == {"learning_goal": GOAL}

    pdf = synthetic_pdf()
    record = upload_pdf(client, topic, pdf)
    file_id = record["id"]
    assert record["status"] == "ready" and record["index_status"] == "ready" and record["index_mode"] == "hybrid"
    assert record["page_count"] == 2
    assert client.get(f"/api/topics/{topic}/files/{file_id}/original").content == pdf
    assert (
        "calibration constant is exactly 42"
        in ok(client.get(f"/api/topics/{topic}/files/{file_id}/markdown"))["markdown"]
    )
    assert len(ok(client.get(f"/api/topics/{topic}/files/{file_id}/chunks"))["chunks"]) == 3
    trace = ok(client.post(f"/api/topics/{topic}/retrieval/trace", json={"query": "calibration constant"}))
    assert trace["mode"] == "hybrid" and trace["hits"][0]["file_id"] == file_id

    assert ok(client.get(f"/api/topics/{topic}/files/{file_id}/map")) == {"status": "not_built", "map": None}
    assert gateway.requests == []
    outline = build_map(client, topic, file_id)
    assert [section["title"] for section in outline["sections"]] == ["Methods", "Results"]
    section_id = outline["sections"][0]["id"]
    section = ok(client.get(f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}"))
    assert section["section"]["last_summary"] is None and section["section"]["latest_attempt"] is None

    events = summarize(client, topic, file_id, outline, section_id)
    assert _event_types(events) == ["started", "thinking", "token", "token", "done"]
    attempt_id = events[0]["attempt_id"]
    assert all(event["attempt_id"] == attempt_id for event in events)
    summary = events[-1]["summary"]
    summary_request = gateway.requests[-1]
    assert summary_request.kind == "summary" and POLICY in prompt_text(summary_request)
    assert GOAL not in prompt_text(summary_request), "summaries exclude the learning goal"
    saved_section = ok(client.get(f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}"))["section"]
    assert saved_section["last_summary"] == summary
    assert saved_section["latest_attempt"]["status"] == "completed"

    import_body = {
        "file_id": file_id,
        "revision": outline["revision"],
        "section_id": section_id,
        "summary_id": summary["id"],
    }
    imported = ok(client.post(f"/api/topics/{topic}/conversations/default/summary-imports", json=import_body))
    assert imported["imported"] is True and summary["content"] in imported["message"]["content"]
    replay = ok(client.post(f"/api/topics/{topic}/conversations/default/summary-imports", json=import_body))
    assert replay["imported"] is False and len(replay["messages"]) == len(imported["messages"]) == 1
    calls_before_import_chat = len(gateway.requests)

    named = ok(client.post(f"/api/topics/{topic}/conversations", json={"title": "Deep dive"}))["id"]
    ordinary = _chat(client, topic, named, chat_body("What is the calibration constant?", file_ids=[file_id]))
    assert _event_types(ordinary) == ["thinking", "token", "token", "done"]
    request = gateway.requests[-1]
    assert len(gateway.requests) == calls_before_import_chat + 1
    assert request.messages[0]["role"] == "system" and POLICY in request.messages[0]["content"]
    assert GOAL in prompt_text(request) and "calibration constant is exactly 42" in prompt_text(request)
    assert summary["content"] not in prompt_text(request), "the summary was imported into Default only"
    citations = ordinary[-1]["retrieval"]["citations"]
    assert citations and {citation["file_id"] for citation in citations} == {file_id}
    saved = ok(client.get(f"/api/topics/{topic}/conversations/{named}/messages"))["messages"]
    assert [message["role"] for message in saved] == ["user", "assistant"]
    assert saved[1]["retrieval"] == ordinary[-1]["retrieval"]
    assert saved[1]["content"] == "".join(e["text"] for e in ordinary if e["type"] == "token")

    searched = _chat(
        client, topic, "default", chat_body("Where is calibration described?", file_ids=[file_id], extra_search=True)
    )
    stages = [event["stage"] for event in searched if event["type"] == "evidence_status"]
    assert stages == ["deciding", "searching", "answering"]
    assert gateway.kinds()[-2:] == ["decision", "chat"]
    assert summary["content"] in prompt_text(gateway.requests[-1]), "imported summaries become chat history"
    evidence = searched[-1]["retrieval"]["evidence_search"]
    assert evidence["outcome"] == "searched" and evidence["generation_count"] == 2 and evidence["lookup_count"] == 1
    assert all(citation.get("source_label", "").startswith("E") for citation in searched[-1]["retrieval"]["citations"])

    view = versions(client, topic, named)
    question = view["messages"][0]
    first_answer = view["messages"][1]["content"]
    regenerate = {
        "request_id": new_request_id(),
        "target_message_id": question["id"],
        **selection(view),
        "question": "What exactly is the calibration constant?",
        "file_ids": [file_id],
        "model": MODEL,
        "context_limit": CONTEXT_LIMIT,
        "extra_search": False,
    }
    status, regenerated = stream(client, f"/api/topics/{topic}/conversations/{named}/reprocess", regenerate)
    assert status == 200 and regenerated[-1]["type"] == "done"
    assert "What is the calibration constant?" not in prompt_text(gateway.requests[-1])
    replayed = ok(client.post(f"/api/topics/{topic}/conversations/{named}/reprocess", json=regenerate))
    assert replayed["already_accepted"] is True and replayed["status"] == "completed"
    changed = {**regenerate, "question": "A different question"}
    assert client.post(f"/api/topics/{topic}/conversations/{named}/reprocess", json=changed).status_code == 409
    after = versions(client, topic, named)
    alternatives = after["versions"][0]["alternatives"]
    assert [item["selected"] for item in alternatives] == [False, True]
    assert [message["content"] for message in after["messages"]][0] == regenerate["question"]
    old_path = next(item["path_id"] for item in alternatives if not item["selected"])
    stale = client.put(
        f"/api/topics/{topic}/conversations/{named}/path",
        json={"path_id": old_path, "session_revision": view["session_revision"]},
    )
    assert stale.status_code == 409
    restored = ok(
        client.put(
            f"/api/topics/{topic}/conversations/{named}/path",
            json={"path_id": old_path, "session_revision": after["session_revision"]},
        )
    )
    assert restored["active_path_id"] == old_path and restored["messages"][1]["content"] == first_answer
    reselected = versions(client, topic, named)
    ok(
        client.put(
            f"/api/topics/{topic}/conversations/{named}/path",
            json={"path_id": after["active_path_id"], "session_revision": reselected["session_revision"]},
        )
    )

    cv = upload_cv(client)
    select_cv(client, cv["id"])
    status, prerequisite_events = stream(
        client,
        f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}/prerequisites",
        generation_body(outline["revision"], goal=GOAL),
    )
    assert status == 200 and prerequisite_events[-1]["type"] == "done", prerequisite_events
    assessment = prerequisite_events[-1]["assessment"]
    prerequisite_prompt = prompt_text(gateway.requests[-1])
    assert "built calibration rigs" in prerequisite_prompt and GOAL in prerequisite_prompt
    assert summary["content"] not in prerequisite_prompt, "prerequisites exclude generated summaries"
    current = ok(client.get(f"/api/topics/{topic}/files/{file_id}/prerequisites?section_id={section_id}"))
    assert current["current_assessment"]["assessment_id"] == assessment["assessment_id"]
    proficiency = ok(client.get("/api/profile/proficiency"))
    pending = [entry for entry in proficiency["entries"] if entry["assessment_id"] == assessment["assessment_id"]]
    assert [(entry["concept"], entry["comfort"]) for entry in pending] == [("Measurement calibration", None)]
    ok(
        client.put(
            "/api/profile/proficiency",
            json={
                "expected_revision": proficiency["revision"],
                "updates": [{"id": pending[0]["id"], "comfort": "refresher"}],
            },
        )
    )
    preferences = ok(client.get(f"/api/topics/{topic}/conversations/{named}/learner-context"))
    view = versions(client, topic, named)
    prerequisite_import = ok(
        client.post(
            f"/api/topics/{topic}/conversations/{named}/prerequisite-imports",
            json={
                "file_id": file_id,
                "assessment_id": assessment["assessment_id"],
                "revision": outline["revision"],
                "section_id": section_id,
                "expected_revision": preferences["revision"],
                **selection(view),
            },
        )
    )
    assert prerequisite_import["imported"] is True
    assert prerequisite_import["learner_context"]["active_assessment"]["assessment_id"] == assessment["assessment_id"]
    preferences = prerequisite_import["learner_context"]
    ok(
        client.patch(
            f"/api/topics/{topic}/conversations/{named}/learner-context",
            json={"expected_revision": preferences["revision"], "include_cv": True},
        )
    )

    view = versions(client, topic, named)
    ids = [message["id"] for message in view["messages"]]
    draft = ok(
        client.post(
            f"/api/topics/{topic}/progress/draft",
            json={
                "conversation_id": named,
                "expected_revision": 0,
                "start_index": 0,
                "end_index": len(ids),
                "model": MODEL,
                "context_limit": CONTEXT_LIMIT,
                "think": None,
                **selection(view),
                "message_ids": ids,
            },
        )
    )
    assert ok(client.get(f"/api/topics/{topic}/progress"))["revision"] == 0, "drafts are never saved implicitly"
    saved_progress = ok(
        client.put(f"/api/topics/{topic}/progress", json={"expected_revision": 0, "progress": draft["progress"]})
    )
    assert saved_progress["revision"] == 1

    view = versions(client, topic, named)
    _chat(client, topic, named, chat_body("Quiz me on calibration.", file_ids=[file_id], **selection(view)))
    final_prompt = prompt_text(gateway.requests[-1])
    assert "Measurement calibration" in final_prompt and "refresher" in final_prompt
    assert "built calibration rigs" in final_prompt, "include_cv attaches the selected CV text"
    assert json.dumps({"progress": draft["progress"]}, ensure_ascii=False, separators=(",", ":")) in final_prompt

    traces = ok(client.get(f"/api/topics/{topic}/query-traces"))["traces"]
    operations = {
        message["chat_operation"]["operation_id"]
        for conversation in ("default", named)
        for message in ok(
            client.get(f"/api/topics/{topic}/conversations/{conversation}/messages?include_versions=true")
        )["messages"]
        if "chat_operation" in message
    }
    assert operations <= {trace["id"] for trace in traces if trace["status"] == "completed"}
    assert all(trace["topic_id"] == topic for trace in traces)
    return Journey(topic, file_id, outline["revision"], section_id, named, summary["id"], assessment["assessment_id"])


def test_full_learner_journey_reloads_identically_after_restart(tmp_path):
    ws = workspace(tmp_path, POLICY)
    with running(ws, ScriptedGateway()) as client:
        journey = run_learner_journey(client, client.app.state.deps.model_backend)
        before = learner_views(client, journey.topic)
        saved_before = saved_json_files(ws)

    restarted_gateway = ScriptedGateway()
    with running(ws, restarted_gateway) as client:
        after = learner_views(client, journey.topic)
        assert saved_json_files(ws) == saved_before, "read-only views must not rewrite saved records after restart"
        assert after == before
        assert all(status == 200 for status, _ in after.values()), {
            url: body for url, (status, body) in after.items() if status != 200
        }
        assert restarted_gateway.requests == [], "restart and reads never invoke the model"

        view = versions(client, journey.topic, journey.named)
        _chat(client, journey.topic, journey.named, chat_body("One more question.", **selection(view)))
        messages = ok(client.get(f"/api/topics/{journey.topic}/conversations/{journey.named}/messages"))["messages"]
        assert messages[-1]["content"] == "Chat answer 1 about calibration."
        assert (
            messages[:-2]
            == before[f"/api/topics/{journey.topic}/conversations/{journey.named}/messages"][1]["messages"]
        )


def test_second_backend_cannot_own_a_live_workspace_and_ownership_returns_after_shutdown(tmp_path):
    ws = workspace(tmp_path)
    with running(ws) as client:
        create_topic(client)
        with pytest.raises(Exception, match="(?i)already|owned|running|lock"):
            with running(ws):
                pass
    owner = WorkspaceOwner.acquire(ws.learning)
    owner.release()
    assert (ws.learning / ".learning-lab-workspace.lock").exists(), "the lock file is never unlinked"
    with running(ws) as client:
        assert len(ok(client.get("/api/topics"))["topics"]) == 1


def test_reupload_creates_an_independent_file_and_keeps_existing_derived_views(tmp_path):
    ws = workspace(tmp_path, POLICY)
    gateway = ScriptedGateway()
    with running(ws, gateway) as client:
        journey = run_learner_journey(client, gateway)
        topic = journey.topic
        old_map = ok(client.get(f"/api/topics/{topic}/files/{journey.file_id}/map"))
        old_prerequisites = ok(client.get(f"/api/topics/{topic}/files/{journey.file_id}/prerequisites"))

        again = upload_pdf(client, topic, synthetic_pdf())
        assert again["id"] != journey.file_id and again["original_name"] != journey.file_id
        assert ok(client.get(f"/api/topics/{topic}/files/{again['id']}/map")) == {"status": "not_built", "map": None}
        assert ok(client.get(f"/api/topics/{topic}/files/{journey.file_id}/map")) == old_map
        assert ok(client.get(f"/api/topics/{topic}/files/{journey.file_id}/prerequisites")) == old_prerequisites
        assert [record["id"] for record in ok(client.get(f"/api/topics/{topic}/files"))["files"]] == [
            journey.file_id,
            again["id"],
        ]

        trace = ok(
            client.post(
                f"/api/topics/{topic}/retrieval/trace", json={"query": "calibration", "file_ids": [again["id"]]}
            )
        )
        assert trace["hits"] and {hit["file_id"] for hit in trace["hits"]} == {again["id"]}
        both = ok(client.post(f"/api/topics/{topic}/retrieval/trace", json={"query": "calibration", "top_k": 20}))
        assert {hit["file_id"] for hit in both["hits"]} == {journey.file_id, again["id"]}

        new_map = build_map(client, topic, again["id"])
        assert new_map["revision"] != journey.revision
        replay = client.post(
            f"/api/topics/{topic}/conversations/default/summary-imports",
            json={
                "file_id": journey.file_id,
                "revision": journey.revision,
                "section_id": journey.section_id,
                "summary_id": journey.summary_id,
                **selection(versions(client, topic)),
            },
        )
        assert ok(replay)["imported"] is False, "historical imports survive a re-upload"

        failed = upload_pdf(client, topic, synthetic_pdf("bad", fail="parse"), name="broken.pdf")
        assert failed["status"] == "error" and "could not read" in failed["error"]
        assert client.get(f"/api/topics/{topic}/files/{failed['id']}/original").content.startswith(b"%PDF-")
        assert client.get(f"/api/topics/{topic}/files/{failed['id']}/map").status_code == 409
        assert client.post(f"/api/topics/{topic}/files/{failed['id']}/map").status_code == 409
        status, body = stream(
            client, f"/api/topics/{topic}/chat", chat_body("Use the broken file", file_ids=[failed["id"]])
        )
        assert status in {400, 409} and "detail" in body[0]


def test_archived_topic_disappears_from_every_route_but_keeps_originals_on_disk(tmp_path):
    ws = workspace(tmp_path, POLICY)
    gateway = ScriptedGateway()
    with running(ws, gateway) as client:
        journey = run_learner_journey(client, gateway)
        urls = [url for url, (status, _) in learner_views(client, journey.topic).items() if journey.topic in url]
        assert ok(client.delete(f"/api/topics/{journey.topic}")) == {"id": journey.topic, "archived": True}
        assert ok(client.get("/api/topics"))["topics"] == []
        for url in urls:
            response = client.get(url)
            assert response.status_code == 404, (url, response.text)
            assert response.json() == {"detail": "Topic not found."}
        assert any(path.suffix == ".pdf" for path in ws.topic_dir(journey.topic).iterdir())
        status, body = stream(client, f"/api/topics/{journey.topic}/chat", chat_body("still there?"))
        assert status == 404 and body == [{"detail": "Topic not found."}]


def test_topics_are_isolated_across_retrieval_chat_maps_and_conversations(tmp_path):
    ws = workspace(tmp_path)
    gateway = ScriptedGateway()
    secret = (("Secret", ("Topic B private passphrase zebra-orchid.",)),)
    with running(ws, gateway) as client:
        topic_a, topic_b = create_topic(client, "A"), create_topic(client, "B")
        file_a = upload_pdf(client, topic_a)["id"]
        file_b = upload_pdf(client, topic_b, synthetic_pdf("b", secret))["id"]
        named_b = ok(client.post(f"/api/topics/{topic_b}/conversations", json={"title": "B chat"}))["id"]

        for url in (
            f"/api/topics/{topic_a}/files/{file_b}/markdown",
            f"/api/topics/{topic_a}/files/{file_b}/original",
            f"/api/topics/{topic_a}/files/{file_b}/map",
            f"/api/topics/{topic_a}/conversations/{named_b}/messages",
            f"/api/topics/{topic_a}/query-traces?conversation_id={named_b}",
        ):
            assert client.get(url).status_code == 404, url
        assert client.post(f"/api/topics/{topic_a}/files/{file_b}/map").status_code == 404
        assert (
            client.post(f"/api/topics/{topic_a}/retrieval/trace", json={"query": "x", "file_ids": [file_b]}).status_code
            == 404
        )
        status, _ = stream(client, f"/api/topics/{topic_a}/chat", chat_body("zebra", file_ids=[file_b]))
        assert status == 404
        status, _ = stream(client, f"/api/topics/{topic_a}/conversations/{named_b}/chat", chat_body("zebra"))
        assert status == 404

        unscoped = ok(client.post(f"/api/topics/{topic_a}/retrieval/trace", json={"query": "zebra orchid passphrase"}))
        assert {hit["file_id"] for hit in unscoped["hits"]} <= {file_a}
        _chat(client, topic_a, "default", chat_body("zebra orchid passphrase?", file_ids=[file_a]))
        assert all("zebra-orchid" not in prompt_text(request) for request in gateway.requests)
        assert topic_b not in prompt_text(gateway.requests[-1])
        assert ok(client.get(f"/api/topics/{topic_b}/query-traces"))["traces"] == []


def test_two_app_instances_never_share_in_memory_state(tmp_path):
    first = build_app(workspace(tmp_path / "one"), ScriptedGateway())
    second = build_app(workspace(tmp_path / "two"), ScriptedGateway())
    assert first.state.deps.locks is not second.state.deps.locks
    assert first.state.deps.model_generation_lock is not second.state.deps.model_generation_lock
    assert first.state.deps.active_runs is not second.state.deps.active_runs


def test_nested_regeneration_reports_selected_path_and_replays_without_inference(tmp_path):
    ws = workspace(tmp_path, POLICY)
    gateway = ScriptedGateway()
    with running(ws, gateway) as client:
        topic = create_topic(client, "Nested versions")
        _chat(client, topic, "default", chat_body("Earlier retained question?"))
        _chat(client, topic, "default", chat_body("Original question?"))
        view = versions(client, topic)
        for question in ("First revision?", "Second revision?"):
            body = {
                "request_id": new_request_id(),
                "target_message_id": view["messages"][-2]["id"],
                **selection(view),
                "question": question,
                "file_ids": [],
                "model": MODEL,
                "context_limit": CONTEXT_LIMIT,
                "extra_search": False,
            }
            status, events = stream(client, f"/api/topics/{topic}/reprocess", body)
            assert status == 200 and events[-1]["type"] == "done"
            view = versions(client, topic)
            selected = [item for group in view["versions"] for item in group["alternatives"] if item["selected"]]
            assert len(selected) == 2
            assert {item["path_id"] for item in selected} == {view["active_path_id"]}
            assert view["messages"][-2]["content"] == question
            calls = len(gateway.requests)
            replay = ok(client.post(f"/api/topics/{topic}/reprocess", json=body))
            assert replay["already_accepted"] is True and replay["status"] == "completed"
            assert len(gateway.requests) == calls
            assert versions(client, topic) == view
        assert len(view["versions"][-1]["alternatives"]) == 3
