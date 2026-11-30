"""HTTP contract for prerequisite generation: admission refusals, event identity and failure publication."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import AsyncIterator
from datetime import datetime

import httpx
import pytest

from lab.document_map_store import map_filename
from lab.prerequisites import PREREQUISITE_PROMPT_VERSION
from lab.storage import write_json
from tests.test_web_prerequisites import (
    PrerequisiteFakeModel,
    _events,
    _generate_url,
    _model_response,
    _prepared,
    _request,
)

POLICY = "Synthetic full runtime policy."
SELECT_CV = "Select a successfully extracted, non-revoked CV before generating prerequisites."
BUSY = "This topic is busy. Wait for its current upload or reply to finish."
GENERIC = "Prerequisite generation could not be completed."
PRIVATE = "PRIVATE-provider-detail-7f3a"
THINKING = "PRIVATE-thinking-sentinel-91c2"


class ScriptedModel(PrerequisiteFakeModel):
    """Production `stream_chat` signature that replays scripted provider events under the generation lock."""

    def __init__(self, script: list[dict[str, object] | BaseException]):
        super().__init__()
        self.script = script

    def stream_chat(
        self,
        messages: list[dict],
        model: str,
        think: bool | str | None,
        context_limit: int,
        context_metadata: dict | None = None,
        *,
        generation_lock: asyncio.Lock,
        response_schema: dict | None = None,
    ) -> AsyncIterator[dict]:
        self.requests.append(
            {
                "messages": messages,
                "model": model,
                "think": think,
                "context_limit": context_limit,
                "context_metadata": context_metadata,
                "generation_lock": generation_lock,
                "response_schema": response_schema,
            }
        )

        async def events() -> AsyncIterator[dict]:
            try:
                async with generation_lock:
                    for item in self.script:
                        if isinstance(item, BaseException):
                            raise item
                        yield item
            finally:
                self.stream_closed = True

        return events()


def _token(text: str) -> dict[str, object]:
    return {"type": "token", "text": text}


DONE = {"type": "done", "model": "synthetic-model"}


def _response_with(**updates) -> str:
    value = json.loads(_model_response())
    value["requirements"][0].update(updates)
    return json.dumps(value)


def _state_url(topic: str) -> str:
    return f"/api/topics/{topic}/files/paper-1/prerequisites"


def _read(client, topic: str, **params) -> dict:
    response = client.get(_state_url(topic), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _state_path(client, topic: str):
    return client.app.state.deps.store.file_path(topic, "paper-1.prerequisites.json")


def _assert_released(client, topic: str) -> None:
    deps = client.app.state.deps
    assert topic not in deps.locks or not deps.locks[topic].locked()
    assert not deps.model_generation_lock.locked()
    assert deps.active_prerequisite_attempts == {}
    assert deps.active_runs._runs == set()


def _assert_nothing_started(client, topic: str, model: PrerequisiteFakeModel, profile_before: dict) -> None:
    assert model.requests == []
    assert not _state_path(client, topic).exists()
    assert client.app.state.deps.profile_store.read_proficiency() == profile_before
    _assert_released(client, topic)


@pytest.mark.parametrize(
    "patch",
    [
        {"extra": True},
        {"revision": None},
        {"revision": "A" * 64},
        {"revision": "a" * 63},
        {"model": ""},
        {"model": "m" * 201},
        {"context_limit": 1023},
        {"context_limit": 32769},
        {"context_limit": "large"},
        {"think": "max"},
        {"goal": "g" * 2001},
    ],
    ids=[
        "extra-field",
        "missing-revision",
        "uppercase-revision",
        "short-revision",
        "empty-model",
        "long-model",
        "small-context",
        "large-context",
        "non-integer-context",
        "unknown-think",
        "long-goal",
    ],
)
def test_malformed_body_is_rejected_before_admission(tmp_path, patch):
    client, topic, outline, model, _cv = _prepared(tmp_path)
    body = {**_request(outline), **patch}
    if patch.get("revision", "") is None:
        body.pop("revision")
    before = client.app.state.deps.profile_store.read_proficiency()

    response = client.post(_generate_url(topic, outline["sections"][0]["id"]), json=body)

    assert response.status_code == 422
    _assert_nothing_started(client, topic, model, before)


@pytest.mark.parametrize(
    ("patch", "section", "message"),
    [
        ({"model": "   "}, None, "Choose a valid local model before generating prerequisites."),
        ({"goal": "bell\x07"}, None, "The learning goal must be at most 2000 printable characters."),
        ({}, "missing-section", "Section is not present in the current document map."),
    ],
    ids=["blank-model", "control-character-goal", "unknown-section"],
)
def test_plan_refusals_are_bad_requests_without_an_attempt(tmp_path, patch, section, message):
    client, topic, outline, model, _cv = _prepared(tmp_path)
    before = client.app.state.deps.profile_store.read_proficiency()

    response = client.post(
        _generate_url(topic, section or outline["sections"][0]["id"]), json={**_request(outline), **patch}
    )

    assert (response.status_code, response.json()) == (400, {"detail": message})
    _assert_nothing_started(client, topic, model, before)


def test_unknown_topic_and_file_are_not_found(tmp_path):
    client, topic, outline, model, _cv = _prepared(tmp_path)
    section = outline["sections"][0]["id"]

    missing_topic = client.post(_generate_url("missing-topic", section), json=_request(outline))
    missing_file = client.post(
        f"/api/topics/{topic}/files/paper-2/map/sections/{section}/prerequisites", json=_request(outline)
    )

    assert (missing_topic.status_code, missing_topic.json()) == (404, {"detail": "Topic not found."})
    assert (missing_file.status_code, missing_file.json()) == (
        404,
        {"detail": "Attachment not found in the selected topic."},
    )
    assert model.requests == []
    _assert_released(client, topic)
    _assert_released(client, "missing-topic")


def _remove_map(client, topic):
    client.app.state.deps.store.file_path(topic, map_filename("paper-1")).unlink()


def _change_source(client, topic):
    path = client.app.state.deps.store.file_path(topic, "paper.docling.json")
    document = json.loads(path.read_text(encoding="utf-8"))
    document["name"] = "Changed synthetic source"
    write_json(path, document)


def _fail_conversion(client, topic):
    store = client.app.state.deps.store
    path = store.topic(topic) / "files.json"
    records = json.loads(path.read_text(encoding="utf-8"))
    write_json(path, [{**records[0], "status": "error"}])


def _revoke(client, _topic):
    profile_store = client.app.state.deps.profile_store
    profile = profile_store.read_profile()
    profile_store.revoke_cv(profile["active_cv_id"], expected_revision=profile["revision"])


def _tamper_cv_text(client, _topic):
    profile_store = client.app.state.deps.profile_store
    profile_store._text_path(profile_store.read_profile()["active_cv_id"]).write_text("tampered", encoding="utf-8")


def _remove_policy(client, _topic):
    client.app.state.deps.config.runtime_policy_path.unlink()


@pytest.mark.parametrize(
    ("prepare", "setup", "patch", "status", "detail"),
    [
        ({}, _remove_map, {}, 409, "Build the current document map before generating prerequisites."),
        ({}, _change_source, {}, 409, "Build the current document map before generating prerequisites."),
        (
            {},
            None,
            {"revision": "f" * 64},
            409,
            "The selected document map revision changed. Reload it before generating prerequisites.",
        ),
        ({}, _fail_conversion, {}, 409, "Prerequisites can only be saved for a ready attachment."),
        ({"cv_text": None}, None, {}, 409, SELECT_CV),
        ({"cv_text": "Failed extraction", "cv_status": "error"}, None, {}, 409, SELECT_CV),
        ({}, _revoke, {}, 409, SELECT_CV),
        ({}, _tamper_cv_text, {}, 500, "A registered CV extraction failed its integrity check; restore a backup."),
        (
            {"policy": "  \n"},
            None,
            {},
            500,
            "The Learning Lab runtime policy is empty. Restore its contents and retry.",
        ),
        (
            {},
            _remove_policy,
            {},
            500,
            "The Learning Lab runtime policy is unavailable. Restore the configured policy file and retry.",
        ),
        (
            {"cv_text": "X" * 12000},
            None,
            {"context_limit": 1024},
            422,
            "The complete section, CV and runtime policy do not fit this model context. "
            "Choose a smaller section or a larger supported context.",
        ),
    ],
    ids=[
        "map-not-built",
        "map-stale",
        "stale-revision",
        "attachment-not-ready",
        "no-cv",
        "failed-cv",
        "revoked-cv",
        "tampered-cv-text",
        "blank-policy",
        "missing-policy",
        "does-not-fit",
    ],
)
def test_admission_refusals_have_exact_details_and_leave_no_trace(tmp_path, prepare, setup, patch, status, detail):
    client, topic, outline, model, _cv = _prepared(tmp_path, **prepare)
    if setup is not None:
        setup(client, topic)
    before = client.app.state.deps.profile_store.read_proficiency()

    response = client.post(_generate_url(topic, outline["sections"][0]["id"]), json={**_request(outline), **patch})

    assert (response.status_code, response.json()) == (status, {"detail": detail})
    _assert_nothing_started(client, topic, model, before)


def test_successful_generation_events_share_one_identity_and_match_saved_state(tmp_path):
    output = _model_response()
    third = len(output) // 3
    model = ScriptedModel(
        [
            {"type": "thinking", "text": THINKING},
            _token(output[:third]),
            {"type": "thinking", "text": THINKING},
            _token(output[third : 2 * third]),
            _token(output[2 * third :]),
            DONE,
        ]
    )
    client, topic, outline, model, cv = _prepared(tmp_path, model=model, policy=POLICY)
    section = outline["sections"][0]

    response = client.post(_generate_url(topic, section["id"]), json=_request(outline))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"
    events = _events(response)
    assert [event["type"] for event in events] == ["started", "progress", "progress", "progress", "done"]
    started, *progress, done = events
    attempt_id = started["attempt_id"]
    assert re.fullmatch(r"[0-9a-f]{32}", attempt_id)
    assert re.fullmatch(r"[0-9a-f]{32}", started["attempt"]["assessment_id"])
    assert attempt_id != started["attempt"]["assessment_id"]
    assert datetime.fromisoformat(started["attempt"]["started_at"]).utcoffset() is not None
    assert set(started) == {"type", "attempt_id", "revision", "section_id", "attempt"}
    assert (started["revision"], started["section_id"]) == (outline["revision"], section["id"])
    attempt = started["attempt"]
    assert attempt == {
        "id": attempt_id,
        "assessment_id": attempt["assessment_id"],
        "topic_id": topic,
        "file_id": "paper-1",
        "map_revision": outline["revision"],
        "section_id": section["id"],
        "status": "generating",
        "started_at": attempt["started_at"],
        "finished_at": None,
        "provenance": {
            "prompt_version": PREREQUISITE_PROMPT_VERSION,
            "source_sha256": attempt["provenance"]["source_sha256"],
            "runtime_policy_sha256": hashlib.sha256(POLICY.encode()).hexdigest(),
            "cv_id": cv["id"],
            "cv_text_sha256": cv["extracted_sha256"],
            "goal": "Understand this section at a high level",
            "model": "synthetic-model",
        },
        "diagnostic": None,
    }
    assert progress == [{"type": "progress", "attempt_id": attempt_id, "phase": "generating"}] * 3
    assert set(done) == {"type", "attempt_id", "assessment", "proficiency_revision", "attempt"}
    assert done["attempt_id"] == attempt_id
    assessment = done["assessment"]
    assert done["attempt"] == {
        **attempt,
        "status": "completed",
        "finished_at": assessment["finished_at"],
        "diagnostic": None,
    }
    assert (assessment["attempt_id"], assessment["assessment_id"]) == (attempt_id, attempt["assessment_id"])
    assert (assessment["map_revision"], assessment["section_id"], assessment["cv_id"]) == (
        outline["revision"],
        section["id"],
        cv["id"],
    )
    assert [
        (item["requirement_id"], item["concept"], item["question"], item["comfort"], item["comfort_status"])
        for item in assessment["requirements"]
    ] == [
        (
            "req-" + hashlib.sha256(f"{attempt['assessment_id']}:{index}".encode()).hexdigest()[:24],
            concept,
            f"Are you already comfortable with {concept}?",
            None,
            "pending",
        )
        for index, concept in enumerate(["Basic programming", "Probability"])
    ]

    saved = _read(client, topic, section_id=section["id"])
    assert saved["attempts"] == [done["attempt"]]
    assert saved["assessments"] == [assessment]
    assert saved["current_assessment"] == assessment
    proficiency = client.app.state.deps.profile_store.read_proficiency()
    assert done["proficiency_revision"] == proficiency["revision"] == 1
    assert [
        (
            entry["concept"],
            entry["comfort"],
            entry["notes"],
            entry["source_kind"],
            entry["topic_id"],
            entry["assessment_id"],
        )
        for entry in proficiency["entries"]
    ] == [
        (concept, None, "", "model_requirement", topic, attempt["assessment_id"])
        for concept in ["Basic programming", "Probability"]
    ]
    assert THINKING not in response.text
    assert output not in response.text
    assert THINKING not in _state_path(client, topic).read_text(encoding="utf-8")
    assert THINKING not in json.dumps(proficiency)
    assert model.stream_closed
    _assert_released(client, topic)


def test_model_request_carries_exact_settings_prompt_accounting_and_shared_lock(tmp_path):
    client, topic, outline, model, _cv = _prepared(tmp_path)
    body = {**_request(outline), "think": "high", "context_limit": 16384}

    response = client.post(_generate_url(topic, outline["sections"][0]["id"]), json=body)

    assert _events(response)[-1]["type"] == "done"
    [call] = model.requests
    assert (call["model"], call["think"], call["context_limit"]) == ("synthetic-model", "high", 16384)
    assert call["generation_lock"] is client.app.state.deps.model_generation_lock
    assert call["context_metadata"] == {
        "used": call["context_metadata"]["used"],
        "limit": 16384,
        "reserve": 2048,
        "estimated": True,
        "truncated_messages": 0,
    }
    assert 0 < call["context_metadata"]["used"] <= 16384 - 2048
    assert call["response_schema"]["properties"]["requirements"]["items"]["properties"]["source_labels"]["items"][
        "enum"
    ] == ["S1", "S2"]


def test_context_limit_and_think_defaults_apply_when_omitted(tmp_path):
    client, topic, outline, model, _cv = _prepared(tmp_path)
    body = {"revision": outline["revision"], "model": "synthetic-model"}

    response = client.post(_generate_url(topic, outline["sections"][0]["id"]), json=body)

    assert _events(response)[-1]["type"] == "done"
    assert (model.requests[0]["context_limit"], model.requests[0]["think"]) == (32768, None)


@pytest.mark.parametrize(
    ("goal", "visible"),
    [
        (None, "Understand the selected section: Methods"),
        ("   ", "Understand the selected section: Methods"),
        ("  Reproduce the method  ", "Reproduce the method"),
    ],
    ids=["omitted", "blank", "padded"],
)
def test_request_goal_is_resolved_and_never_replaced_by_the_topic_goal(tmp_path, goal, visible):
    client, topic, outline, model, _cv = _prepared(tmp_path)
    body = {**_request(outline), "goal": goal}

    events = _events(client.post(_generate_url(topic, outline["sections"][0]["id"]), json=body))

    assert events[0]["attempt"]["provenance"]["goal"] == visible
    assert model.requests[0]["messages"][1]["content"].startswith(f"Learning goal: {visible}\n\n")
    assert "TOPIC GOAL" not in json.dumps(model.requests[0]["messages"])


FAILURES = [
    (
        "provider-error",
        [_token(_model_response()), {"type": "error", "message": PRIVATE}],
        "The local model could not complete prerequisite generation.",
        1,
    ),
    ("early-eof", [_token(_model_response())], "The model stream ended before completion.", 1),
    (
        "non-text-token",
        [_token(_model_response()), {"type": "token", "text": 5}],
        "The model stream returned malformed text.",
        1,
    ),
    ("unsupported-event", [{"type": "image", "data": PRIVATE}], "The model stream returned an unsupported event.", 0),
    (
        "oversized-token",
        [_token("x" * 24_001), DONE],
        "The model response exceeded the allowed size; retry generation.",
        0,
    ),
    (
        "oversized-total",
        [_token("x" * 12_000), _token("x" * 12_001), DONE],
        "The model response exceeded the allowed size; retry generation.",
        1,
    ),
    ("invalid-json", [_token("not-json"), DONE], "The model returned invalid prerequisite JSON; retry generation.", 1),
    (
        "thinking-only",
        [{"type": "thinking", "text": THINKING}, DONE],
        "The model returned invalid prerequisite JSON; retry generation.",
        0,
    ),
    (
        "extra-field",
        [_token(json.dumps({**json.loads(_model_response()), "action": "course"})), DONE],
        "The prerequisite response has an invalid structure; retry generation.",
        1,
    ),
    (
        "unknown-section-label",
        [_token(_response_with(source_labels=["S9"])), DONE],
        "A prerequisite cites missing or unknown section evidence; retry generation.",
        1,
    ),
    (
        "false-cv-quote",
        [_token(_response_with(cv_background="mentioned", cv_source_labels=["CV1"], cv_quote=PRIVATE)), DONE],
        "A cited CV quote is not an exact substring of the selected CV; retry generation.",
        1,
    ),
    ("provider-exception", [_token("{"), RuntimeError(PRIVATE)], GENERIC, 1),
]


@pytest.mark.parametrize(
    ("script", "message", "progress"), [case[1:] for case in FAILURES], ids=[c[0] for c in FAILURES]
)
def test_every_generation_failure_publishes_one_error_and_no_assessment(tmp_path, script, message, progress):
    model = ScriptedModel(script)
    client, topic, outline, model, _cv = _prepared(tmp_path, model=model)
    section = outline["sections"][0]
    profile_before = client.app.state.deps.profile_store.read_proficiency()

    response = client.post(_generate_url(topic, section["id"]), json=_request(outline))

    assert response.status_code == 200
    events = _events(response)
    assert [event["type"] for event in events] == ["started", *["progress"] * progress, "error"]
    attempt_id = events[0]["attempt_id"]
    assert {event["attempt_id"] for event in events} == {attempt_id}
    error = events[-1]
    assert set(error) == {"type", "attempt_id", "message", "attempt"}
    assert error["message"] == message
    assert error["attempt"] == {
        **events[0]["attempt"],
        "status": "error",
        "finished_at": error["attempt"]["finished_at"],
        "diagnostic": message,
    }
    saved = _read(client, topic, section_id=section["id"])
    assert saved["attempts"] == [error["attempt"]]
    assert saved["assessments"] == []
    assert saved["current_assessment"] is None
    assert client.app.state.deps.profile_store.read_proficiency() == profile_before
    assert PRIVATE not in response.text
    assert PRIVATE not in _state_path(client, topic).read_text(encoding="utf-8")
    assert THINKING not in response.text
    assert model.stream_closed
    _assert_released(client, topic)


def test_source_change_during_generation_refuses_publication(tmp_path):
    model = PrerequisiteFakeModel()
    client, topic, outline, model, _cv = _prepared(tmp_path, model=model)
    model.on_done = lambda: _change_source(client, topic)
    section = outline["sections"][0]

    events = _events(client.post(_generate_url(topic, section["id"]), json=_request(outline)))

    message = "The source document changed while prerequisites were generating."
    assert (events[-1]["type"], events[-1]["message"], events[-1]["attempt"]["diagnostic"]) == (
        "error",
        message,
        message,
    )
    assert client.app.state.deps.profile_store.read_proficiency()["entries"] == []
    _assert_released(client, topic)


def test_proficiency_capacity_refusal_publishes_nothing_and_keeps_learner_rows(tmp_path):
    client, topic, outline, model, _cv = _prepared(tmp_path)
    profile_store = client.app.state.deps.profile_store
    profile_store.save_proficiency_batch(
        additions=[{"concept": f"Manual concept {index}", "comfort": "new", "notes": ""} for index in range(499)],
        updates=[],
        expected_revision=0,
    )
    before = profile_store.read_proficiency()

    events = _events(client.post(_generate_url(topic, outline["sections"][0]["id"]), json=_request(outline)))

    message = "My proficiency supports up to 500 entries."
    assert (events[-1]["type"], events[-1]["message"], events[-1]["attempt"]["status"]) == ("error", message, "error")
    assert profile_store.read_proficiency() == before
    assert _read(client, topic)["assessments"] == []
    _assert_released(client, topic)


def test_regeneration_creates_a_new_identity_and_keeps_history(tmp_path):
    client, topic, outline, _model, _cv = _prepared(tmp_path)
    url = _generate_url(topic, outline["sections"][0]["id"])

    first = _events(client.post(url, json=_request(outline)))[-1]
    second = _events(client.post(url, json=_request(outline)))[-1]

    assert first["attempt_id"] != second["attempt_id"]
    assert first["assessment"]["assessment_id"] != second["assessment"]["assessment_id"]
    assert {item["requirement_id"] for item in first["assessment"]["requirements"]}.isdisjoint(
        item["requirement_id"] for item in second["assessment"]["requirements"]
    )
    saved = _read(client, topic)
    assert saved["assessments"] == [first["assessment"], second["assessment"]]
    assert saved["attempts"] == [first["attempt"], second["attempt"]]
    assert saved["current_assessment"] == second["assessment"]
    entries = client.app.state.deps.profile_store.read_proficiency()["entries"]
    assert [entry["assessment_id"] for entry in entries] == [first["assessment"]["assessment_id"]] * 2 + [
        second["assessment"]["assessment_id"]
    ] * 2
    assert second["proficiency_revision"] == 2


def test_failed_regeneration_preserves_the_exact_prior_result_and_rows(tmp_path):
    model = ScriptedModel([_token(_model_response()), DONE])
    client, topic, outline, model, _cv = _prepared(tmp_path, model=model)
    url = _generate_url(topic, outline["sections"][0]["id"])
    first = _events(client.post(url, json=_request(outline)))[-1]
    rows = client.app.state.deps.profile_store.read_proficiency()
    model.script = [_token(_model_response()), {"type": "error", "message": PRIVATE}]

    failed = _events(client.post(url, json=_request(outline)))[-1]

    saved = _read(client, topic)
    assert failed["type"] == "error"
    assert saved["assessments"] == [first["assessment"]]
    assert saved["current_assessment"] == first["assessment"]
    assert [item["status"] for item in saved["attempts"]] == ["completed", "error"]
    assert saved["attempts"][0] == first["attempt"]
    assert client.app.state.deps.profile_store.read_proficiency() == rows


def test_state_read_reports_current_selection_against_live_inputs(tmp_path):
    client, topic, outline, _model, cv = _prepared(tmp_path)
    section = outline["sections"][0]

    empty = _read(client, topic)
    assert empty == {
        "schema_version": 1,
        "topic_id": topic,
        "file_id": "paper-1",
        "map_revision": outline["revision"],
        "selected_cv": {
            "id": cv["id"],
            "original_name": "Synthetic CV.pdf",
            "extracted_sha256": cv["extracted_sha256"],
        },
        "attempts": [],
        "assessments": [],
        "current_assessment": None,
    }

    done = _events(client.post(_generate_url(topic, section["id"]), json=_request(outline)))[-1]
    assert _read(client, topic)["current_assessment"] == done["assessment"]
    assert _read(client, topic, section_id=section["id"])["current_assessment"] == done["assessment"]
    other_section = _read(client, topic, section_id="other-section")
    assert other_section["current_assessment"] is None
    assert other_section["assessments"] == [done["assessment"]]

    profile_store = client.app.state.deps.profile_store
    other = profile_store.register_cv("Other CV.pdf", b"other original", "Other background", {"status": "ready"})
    profile_store.select_cv(other["id"], expected_revision=profile_store.read_profile()["revision"])
    switched = _read(client, topic)
    assert switched["selected_cv"]["id"] == other["id"]
    assert switched["current_assessment"] is None
    assert switched["assessments"] == [done["assessment"]]

    profile_store.revoke_cv(other["id"], expected_revision=profile_store.read_profile()["revision"])
    revoked = _read(client, topic)
    assert (revoked["selected_cv"], revoked["current_assessment"]) == (None, None)

    _change_source(client, topic)
    stale = _read(client, topic)
    assert (stale["map_revision"], stale["current_assessment"]) == (None, None)
    assert stale["assessments"] == [done["assessment"]]


def test_state_read_failures_have_exact_details_and_do_not_rewrite(tmp_path):
    client, topic, outline, _model, _cv = _prepared(tmp_path)
    _events(client.post(_generate_url(topic, outline["sections"][0]["id"]), json=_request(outline)))

    missing = client.get(_state_url(topic), params={"assessment_id": "missing-assessment"})
    ambiguous = client.get(_state_url(topic), params={"assessment_id": "x", "section_id": "y"})
    assert (missing.status_code, missing.json()) == (404, {"detail": "Completed prerequisite assessment not found."})
    assert (ambiguous.status_code, ambiguous.json()) == (
        400,
        {"detail": "Choose either a historical assessment or a current section selection."},
    )

    path = _state_path(client, topic)
    state = json.loads(path.read_text(encoding="utf-8"))
    state["assessments"][0]["requirements"][0]["comfort"] = "comfortable"
    path.write_text(json.dumps(state), encoding="utf-8")
    before = path.read_bytes()
    for params in ({}, {"assessment_id": state["assessments"][0]["assessment_id"]}):
        corrupt = client.get(_state_url(topic), params=params)
        assert (corrupt.status_code, corrupt.json()) == (
            500,
            {"detail": "Prerequisite requirement identity, question, evidence or pending answer is invalid."},
        )
    assert path.read_bytes() == before
    _assert_released(client, topic)


def _orphan(client, topic, outline, cv, attempt_id="a" * 32, assessment_id="b" * 32):
    from lab.prerequisite_store import write_prerequisite_attempt

    deps = client.app.state.deps
    write_prerequisite_attempt(
        deps.store,
        topic,
        "paper-1",
        {
            "id": attempt_id,
            "assessment_id": assessment_id,
            "topic_id": topic,
            "file_id": "paper-1",
            "map_revision": outline["revision"],
            "section_id": outline["sections"][0]["id"],
            "status": "generating",
            "started_at": "2026-10-13T00:00:00+00:00",
            "finished_at": None,
            "provenance": {
                "prompt_version": "test-v1",
                "source_sha256": "c" * 64,
                "runtime_policy_sha256": "d" * 64,
                "cv_id": cv["id"],
                "cv_text_sha256": cv["extracted_sha256"],
                "goal": "test goal",
                "model": "synthetic-model",
            },
            "diagnostic": None,
        },
    )
    requirement_id = "req-" + hashlib.sha256(f"{assessment_id}:0".encode()).hexdigest()[:24]
    deps.profile_store.register_model_requirements(
        [{"requirement_id": requirement_id, "concept": "Orphan pending"}],
        topic_id=topic,
        assessment_id=assessment_id,
        selected_cv_id=cv["id"],
        selected_cv_text_sha256=cv["extracted_sha256"],
    )


def _active(topic, file_id="paper-1"):
    from lab.web.deps import ActivePrerequisite

    return ActivePrerequisite(topic=topic, file_id=file_id, revision="f" * 64, section_id="s")


def test_idle_read_does_not_relabel_an_attempt_registered_live_for_this_file(tmp_path):
    client, topic, outline, _model, cv = _prepared(tmp_path)
    deps = client.app.state.deps
    _orphan(client, topic, outline, cv)

    deps.active_prerequisite_attempts["a" * 32] = _active(topic)

    assert _read(client, topic)["attempts"][0]["status"] == "generating"
    assert len(deps.profile_store.read_proficiency()["entries"]) == 1


@pytest.mark.parametrize("owner", ["other-file", "other-topic"])
def test_live_attempt_registered_for_another_file_or_topic_does_not_block_recovery(tmp_path, owner):
    client, topic, outline, _model, cv = _prepared(tmp_path)
    deps = client.app.state.deps
    _orphan(client, topic, outline, cv)
    deps.active_prerequisite_attempts["a" * 32] = (
        _active(topic, file_id="paper-2") if owner == "other-file" else _active("other-topic")
    )

    recovered = _read(client, topic)["attempts"][0]

    assert (recovered["status"], recovered["diagnostic"]) == (
        "interrupted",
        "Generation ended before completion. Retry the prerequisite assessment.",
    )
    assert deps.profile_store.read_proficiency()["entries"] == []


def test_busy_topic_refuses_generation_and_defers_read_recovery(tmp_path):
    client, topic, outline, model, cv = _prepared(tmp_path)
    app = client.app
    deps = app.state.deps
    _orphan(client, topic, outline, cv)
    url = _generate_url(topic, outline["sections"][0]["id"])

    async def scenario():
        lock = deps.locks.setdefault(topic, asyncio.Lock())
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
            async with lock:
                busy = await asyncio.wait_for(http.post(url, json=_request(outline)), timeout=5)
                read = await asyncio.wait_for(http.get(_state_url(topic)), timeout=5)
                assert lock.locked()
            idle = await asyncio.wait_for(http.get(_state_url(topic)), timeout=5)
        return busy, read, idle

    busy, read, idle = asyncio.run(scenario())

    assert (busy.status_code, busy.json()) == (409, {"detail": BUSY})
    assert model.requests == []
    assert read.status_code == 200 and read.json()["attempts"][0]["status"] == "generating"
    assert idle.json()["attempts"][0]["status"] == "interrupted"
    assert deps.profile_store.read_proficiency()["entries"] == []
    _assert_released(client, topic)


def test_concurrent_generation_is_busy_while_the_live_attempt_stays_generating(tmp_path):
    model = PrerequisiteFakeModel()
    model.hold_after_token = True
    client, topic, outline, model, _cv = _prepared(tmp_path, model=model)
    app = client.app
    url = _generate_url(topic, outline["sections"][0]["id"])

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
            first = asyncio.create_task(http.post(url, json=_request(outline)))
            await asyncio.wait_for(model.token_sent.wait(), timeout=5)
            second = await asyncio.wait_for(http.post(url, json=_request(outline)), timeout=5)
            during = await asyncio.wait_for(http.get(_state_url(topic)), timeout=5)
            live = dict(app.state.deps.active_prerequisite_attempts)
            model.allow_done.set()
            return await asyncio.wait_for(first, timeout=5), second, during, live

    first, second, during, live = asyncio.run(scenario())

    assert (second.status_code, second.json()) == (409, {"detail": BUSY})
    assert [item["status"] for item in during.json()["attempts"]] == ["generating"]
    started = _events(first)[0]
    assert list(live) == [started["attempt_id"]]
    assert (live[started["attempt_id"]].topic, live[started["attempt_id"]].file_id) == (topic, "paper-1")
    assert _events(first)[-1]["type"] == "done"
    assert len(model.requests) == 1
    _assert_released(client, topic)
