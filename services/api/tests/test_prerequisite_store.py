"""Topic-scoped persistence contracts for generated prerequisite assessments."""

from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import threading

import pytest

from lab.errors import Conflict, CorruptData, InvalidInput, NotFound
from lab.prerequisite_store import (
    current_assessment,
    empty_prerequisite_state,
    get_prerequisite_state,
    prerequisite_filename,
    recover_interrupted_attempts,
    validate_prerequisite_state,
    write_prerequisite_attempt,
)
from lab.storage import Store, write_json

MAP_REVISION = "a" * 64
SOURCE_HASH = "b" * 64
CV_ID = "c" * 32
CV_HASH = "d" * 64
POLICY_HASH = "e" * 64
FINISHED = "2026-10-13T10:01:00+00:00"
INTERRUPTED = "Generation ended before completion. Retry the prerequisite assessment."


@pytest.fixture
def scoped_store(tmp_path):
    store = Store(tmp_path / "topics", tmp_path / "settings.json")
    topic = store.create("Synthetic prerequisites")
    file_id = "synthetic-paper"
    write_json(
        store.topic(topic["id"]) / "files.json",
        [{"id": file_id, "name": "synthetic.pdf", "status": "ready"}],
    )
    return store, topic["id"], file_id


def _attempt(*, attempt_id="attempt-1", assessment_id="assessment-1", status="generating", finished_at=None):
    return {
        "id": attempt_id,
        "assessment_id": assessment_id,
        "topic_id": "synthetic-topic",
        "file_id": "synthetic-paper",
        "map_revision": MAP_REVISION,
        "section_id": "section-1",
        "status": status,
        "started_at": "2026-10-13T10:00:00+00:00",
        "finished_at": finished_at,
        "provenance": {
            "prompt_version": "section-prerequisites-v1",
            "source_sha256": SOURCE_HASH,
            "runtime_policy_sha256": POLICY_HASH,
            "cv_id": CV_ID,
            "cv_text_sha256": CV_HASH,
            "goal": "Understand synthetic section",
            "model": "local-model",
        },
        "diagnostic": None,
    }


def _assessment(*, attempt_id="attempt-1", assessment_id="assessment-1"):
    return {
        "attempt_id": attempt_id,
        "assessment_id": assessment_id,
        "topic_id": "synthetic-topic",
        "file_id": "synthetic-paper",
        "map_revision": MAP_REVISION,
        "section_id": "section-1",
        "cv_id": CV_ID,
        "cv_text_sha256": CV_HASH,
        "source_sha256": SOURCE_HASH,
        "overview": "A concise overview.",
        "requirements": [
            {
                "requirement_id": "req-" + hashlib.sha256(f"{assessment_id}:0".encode()).hexdigest()[:24],
                "concept": "Basic programming",
                "reason": "The section describes an algorithm.",
                "question": "Are you already comfortable with Basic programming?",
                "source_labels": ["S1"],
                "cv_background": "not_stated",
                "cv_source_labels": [],
                "cv_quote": "",
                "comfort": None,
                "comfort_status": "pending",
            }
        ],
        "sources": [{"label": "S1", "unit_id": "unit-1", "source_refs": ["p1"], "pages": [1]}],
        "finished_at": FINISHED,
    }


def _write(store, topic_id, file_id, attempt, assessment=None):
    attempt = {**attempt, "topic_id": topic_id}
    if assessment is not None:
        assessment = {**assessment, "topic_id": topic_id}
    return write_prerequisite_attempt(store, topic_id, file_id, attempt, assessment=assessment)


def _complete(store, topic_id, file_id, attempt=None, assessment=None):
    attempt = attempt or _attempt()
    _write(store, topic_id, file_id, attempt)
    completed = {**attempt, "status": "completed", "finished_at": FINISHED}
    return _write(store, topic_id, file_id, completed, assessment or _assessment())


def _path(store, topic_id, file_id):
    return store.topic(topic_id) / f"{file_id}.prerequisites.json"


def _snapshot(path):
    if not path.exists():
        return None
    stat = os.stat(path)
    return path.read_bytes(), stat.st_ino, stat.st_mtime_ns


