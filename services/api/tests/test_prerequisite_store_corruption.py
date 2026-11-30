"""Saved prerequisite corruption is reported exactly and never repaired by a read or write."""

from __future__ import annotations

import copy
import hashlib
import json
import os

import pytest

from lab.errors import CorruptData
from lab.prerequisite_store import (
    get_prerequisite_state,
    recover_interrupted_attempts,
    write_prerequisite_attempt,
)
from tests.test_prerequisite_store import _assessment, _attempt, _complete, _write, scoped_store

ENVELOPE = "Saved prerequisites are unsupported or belong to a different topic or file."
DUPLICATE = "Saved prerequisites contain duplicate attempt or assessment identities."
LINK = "Saved prerequisite assessment does not match its completed attempt."
UNLINKED = "Completed prerequisite attempt has no exactly linked assessment."
ATTEMPT_SHAPE = "Prerequisite attempt is malformed or contains unsupported data."
ATTEMPT_IDENTITY = "Prerequisite attempt has invalid identity, status or provenance."
TIMESTAMP = "Prerequisite attempt timestamp is malformed."
TIMEZONE = "Prerequisite timestamps must include a timezone."
GENERATING_FINISHED = "Generating prerequisite attempts cannot have a finish time."
GENERATING_OUTPUT = "Generating prerequisite attempts cannot contain partial model output."
PROVENANCE = "Prerequisite attempt provenance is malformed."
ASSESSMENT_SHAPE = "Prerequisite assessment is malformed or contains unsupported data."
ASSESSMENT_CONTENT = "Prerequisite assessment identity or content is invalid."
SOURCES = "Prerequisite assessment has invalid source metadata."
REPEATED_REF = "Prerequisite assessment repeats a source reference."
REQUIREMENT_SHAPE = "Prerequisite requirement is malformed or contains unsupported data."
REQUIREMENT = "Prerequisite requirement identity, question, evidence or pending answer is invalid."
UNSTATED = "Unstated CV background cannot carry CV citations or a quote."
MENTIONED = "Mentioned CV background requires its validated CV quote."


@pytest.fixture
def saved(scoped_store):
    """A valid file holding one completed attempt with its assessment and one live generating attempt."""
    store, topic_id, file_id = scoped_store
    _complete(store, topic_id, file_id)
    _write(store, topic_id, file_id, _attempt(attempt_id="attempt-2", assessment_id="assessment-2"))
    path = store.file_path(topic_id, f"{file_id}.prerequisites.json")
    return store, topic_id, file_id, path, json.loads(path.read_text(encoding="utf-8"))


def _set(record: str, index: int, field: str, value: object):
    def change(state):
        state[record][index][field] = value

    return change


def _provenance(field: str, value: object):
    def change(state):
        state["attempts"][0]["provenance"][field] = value

    return change


def _requirement(field: str, value: object):
    def change(state):
        state["assessments"][0]["requirements"][0][field] = value

    return change


def _source(field: str, value: object):
    def change(state):
        state["assessments"][0]["sources"][0][field] = value

    return change


def _replace(value: object):
    def change(state):
        state.clear()
        state["__replace__"] = value

    return change


def _drop(record: str, index: int, field: str):
    def change(state):
        del state[record][index][field]

    return change


def _completed_requirement_index_one(state):
    state["assessments"][0]["requirements"][0]["requirement_id"] = (
        "req-" + hashlib.sha256(b"assessment-1:1").hexdigest()[:24]
    )


def _repeat_source_ref(state):
    state["assessments"][0]["sources"].append({"label": "S2", "unit_id": "unit-2", "source_refs": ["p1"], "pages": [2]})


def _duplicate_assessment(state):
    state["assessments"].append(copy.deepcopy(state["assessments"][0]))


def _drop_assessment(state):
    state["assessments"] = []


def _complete_second_without_result(state):
    state["attempts"][1].update(status="completed", finished_at="2026-10-13T10:02:00+00:00")


def _nine_requirements(state):
    state["assessments"][0]["requirements"] = state["assessments"][0]["requirements"] * 9