def _refused(error, message, operation, path):
    before = _snapshot(path)
    with pytest.raises(error) as raised:
        operation()
    assert raised.value.message == message
    assert _snapshot(path) == before


def test_missing_state_is_empty_and_topic_local(scoped_store):
    store, topic_id, file_id = scoped_store

    state = get_prerequisite_state(store, topic_id, file_id)

    assert state == {
        "schema_version": 1,
        "topic_id": topic_id,
        "file_id": file_id,
        "attempts": [],
        "assessments": [],
    }
    assert state == empty_prerequisite_state(topic_id, file_id)
    assert not _path(store, topic_id, file_id).exists()
    with pytest.raises(NotFound) as raised:
        get_prerequisite_state(store, "another-topic", file_id)
    assert raised.value.message == "Topic not found."


def test_state_filename_is_deterministic_and_requires_a_safe_file_id():
    assert prerequisite_filename("synthetic-paper") == "synthetic-paper.prerequisites.json"
    for unsafe in ("../paper", "Paper", ""):
        with pytest.raises(InvalidInput) as raised:
            prerequisite_filename(unsafe)
        assert raised.value.message == "Invalid ID: use lowercase letters, digits, hyphens or underscores."


@pytest.mark.parametrize(
    ("files", "file_id", "error", "message"),
    [
        (
            [{"id": "synthetic-paper", "status": "processing"}],
            "synthetic-paper",
            Conflict,
            "Prerequisites can only be saved for a ready attachment.",
        ),
        (
            [{"id": "synthetic-paper", "status": "error"}],
            "synthetic-paper",
            Conflict,
            "Prerequisites can only be saved for a ready attachment.",
        ),
        ([], "synthetic-paper", NotFound, "Attachment not found in the selected topic."),
        ([], "Bad/ID", InvalidInput, "Invalid ID: use lowercase letters, digits, hyphens or underscores."),
    ],
    ids=["processing", "failed-conversion", "unknown-file", "unsafe-file-id"],
)
def test_every_entry_point_requires_an_existing_ready_attachment(scoped_store, files, file_id, error, message):
    store, topic_id, _file_id = scoped_store
    write_json(store.topic(topic_id) / "files.json", [{**item, "name": "synthetic.pdf"} for item in files])
    attempt = {**_attempt(), "topic_id": topic_id}

    for operation in (
        lambda: get_prerequisite_state(store, topic_id, file_id),
        lambda: write_prerequisite_attempt(store, topic_id, file_id, attempt),
        lambda: recover_interrupted_attempts(
            store, topic_id, file_id, active_attempt_ids=set(), finished_at="2026-10-13T11:00:00+00:00"
        ),
    ):
        with pytest.raises(error) as raised:
            operation()
        assert raised.value.message == message
    assert [path.name for path in store.topic(topic_id).iterdir() if "prerequisites" in path.name] == []


def test_completed_assessment_is_immutable_and_excludes_prompt_material(scoped_store):
    store, topic_id, file_id = scoped_store
    attempt = _attempt()
    assessment = _assessment()

    completed = {**attempt, "status": "completed", "finished_at": FINISHED}
    _complete(store, topic_id, file_id, attempt, assessment)
    path = _path(store, topic_id, file_id)
    before = _snapshot(path)
    replay = _write(store, topic_id, file_id, completed, assessment)

    expected = {**assessment, "topic_id": topic_id}
    assert replay["assessments"] == [expected]
    assert _snapshot(path) == before
    raw = path.read_text(encoding="utf-8")
    assert "complete-cv" not in raw
    assert "runtime-policy" not in raw
    assert '"messages"' not in raw
    _refused(
        Conflict,
        "This prerequisite attempt already has a different completed result.",
        lambda: _write(store, topic_id, file_id, completed, {**assessment, "overview": "changed"}),
        path,
    )


def test_full_lifecycle_persists_exact_records_in_order(scoped_store):
    store, topic_id, file_id = scoped_store
    first = {**_attempt(), "topic_id": topic_id}
    second = {**_attempt(attempt_id="attempt-2", assessment_id="assessment-2"), "topic_id": topic_id}

    generating = write_prerequisite_attempt(store, topic_id, file_id, first)
    assert generating["attempts"] == [first]
    _write(store, topic_id, file_id, second)
    completed = {**first, "status": "completed", "finished_at": FINISHED}
    _write(store, topic_id, file_id, completed, _assessment())
    failed = {
        **second,
        "status": "error",
        "finished_at": "2026-10-13T10:02:00+00:00",
        "diagnostic": "Synthetic failure",
    }
    final = _write(store, topic_id, file_id, failed)

    assert final == {
        "schema_version": 1,
        "topic_id": topic_id,
        "file_id": file_id,
        "attempts": [completed, failed],
        "assessments": [{**_assessment(), "topic_id": topic_id}],
    }
    assert json.loads(_path(store, topic_id, file_id).read_text(encoding="utf-8")) == final
    assert get_prerequisite_state(store, topic_id, file_id) == final
    assert [item.name for item in store.topic(topic_id).iterdir() if item.name.startswith(".write-")] == []


def test_returned_and_read_states_are_independent_copies(scoped_store):
    store, topic_id, file_id = scoped_store
    returned = _complete(store, topic_id, file_id)
    saved = copy.deepcopy(returned)

    returned["attempts"][0]["status"] = "error"
    returned["assessments"][0]["requirements"].clear()
    read = get_prerequisite_state(store, topic_id, file_id)
    read["assessments"][0]["overview"] = "mutated"

    assert get_prerequisite_state(store, topic_id, file_id) == saved


def test_identical_generating_replay_does_not_rewrite_the_file(scoped_store):
    store, topic_id, file_id = scoped_store
    _write(store, topic_id, file_id, _attempt())
    path = _path(store, topic_id, file_id)
    before = _snapshot(path)

    replay = _write(store, topic_id, file_id, _attempt())

    assert replay["attempts"] == [{**_attempt(), "topic_id": topic_id}]
    assert _snapshot(path) == before


def test_new_failed_attempt_does_not_replace_last_completed_assessment(scoped_store):
    store, topic_id, file_id = scoped_store
    completed = _attempt()
    _complete(store, topic_id, file_id, completed, _assessment())

    failed = _attempt(
        attempt_id="attempt-2",
        assessment_id="assessment-2",
    )
    _write(store, topic_id, file_id, failed)
    failed = {**failed, "status": "error", "finished_at": "2026-10-13T10:03:00+00:00"}
    failed["diagnostic"] = "Synthetic model error"
    state = _write(store, topic_id, file_id, failed)

    assert len(state["assessments"]) == 1
    expected = {**_assessment(), "topic_id": topic_id}
    assert (
        current_assessment(
            state,
            map_revision=MAP_REVISION,
            section_id="section-1",
            cv_id=CV_ID,
            cv_text_sha256=CV_HASH,
        )
        == expected
    )


def test_generating_attempt_cannot_publish_partial_assessment(scoped_store):
    store, topic_id, file_id = scoped_store
    path = _path(store, topic_id, file_id)

    _refused(
        CorruptData,
        "Only a completed prerequisite attempt can publish its matching assessment.",
        lambda: _write(store, topic_id, file_id, _attempt(), _assessment()),
        path,
    )
    assert not path.exists()


@pytest.mark.parametrize("status", ["completed", "error", "cancelled", "interrupted"])
def test_unseen_attempt_must_start_generating(scoped_store, status):
    store, topic_id, file_id = scoped_store
    attempt = _attempt(status=status, finished_at=FINISHED)
    assessment = _assessment() if status == "completed" else None

    _refused(
        Conflict,
        "A prerequisite attempt must be recorded as generating before it finishes.",
        lambda: _write(store, topic_id, file_id, attempt, assessment),
        _path(store, topic_id, file_id),
    )
    assert not _path(store, topic_id, file_id).exists()