CASES = [
    ("not-an-object", _replace([]), ENVELOPE),
    ("extra-envelope-field", lambda s: s.update(extra=1), ENVELOPE),
    ("missing-assessments", lambda s: s.pop("assessments"), ENVELOPE),
    ("bool-schema-version", lambda s: s.update(schema_version=True), ENVELOPE),
    ("string-schema-version", lambda s: s.update(schema_version="1"), ENVELOPE),
    ("future-schema-version", lambda s: s.update(schema_version=2), ENVELOPE),
    ("other-topic", lambda s: s.update(topic_id="other-topic"), ENVELOPE),
    ("other-file", lambda s: s.update(file_id="other-file"), ENVELOPE),
    ("attempts-not-list", lambda s: s.update(attempts={}), ENVELOPE),
    ("attempt-not-object", lambda s: s["attempts"].__setitem__(0, "attempt"), ATTEMPT_SHAPE),
    ("attempt-extra-field", _set("attempts", 0, "partial_content", "x"), ATTEMPT_SHAPE),
    ("attempt-missing-field", _drop("attempts", 0, "diagnostic"), ATTEMPT_SHAPE),
    ("attempt-empty-id", _set("attempts", 0, "id", ""), ATTEMPT_IDENTITY),
    ("attempt-long-id", _set("attempts", 0, "id", "a" * 101), ATTEMPT_IDENTITY),
    ("attempt-numeric-assessment", _set("attempts", 0, "assessment_id", 5), ATTEMPT_IDENTITY),
    ("attempt-other-topic", _set("attempts", 0, "topic_id", "other-topic"), ATTEMPT_IDENTITY),
    ("attempt-other-file", _set("attempts", 0, "file_id", "other-file"), ATTEMPT_IDENTITY),
    ("attempt-uppercase-revision", _set("attempts", 0, "map_revision", "A" * 64), ATTEMPT_IDENTITY),
    ("attempt-traversal-section", _set("attempts", 0, "section_id", "../escape"), ATTEMPT_IDENTITY),
    ("attempt-uppercase-section", _set("attempts", 0, "section_id", "Section-1"), ATTEMPT_IDENTITY),
    ("attempt-numeric-section", _set("attempts", 0, "section_id", 1), ATTEMPT_IDENTITY),
    ("attempt-unknown-status", _set("attempts", 0, "status", "done"), ATTEMPT_IDENTITY),
    ("attempt-provenance-list", _set("attempts", 0, "provenance", []), ATTEMPT_IDENTITY),
    ("attempt-provenance-extra", _provenance("cv_text", "literal CV"), ATTEMPT_IDENTITY),
    ("attempt-numeric-diagnostic", _set("attempts", 0, "diagnostic", 5), ATTEMPT_IDENTITY),
    ("attempt-long-diagnostic", _set("attempts", 0, "diagnostic", "d" * 2001), ATTEMPT_IDENTITY),
    ("attempt-unparseable-start", _set("attempts", 0, "started_at", "yesterday"), TIMESTAMP),
    ("attempt-null-start", _set("attempts", 0, "started_at", None), TIMESTAMP),
    ("attempt-naive-start", _set("attempts", 0, "started_at", "2026-10-13T10:00:00"), TIMEZONE),
    ("completed-without-finish", _set("attempts", 0, "finished_at", None), TIMESTAMP),
    ("generating-with-finish", _set("attempts", 1, "finished_at", "2026-10-13T10:05:00+00:00"), GENERATING_FINISHED),
    ("generating-with-output", _set("attempts", 1, "diagnostic", "partial model output"), GENERATING_OUTPUT),
    ("empty-prompt-version", _provenance("prompt_version", ""), PROVENANCE),
    ("numeric-source-hash", _provenance("source_sha256", int("1" * 64)), PROVENANCE),
    ("short-policy-hash", _provenance("runtime_policy_sha256", "e" * 63), PROVENANCE),
    ("uppercase-cv-id", _provenance("cv_id", "C" * 32), PROVENANCE),
    ("null-goal", _provenance("goal", None), PROVENANCE),
    ("empty-model", _provenance("model", ""), PROVENANCE),
    ("assessment-extra-field", _set("assessments", 0, "cv_text", "literal CV"), ASSESSMENT_SHAPE),
    ("assessment-missing-field", _drop("assessments", 0, "sources"), ASSESSMENT_SHAPE),
    ("assessment-other-topic", _set("assessments", 0, "topic_id", "other-topic"), ASSESSMENT_CONTENT),
    ("assessment-empty-attempt", _set("assessments", 0, "attempt_id", ""), ASSESSMENT_CONTENT),
    ("assessment-bad-revision", _set("assessments", 0, "map_revision", "a" * 63), ASSESSMENT_CONTENT),
    ("assessment-traversal-section", _set("assessments", 0, "section_id", "../escape"), ASSESSMENT_CONTENT),
    ("assessment-bad-cv-id", _set("assessments", 0, "cv_id", "c" * 31), ASSESSMENT_CONTENT),
    ("assessment-blank-overview", _set("assessments", 0, "overview", " \n"), ASSESSMENT_CONTENT),
    ("assessment-long-overview", _set("assessments", 0, "overview", "o" * 1201), ASSESSMENT_CONTENT),
    ("assessment-nine-requirements", _nine_requirements, ASSESSMENT_CONTENT),
    ("assessment-no-sources", _set("assessments", 0, "sources", []), ASSESSMENT_CONTENT),
    ("assessment-naive-finish", _set("assessments", 0, "finished_at", "2026-10-13T10:01:00"), TIMEZONE),
    ("source-label-out-of-order", _source("label", "S2"), SOURCES),
    ("source-empty-unit", _source("unit_id", ""), SOURCES),
    ("source-no-refs", _source("source_refs", []), SOURCES),
    ("source-duplicate-ref", _source("source_refs", ["p1", "p1"]), SOURCES),
    ("source-zero-page", _source("pages", [0]), SOURCES),
    ("source-bool-page", _source("pages", [True]), SOURCES),
    ("source-extra-field", _source("text", "verbatim section text"), SOURCES),
    ("source-repeated-ref", _repeat_source_ref, REPEATED_REF),
    ("requirement-not-object", lambda s: s["assessments"][0]["requirements"].__setitem__(0, "x"), REQUIREMENT_SHAPE),
    ("requirement-extra-field", _requirement("notes", "learner note"), REQUIREMENT_SHAPE),
    ("requirement-wrong-position-id", _completed_requirement_index_one, REQUIREMENT),
    ("requirement-edited-question", _requirement("question", "Tell me about programming."), REQUIREMENT),
    ("requirement-answered", _requirement("comfort", "comfortable"), REQUIREMENT),
    ("requirement-status", _requirement("comfort_status", "answered"), REQUIREMENT),
    ("requirement-unknown-label", _requirement("source_labels", ["S2"]), REQUIREMENT),
    ("requirement-no-labels", _requirement("source_labels", []), REQUIREMENT),
    ("requirement-duplicate-labels", _requirement("source_labels", ["S1", "S1"]), REQUIREMENT),
    ("requirement-unknown-background", _requirement("cv_background", "implied"), REQUIREMENT),
    ("requirement-long-quote", _requirement("cv_quote", "q" * 1001), REQUIREMENT),
    ("requirement-blank-concept", _requirement("concept", " "), REQUIREMENT),
    ("requirement-long-reason", _requirement("reason", "r" * 801), REQUIREMENT),
    ("unstated-with-quote", _requirement("cv_quote", "invented quote"), UNSTATED),
    ("unstated-with-label", _requirement("cv_source_labels", ["CV1"]), UNSTATED),
    (
        "mentioned-without-quote",
        lambda s: s["assessments"][0]["requirements"][0].update(cv_background="mentioned", cv_source_labels=["CV1"]),
        MENTIONED,
    ),
    (
        "mentioned-without-label",
        lambda s: s["assessments"][0]["requirements"][0].update(cv_background="mentioned", cv_quote="Python"),
        MENTIONED,
    ),
    ("duplicate-attempt-id", _set("attempts", 1, "id", "attempt-1"), DUPLICATE),
    ("duplicate-assessment-id", _duplicate_assessment, DUPLICATE),
    ("result-linked-to-generating", _set("assessments", 0, "attempt_id", "attempt-2"), LINK),
    ("result-linked-to-missing", _set("assessments", 0, "attempt_id", "attempt-missing"), LINK),
    ("result-finish-mismatch", _set("assessments", 0, "finished_at", "2026-10-13T10:09:00+00:00"), LINK),
    ("result-cv-text-mismatch", _set("assessments", 0, "cv_text_sha256", "f" * 64), LINK),
    ("result-source-mismatch", _set("assessments", 0, "source_sha256", "f" * 64), LINK),
    ("result-attempt-cv-mismatch", _provenance("cv_id", "f" * 32), LINK),
    ("completed-without-result", _drop_assessment, UNLINKED),
    ("second-completed-without-result", _complete_second_without_result, UNLINKED),
]