def test_completed_attempt_without_its_result_cannot_be_saved(scoped_store):
    store, topic_id, file_id = scoped_store
    _write(store, topic_id, file_id, _attempt())

    _refused(
        CorruptData,
        "Only a completed prerequisite attempt can publish its matching assessment.",
        lambda: _write(store, topic_id, file_id, _attempt(status="completed", finished_at=FINISHED)),
        _path(store, topic_id, file_id),
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda assessment: assessment.update(attempt_id="attempt-other"),
        lambda assessment: assessment.update(finished_at="2026-10-13T10:09:00+00:00"),
        lambda assessment: assessment.update(cv_id="f" * 32),
        lambda assessment: assessment.update(cv_text_sha256="f" * 64),
        lambda assessment: assessment.update(source_sha256="f" * 64),
        lambda assessment: assessment.update(map_revision="f" * 64),
        lambda assessment: assessment.update(section_id="section-2"),
    ],
    ids=["attempt", "finish-time", "cv", "cv-text", "sources", "map", "section"],
)
def test_assessment_must_match_its_attempt_identity(scoped_store, change):
    store, topic_id, file_id = scoped_store
    _write(store, topic_id, file_id, _attempt())
    assessment = _assessment()
    change(assessment)

    _refused(
        CorruptData,
        "Prerequisite assessment identity does not match its attempt.",
        lambda: _write(store, topic_id, file_id, _attempt(status="completed", finished_at=FINISHED), assessment),
        _path(store, topic_id, file_id),
    )
    assert get_prerequisite_state(store, topic_id, file_id)["attempts"][0]["status"] == "generating"


def test_attempt_and_assessment_must_belong_to_the_written_topic(scoped_store):
    store, topic_id, file_id = scoped_store
    _refused(
        CorruptData,
        "Prerequisite attempt has invalid identity, status or provenance.",
        lambda: write_prerequisite_attempt(store, topic_id, file_id, _attempt()),
        _path(store, topic_id, file_id),
    )
    _write(store, topic_id, file_id, _attempt())
    _refused(
        CorruptData,
        "Prerequisite assessment identity or content is invalid.",
        lambda: write_prerequisite_attempt(
            store,
            topic_id,
            file_id,
            {**_attempt(status="completed", finished_at=FINISHED), "topic_id": topic_id},
            assessment=_assessment(),
        ),
        _path(store, topic_id, file_id),
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda assessment: assessment["requirements"][0].update(question="Tell me about programming."),
        lambda assessment: assessment["requirements"][0].update(source_labels=["S2"]),
        lambda assessment: assessment["requirements"][0].update(comfort="comfortable"),
        lambda assessment: assessment.update(cv_text="literal CV must not be stored"),
        lambda assessment: assessment.update(runtime_policy="policy text must not be stored"),
    ],
    ids=["question", "source-reference", "comfort", "full-cv", "policy"],
)
def test_invalid_or_prompt_bearing_assessment_cannot_be_published(scoped_store, change):
    store, topic_id, file_id = scoped_store
    attempt = _attempt()
    _write(store, topic_id, file_id, attempt)
    completed = {**attempt, "status": "completed", "finished_at": FINISHED}
    assessment = _assessment()
    change(assessment)
    path = _path(store, topic_id, file_id)
    before = _snapshot(path)

    with pytest.raises(CorruptData):
        _write(store, topic_id, file_id, completed, assessment)
    assert _snapshot(path) == before
    state = get_prerequisite_state(store, topic_id, file_id)
    assert state["assessments"] == []
    assert state["attempts"][0]["status"] == "generating"


def test_second_live_attempt_for_the_same_assessment_is_conflict(scoped_store):
    store, topic_id, file_id = scoped_store
    _write(store, topic_id, file_id, _attempt())

    _refused(
        Conflict,
        "This prerequisite assessment already has an active attempt.",
        lambda: _write(store, topic_id, file_id, _attempt(attempt_id="attempt-2")),
        _path(store, topic_id, file_id),
    )


def test_completed_assessment_identity_cannot_be_regenerated(scoped_store):
    store, topic_id, file_id = scoped_store
    _complete(store, topic_id, file_id)

    _refused(
        Conflict,
        "This prerequisite assessment is already complete and cannot be regenerated with the same ID.",
        lambda: _write(store, topic_id, file_id, _attempt(attempt_id="attempt-2")),
        _path(store, topic_id, file_id),
    )


def test_failed_assessment_identity_can_be_retried_by_a_new_attempt(scoped_store):
    store, topic_id, file_id = scoped_store
    _write(store, topic_id, file_id, _attempt())
    _write(store, topic_id, file_id, _attempt(status="error", finished_at=FINISHED))

    retry = _attempt(attempt_id="attempt-2")
    state = _complete(store, topic_id, file_id, attempt=retry, assessment=_assessment(attempt_id="attempt-2"))

    assert [(item["id"], item["status"]) for item in state["attempts"]] == [
        ("attempt-1", "error"),
        ("attempt-2", "completed"),
    ]


@pytest.mark.parametrize("terminal", ["completed", "error", "cancelled", "interrupted"])
@pytest.mark.parametrize("successor", ["generating", "error", "cancelled", "interrupted"])
def test_finished_attempt_is_immutable(scoped_store, terminal, successor):
    store, topic_id, file_id = scoped_store
    if terminal == "completed":
        _complete(store, topic_id, file_id)
    else:
        _write(store, topic_id, file_id, _attempt())
        _write(store, topic_id, file_id, _attempt(status=terminal, finished_at=FINISHED))
    changed = _attempt(status=successor, finished_at=None if successor == "generating" else "2026-10-13T10:05:00+00:00")

    _refused(
        Conflict,
        "A finished prerequisite attempt is immutable.",
        lambda: _write(store, topic_id, file_id, changed),
        _path(store, topic_id, file_id),
    )


def test_duplicate_attempt_id_with_different_content_is_conflict(scoped_store):
    store, topic_id, file_id = scoped_store
    original = _attempt()
    _write(store, topic_id, file_id, original)

    _refused(
        Conflict,
        "A finished prerequisite attempt is immutable.",
        lambda: _write(store, topic_id, file_id, {**original, "section_id": "different-section"}),
        _path(store, topic_id, file_id),
    )


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("started_at", "2026-10-13T10:00:01+00:00"),
        ("assessment_id", "assessment-2"),
        ("map_revision", "f" * 64),
        ("section_id", "section-2"),
        ("goal", "A different goal"),
        ("model", "another-local-model"),
        ("runtime_policy_sha256", "f" * 64),
        ("prompt_version", "another-prompt"),
        ("cv_id", "f" * 32),
        ("cv_text_sha256", "f" * 64),
        ("source_sha256", "f" * 64),
    ],
)
def test_finishing_attempt_preserves_original_request_metadata(scoped_store, field, replacement):
    store, topic_id, file_id = scoped_store
    generating = _attempt()
    _write(store, topic_id, file_id, generating)
    failed = {
        **generating,
        "status": "error",
        "finished_at": FINISHED,
        "diagnostic": "Synthetic failure",
    }
    if field in {"started_at", "assessment_id", "map_revision", "section_id"}:
        failed[field] = replacement
    else:
        failed["provenance"] = {**generating["provenance"], field: replacement}

    _refused(
        Conflict,
        "A prerequisite attempt cannot change its source identity.",
        lambda: _write(store, topic_id, file_id, failed),
        _path(store, topic_id, file_id),
    )


def test_current_assessment_requires_exact_scope_and_source_version(scoped_store):
    store, topic_id, file_id = scoped_store
    _complete(store, topic_id, file_id)
    state = get_prerequisite_state(store, topic_id, file_id)

    assert current_assessment(
        state,
        map_revision=MAP_REVISION,
        section_id="section-1",
        cv_id=CV_ID,
        cv_text_sha256=CV_HASH,
    ) == {**_assessment(), "topic_id": topic_id}
    for field in ("map_revision", "section_id", "cv_id", "cv_text_sha256"):
        selection = {
            "map_revision": MAP_REVISION,
            "section_id": "section-1",
            "cv_id": CV_ID,
            "cv_text_sha256": CV_HASH,
            field: "f" * (32 if field == "cv_id" else 64),
        }
        assert current_assessment(state, **selection) is None, field