def _snapshot(path):
    stat = os.stat(path)
    return path.read_bytes(), stat.st_ino, stat.st_mtime_ns


def _write_raw(path, state):
    value = state.get("__replace__", state) if isinstance(state, dict) else state
    path.write_text(json.dumps(value), encoding="utf-8")


def _assert_refused_without_rewrite(operation, path, message):
    before = _snapshot(path)
    with pytest.raises(CorruptData) as raised:
        operation()
    assert raised.value.message == message
    assert _snapshot(path) == before
    assert [item.name for item in path.parent.iterdir() if item.name.startswith(".write-")] == []


def test_fixture_state_is_valid_before_each_corruption(saved):
    store, topic_id, file_id, _path, state = saved
    assert get_prerequisite_state(store, topic_id, file_id) == state


@pytest.mark.parametrize(("change", "message"), [case[1:] for case in CASES], ids=[case[0] for case in CASES])
def test_corrupt_saved_state_is_reported_exactly_by_every_store_entry_point(saved, change, message):
    store, topic_id, file_id, path, state = saved
    change(state)
    _write_raw(path, state)
    new_attempt = {**_attempt(attempt_id="attempt-3", assessment_id="assessment-3"), "topic_id": topic_id}

    _assert_refused_without_rewrite(lambda: get_prerequisite_state(store, topic_id, file_id), path, message)
    _assert_refused_without_rewrite(
        lambda: write_prerequisite_attempt(store, topic_id, file_id, new_attempt), path, message
    )
    _assert_refused_without_rewrite(
        lambda: recover_interrupted_attempts(
            store, topic_id, file_id, active_attempt_ids=set(), finished_at="2026-10-13T11:00:00+00:00"
        ),
        path,
        message,
    )