def test_current_assessment_returns_the_newest_match_as_a_copy_without_mutating_state(scoped_store):
    store, topic_id, file_id = scoped_store
    _complete(store, topic_id, file_id)
    second = _attempt(attempt_id="attempt-2", assessment_id="assessment-2")
    state = _complete(
        store, topic_id, file_id, second, _assessment(attempt_id="attempt-2", assessment_id="assessment-2")
    )
    before = copy.deepcopy(state)
    selection = {"map_revision": MAP_REVISION, "section_id": "section-1", "cv_id": CV_ID, "cv_text_sha256": CV_HASH}

    current = current_assessment(state, **selection)
    current["overview"] = "mutated"

    assert state == before
    assert current_assessment(state, **selection)["assessment_id"] == "assessment-2"


def test_current_assessment_validates_the_supplied_state(scoped_store):
    store, topic_id, file_id = scoped_store
    state = _complete(store, topic_id, file_id)
    state["assessments"][0]["requirements"][0]["comfort"] = "comfortable"

    with pytest.raises(CorruptData) as raised:
        current_assessment(
            state, map_revision=MAP_REVISION, section_id="section-1", cv_id=CV_ID, cv_text_sha256=CV_HASH
        )
    assert raised.value.message == "Prerequisite requirement identity, question, evidence or pending answer is invalid."


def test_validation_returns_a_copy_without_mutating_input(scoped_store):
    store, topic_id, file_id = scoped_store
    state = _complete(store, topic_id, file_id)
    before = copy.deepcopy(state)

    checked = validate_prerequisite_state(state, topic_id=topic_id, file_id=file_id)
    checked["attempts"][0]["provenance"]["goal"] = "mutated"

    assert state == before


def test_zero_requirements_is_a_valid_completed_assessment(scoped_store):
    store, topic_id, file_id = scoped_store
    assessment = _assessment()
    assessment["requirements"] = []

    state = _complete(store, topic_id, file_id, assessment=assessment)

    assert state["assessments"][0]["requirements"] == []
    assert current_assessment(
        state,
        map_revision=MAP_REVISION,
        section_id="section-1",
        cv_id=CV_ID,
        cv_text_sha256=CV_HASH,
    ) == {**assessment, "topic_id": topic_id}


def test_interrupted_recovery_preserves_active_attempts(scoped_store):
    store, topic_id, file_id = scoped_store
    active = _attempt(attempt_id="active-attempt", assessment_id="assessment-active")
    abandoned = _attempt(attempt_id="abandoned-attempt", assessment_id="assessment-abandoned")
    active["topic_id"] = topic_id
    abandoned["topic_id"] = topic_id
    state = {
        "schema_version": 1,
        "topic_id": topic_id,
        "file_id": file_id,
        "attempts": [active, abandoned],
        "assessments": [],
    }
    write_json(store.topic(topic_id) / f"{file_id}.prerequisites.json", state)

    changed = recover_interrupted_attempts(
        store,
        topic_id,
        file_id,
        active_attempt_ids={"active-attempt"},
        finished_at="2026-10-13T11:00:00+00:00",
    )
    recovered = get_prerequisite_state(store, topic_id, file_id)

    assert changed is True
    assert recovered["attempts"] == [
        active,
        {**abandoned, "status": "interrupted", "finished_at": "2026-10-13T11:00:00+00:00", "diagnostic": INTERRUPTED},
    ]


def test_recovery_leaves_finished_attempts_and_results_untouched(scoped_store):
    store, topic_id, file_id = scoped_store
    _complete(store, topic_id, file_id)
    _write(store, topic_id, file_id, _attempt(attempt_id="attempt-2", assessment_id="assessment-2"))
    _write(
        store,
        topic_id,
        file_id,
        {
            **_attempt(attempt_id="attempt-2", assessment_id="assessment-2"),
            "status": "cancelled",
            "finished_at": FINISHED,
        },
    )
    _write(store, topic_id, file_id, _attempt(attempt_id="attempt-3", assessment_id="assessment-3"))
    before = get_prerequisite_state(store, topic_id, file_id)

    assert recover_interrupted_attempts(
        store, topic_id, file_id, active_attempt_ids=set(), finished_at="2026-10-13T11:00:00+00:00"
    )
    after = get_prerequisite_state(store, topic_id, file_id)

    assert after["assessments"] == before["assessments"]
    assert after["attempts"][:2] == before["attempts"][:2]
    assert after["attempts"][2]["status"] == "interrupted"


@pytest.mark.parametrize("seed", ["absent", "finished-only", "all-live"])
def test_recovery_without_orphans_reports_false_and_does_not_write(scoped_store, seed):
    store, topic_id, file_id = scoped_store
    active = set()
    if seed == "finished-only":
        _complete(store, topic_id, file_id)
    if seed == "all-live":
        _write(store, topic_id, file_id, _attempt())
        active = {"attempt-1"}
    path = _path(store, topic_id, file_id)
    before = _snapshot(path)

    changed = recover_interrupted_attempts(
        store, topic_id, file_id, active_attempt_ids=active, finished_at="2026-10-13T11:00:00+00:00"
    )

    assert changed is False
    assert _snapshot(path) == before


@pytest.mark.parametrize(
    ("active", "finished_at", "message"),
    [
        (["attempt-1"], "2026-10-13T11:00:00+00:00", "Active prerequisite attempt identities are malformed."),
        ({1}, "2026-10-13T11:00:00+00:00", "Active prerequisite attempt identities are malformed."),
        (set(), "2026-10-13T11:00:00", "Prerequisite timestamps must include a timezone."),
        (set(), "", "Prerequisite attempt timestamp is malformed."),
    ],
    ids=["list", "non-string", "naive-time", "empty-time"],
)
def test_recovery_refuses_malformed_inputs_without_writing(scoped_store, active, finished_at, message):
    store, topic_id, file_id = scoped_store
    _write(store, topic_id, file_id, _attempt())

    _refused(
        CorruptData,
        message,
        lambda: recover_interrupted_attempts(
            store, topic_id, file_id, active_attempt_ids=active, finished_at=finished_at
        ),
        _path(store, topic_id, file_id),
    )


def test_writes_wait_for_the_cross_process_file_lock(scoped_store):
    store, topic_id, file_id = scoped_store
    lock_path = store.topic(topic_id) / f".{file_id}.prerequisites.lock"
    finished = threading.Event()
    errors: list[BaseException] = []

    def write() -> None:
        try:
            _write(store, topic_id, file_id, _attempt())
        except BaseException as exc:  # noqa: BLE001 - surface worker failures to the test thread
            errors.append(exc)
        finally:
            finished.set()

    with open(lock_path, "a+b") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX)
        worker = threading.Thread(target=write)
        worker.start()
        assert not finished.wait(timeout=0.5)
        assert not _path(store, topic_id, file_id).exists()
        fcntl.flock(held.fileno(), fcntl.LOCK_UN)
    assert finished.wait(timeout=5)
    worker.join(timeout=5)

    assert errors == []
    assert [item["id"] for item in get_prerequisite_state(store, topic_id, file_id)["attempts"]] == ["attempt-1"]


@pytest.mark.parametrize("hash_field", ["source_sha256", "runtime_policy_sha256", "cv_text_sha256"])
def test_corrupt_state_requires_hash_values_to_be_strings(scoped_store, hash_field):
    store, topic_id, file_id = scoped_store
    _write(store, topic_id, file_id, _attempt())
    path = store.topic(topic_id) / f"{file_id}.prerequisites.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["attempts"][0]["provenance"][hash_field] = int("1" * 64)
    write_json(path, state)

    _refused(
        CorruptData,
        "Prerequisite attempt provenance is malformed.",
        lambda: get_prerequisite_state(store, topic_id, file_id),
        path,
    )


@pytest.mark.parametrize("record", ["attempts", "assessments"])
def test_corrupt_saved_section_id_is_reported_as_corrupt_data(scoped_store, record):
    store, topic_id, file_id = scoped_store
    _complete(store, topic_id, file_id)
    path = store.topic(topic_id) / f"{file_id}.prerequisites.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state[record][0]["section_id"] = "../escape"
    write_json(path, state)

    message = {
        "attempts": "Prerequisite attempt has invalid identity, status or provenance.",
        "assessments": "Prerequisite assessment identity or content is invalid.",
    }[record]
    _refused(CorruptData, message, lambda: get_prerequisite_state(store, topic_id, file_id), path)