@pytest.mark.parametrize("raw", [b"{unreadable", b"\xff\xfe", b""], ids=["truncated", "not-utf8", "empty"])
def test_unparseable_saved_state_names_the_file_and_is_left_for_restoration(saved, raw):
    store, topic_id, file_id, path, _state = saved
    path.write_bytes(raw)
    message = f"Invalid saved data in {file_id}.prerequisites.json; restore a backup before retrying."

    _assert_refused_without_rewrite(lambda: get_prerequisite_state(store, topic_id, file_id), path, message)
    _assert_refused_without_rewrite(
        lambda: write_prerequisite_attempt(
            store,
            topic_id,
            file_id,
            {**_attempt(attempt_id="attempt-3", assessment_id="assessment-3"), "topic_id": topic_id},
        ),
        path,
        message,
    )


def test_assessment_identity_must_match_the_requested_scope_even_when_internally_consistent(saved):
    store, topic_id, file_id, path, state = saved
    state["topic_id"] = "other-topic"
    for record in [*state["attempts"], *state["assessments"]]:
        record["topic_id"] = "other-topic"
    _write_raw(path, state)

    _assert_refused_without_rewrite(lambda: get_prerequisite_state(store, topic_id, file_id), path, ENVELOPE)


def test_valid_mentioned_background_round_trips(scoped_store):
    store, topic_id, file_id = scoped_store
    assessment = _assessment()
    assessment["requirements"][0].update(cv_background="mentioned", cv_source_labels=["CV1"], cv_quote="Python")

    state = _complete(store, topic_id, file_id, assessment=assessment)

    assert state["assessments"][0]["requirements"][0]["cv_quote"] == "Python"
    assert get_prerequisite_state(store, topic_id, file_id) == state
