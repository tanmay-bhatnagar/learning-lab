"""Pure regeneration planning keeps persistence separate from model history."""

import re
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest

from lab.chat_operations import publish_operation
from lab.chat_paths import operation_message_id, select_path, upgrade_session
from lab.chat_reprocessing import (
    ReprocessingReplay,
    ReprocessSpec,
    accept_reprocessing,
    canonical_view,
    prepare_reprocessing,
    request_fingerprint,
    require_selection,
)
from lab.errors import Conflict, InvalidInput
from tests.conversation_support import follow_up, interrupt, regenerate


def legacy():
    return {
        "messages": [
            {"role": "user", "content": "First question", "file_ids": ["paper-a"]},
            {"role": "assistant", "content": "Old first answer", "thinking": "Old reasoning"},
            {"role": "user", "content": "Later question", "file_ids": []},
            {"role": "assistant", "content": "Later answer"},
        ]
    }


def spec(session, target_index=0, **updates):
    view = canonical_view(session)
    values = {
        "request_id": str(uuid4()),
        "target_message_id": view["messages"][target_index]["id"],
        "path_id": view["active_path_id"],
        "session_revision": view["session_revision"],
        "question": "Edited question",
        "file_ids": ("paper-b",),
        "model": "local-model",
        "think": False,
        "context_limit": 32768,
        "extra_search": False,
    }
    return ReprocessSpec(**{**values, **updates})


def test_legacy_canonical_view_has_stable_ids_without_mutating_or_upgrading_storage():
    session = legacy()
    before = deepcopy(session)
    first = canonical_view(session)
    second = canonical_view(session)
    assert session == before
    assert first == second
    assert len(first["messages"]) == 4
    assert first["messages"][0]["id"] == first["versions"][0]["question_message_id"]
    assert first["versions"][0]["alternatives"][0]["status"] == "saved"
    assert canonical_view(session, include_versions=False) == session


def test_regeneration_prefix_excludes_old_answer_thinking_and_downstream_without_truncating_ledger():
    session = legacy()
    before = deepcopy(session)
    plan = prepare_reprocessing(session, spec(session))
    assert list(plan.history) == []
    assert session == before
    later = prepare_reprocessing(session, spec(session, target_index=2))
    assert [m["content"] for m in later.history] == ["First question", "Old first answer"]
    assert len(session["messages"]) == 4


def test_stale_revision_or_non_question_target_is_rejected():
    session = legacy()
    with pytest.raises(Conflict):
        prepare_reprocessing(session, spec(session, session_revision="0" * 64))
    with pytest.raises(InvalidInput):
        prepare_reprocessing(session, spec(session, target_index=1))
    with pytest.raises(InvalidInput):
        prepare_reprocessing(session, spec(session, question="  "))


def test_explicit_acceptance_creates_candidate_once_and_complete_publication_selects_it():
    session = legacy()
    request = spec(session)
    operation_id, turn_id = str(uuid4()), str(uuid4())
    accepted = accept_reprocessing(session, request, operation_id=operation_id, turn_id=turn_id)
    pending = canonical_view(accepted)
    assert [m["content"] for m in pending["messages"]] == [m["content"] for m in session["messages"]]
    assert len(accepted["messages"]) == 5
    marker = accepted["messages"][-1]["chat_operation"]
    assert marker["reprocessing"]["request_id"] == request.request_id
    assert marker["reprocessing"]["payload_sha256"] == request_fingerprint(request)
    assert len(pending["versions"][0]["alternatives"]) == 2
    completed = publish_operation(accepted, {"role": "assistant", "content": "New answer"}, operation_id)
    selected = canonical_view(completed)
    assert [m["content"] for m in selected["messages"]] == ["Edited question", "New answer"]
    assert len(completed["messages"]) == 6
    assert len(selected["versions"][0]["alternatives"]) == 2
    assert sum(a["selected"] for a in selected["versions"][0]["alternatives"]) == 1


def test_selected_alternative_targets_the_active_continuation_after_nested_regeneration():
    def regenerate(session, target_index, answer):
        operation_id = str(uuid4())
        accepted = accept_reprocessing(
            session, spec(session, target_index=target_index), operation_id=operation_id, turn_id=str(uuid4())
        )
        return publish_operation(accepted, {"role": "assistant", "content": answer}, operation_id)

    first_edit = regenerate(legacy(), 0, "New first answer")
    original_path = canonical_view(first_edit)["paths"][0]["id"]
    nested = regenerate(select_path(first_edit, original_path), 2, "New later answer")

    view = canonical_view(nested)
    assert [m["content"] for m in view["messages"]] == [
        "First question",
        "Old first answer",
        "Edited question",
        "New later answer",
    ]
    for version in view["versions"]:
        selected = [alternative for alternative in version["alternatives"] if alternative["selected"]]
        assert len(selected) == 1
        assert selected[0]["path_id"] == view["active_path_id"]


def test_generated_context_is_not_a_regeneration_question():
    session = {"messages": [{"role": "user", "content": "Imported", "summary_import": {"import_id": "synthetic"}}]}
    view = canonical_view(session)
    assert view["versions"] == []
    with pytest.raises(InvalidInput):
        prepare_reprocessing(session, spec(session))


_FINGERPRINT_CHANGES = {
    "target_message_id": "00000000-0000-4000-8000-000000000099",
    "path_id": "00000000-0000-4000-8000-000000000098",
    "session_revision": "f" * 64,
    "question": "Edited question ",
    "file_ids": ("paper-b", "paper-c"),
    "model": "other-model",
    "think": True,
    "context_limit": 8192,
    "extra_search": True,
}


@pytest.mark.parametrize("field", sorted(_FINGERPRINT_CHANGES))
def test_fingerprint_binds_every_payload_field(field):
    base = spec(legacy())

    assert request_fingerprint(base) != request_fingerprint(replace(base, **{field: _FINGERPRINT_CHANGES[field]}))


def test_fingerprint_ignores_only_the_request_identity():
    base = spec(legacy())

    assert request_fingerprint(base) == request_fingerprint(replace(base, request_id=str(uuid4())))
    assert re.fullmatch(r"[0-9a-f]{64}", request_fingerprint(base))
    assert request_fingerprint(replace(base, think=None)) != request_fingerprint(replace(base, think=False))


def test_legacy_selection_tokens_are_optional_but_must_be_paired_and_current():
    session = legacy()
    view = canonical_view(session)

    require_selection(session, None, None)
    require_selection(session, view["active_path_id"], view["session_revision"])
    for path_id, revision in (
        (view["active_path_id"], None),
        (None, view["session_revision"]),
        (view["active_path_id"], "0" * 64),
        (str(uuid4()), view["session_revision"]),
    ):
        with pytest.raises(Conflict):
            require_selection(session, path_id, revision)


def test_versioned_selection_requires_both_current_tokens():
    session = accept_reprocessing(legacy(), spec(legacy()), operation_id=str(uuid4()), turn_id=str(uuid4()))
    view = canonical_view(session)
    candidate_path = session["paths"][-1]["id"]

    require_selection(session, view["active_path_id"], view["session_revision"])
    for path_id, revision in (
        (None, None),
        (view["active_path_id"], None),
        (None, view["session_revision"]),
        (candidate_path, view["session_revision"]),
        (view["active_path_id"], canonical_view(legacy())["session_revision"]),
    ):
        with pytest.raises(Conflict):
            require_selection(session, path_id, revision)


@pytest.mark.parametrize("field", ["request_id", "target_message_id", "path_id"])
@pytest.mark.parametrize(
    "value", ["not-a-uuid", "ABCDEF01-2345-4789-ABCD-EF0123456789", "abcdef0123454789abcdef0123456789", None, 7]
)
def test_planner_requires_canonical_uuid_identities(field, value):
    session = legacy()

    with pytest.raises(InvalidInput):
        prepare_reprocessing(session, replace(spec(session), **{field: value}))


def test_stale_revision_is_refused_before_target_eligibility():
    session = legacy()

    with pytest.raises(Conflict):
        prepare_reprocessing(session, spec(session, target_index=1, session_revision="0" * 64))


def test_unknown_target_or_another_paths_question_is_not_regenerated():
    first = regenerate(legacy(), 0, "New first answer")[0]
    hidden_question = canonical_view(first)["versions"][0]["alternatives"][0]["message_id"]

    with pytest.raises(InvalidInput):
        prepare_reprocessing(first, spec(first, target_message_id=hidden_question))
    with pytest.raises(InvalidInput):
        prepare_reprocessing(first, spec(first, target_message_id=str(uuid4())))


@pytest.mark.parametrize("marker", ["summary_import", "prerequisite_import"])
def test_generated_imports_on_a_versioned_path_are_not_regeneration_targets(marker):
    session = follow_up(regenerate(legacy(), 0, "New first answer")[0], "Next", "Next answer")
    imported = upgrade_session(session)
    record = {"id": str(uuid4()), "role": "user", "content": "Imported", marker: {"import_id": "synthetic"}}
    imported = {**imported, "messages": [*imported["messages"], record]}
    imported["paths"] = [
        {**path, "message_ids": [*path["message_ids"], record["id"]]}
        if path["id"] == imported["active_path_id"]
        else path
        for path in imported["paths"]
    ]
    view = canonical_view(imported)

    assert record["id"] not in {version["question_message_id"] for version in view["versions"]}
    with pytest.raises(InvalidInput):
        prepare_reprocessing(imported, spec(imported, target_message_id=record["id"]))


def test_accepted_candidate_records_exact_operation_and_request_identity():
    session = legacy()
    request = spec(session)
    operation_id, turn_id = str(uuid4()), str(uuid4())

    accepted = accept_reprocessing(session, request, operation_id=operation_id, turn_id=turn_id)

    question = accepted["messages"][-1]
    assert question == {
        "id": operation_message_id(operation_id, "user"),
        "role": "user",
        "content": "Edited question",
        "file_ids": ["paper-b"],
        "chat_operation": {
            "schema_version": 1,
            "operation_id": operation_id,
            "turn_id": turn_id,
            "status": "running",
            "path_id": operation_id,
            "reprocessing": {
                "request_id": request.request_id,
                "payload_sha256": request_fingerprint(request),
                "origin_message_id": request.target_message_id,
                "origin_path_id": request.path_id,
                "candidate_path_id": operation_id,
            },
        },
    }
    assert accepted["paths"][-1] == {
        "id": operation_id,
        "origin": {"path_id": request.path_id, "question_message_id": request.target_message_id},
        "message_ids": [question["id"]],
    }
    assert accepted["active_path_id"] == request.path_id
    assert accepted["revision"] == 1


def test_acceptance_refuses_stale_spec_without_returning_a_candidate():
    session = legacy()
    accepted = accept_reprocessing(session, spec(session), operation_id=str(uuid4()), turn_id=str(uuid4()))

    with pytest.raises(Conflict):
        accept_reprocessing(accepted, spec(session), operation_id=str(uuid4()), turn_id=str(uuid4()))


def test_versioned_view_without_versions_is_only_the_selected_continuation():
    published = regenerate(legacy(), 0, "New first answer")[0]

    plain = canonical_view(published, include_versions=False)
    full = canonical_view(published)

    assert set(plain) == {"messages"}
    assert plain["messages"] == full["messages"]
    assert [message["content"] for message in plain["messages"]] == ["Edited question", "New first answer"]
    assert set(full) >= {"messages", "session_revision", "active_path_id", "paths", "versions"}


def test_canonical_view_returns_copies_and_exposes_context_only_when_saved():
    session = legacy()
    session["context"] = {"used": 10, "limit": 8192}
    view = canonical_view(session)
    view["messages"][0]["content"] = "Changed copy"
    view["context"]["used"] = 99

    assert session["messages"][0]["content"] == "First question"
    assert session["context"]["used"] == 10
    assert "context" not in canonical_view(legacy())


def test_replay_signal_holds_an_independent_operation_copy():
    operation = {"operation_id": str(uuid4()), "status": "completed", "reprocessing": {"request_id": "r"}}

    replay = ReprocessingReplay(operation)
    operation["reprocessing"]["request_id"] = "changed"

    assert replay.operation["reprocessing"]["request_id"] == "r"


def test_regenerating_a_regenerated_question_adds_a_third_alternative_in_one_family():
    first, first_operation = regenerate(legacy(), 0, "Second answer", question="Second question")
    second, second_operation = regenerate(first, 0, "Third answer", question="Third question")

    view = canonical_view(second)
    assert [message["content"] for message in view["messages"]] == ["Third question", "Third answer"]
    assert len(view["versions"]) == 1
    alternatives = view["versions"][0]["alternatives"]
    assert [alternative["status"] for alternative in alternatives] == ["saved", "completed", "completed"]
    assert [alternative["selected"] for alternative in alternatives] == [False, False, True]
    assert alternatives[1]["path_id"] == first_operation
    assert alternatives[2]["path_id"] == second_operation == view["active_path_id"]
    nested = next(path for path in view["paths"] if path["id"] == second_operation)
    assert nested["origin"] == {
        "path_id": first_operation,
        "question_message_id": operation_message_id(first_operation, "user"),
    }


def test_regenerating_a_later_question_shares_the_prefix_records():
    published, operation_id = regenerate(legacy(), 2, "New later answer", question="Edited later")
    view = canonical_view(published)
    original = next(path for path in view["paths"] if path.get("origin") is None)
    candidate = next(path for path in view["paths"] if path["id"] == operation_id)

    assert candidate["message_ids"][:2] == original["message_ids"][:2]
    assert len(upgrade_session(published)["messages"]) == 6
    assert [message["content"] for message in view["messages"]] == [
        "First question",
        "Old first answer",
        "Edited later",
        "New later answer",
    ]
    assert [len(version["alternatives"]) for version in view["versions"]] == [1, 2]


def test_follow_up_after_selecting_an_old_version_appends_only_to_that_continuation():
    published, operation_id = regenerate(legacy(), 0, "New first answer")
    original_path = next(path["id"] for path in published["paths"] if path.get("origin") is None)
    candidate_before = next(path for path in published["paths"] if path["id"] == operation_id)

    continued = follow_up(select_path(published, original_path), "Old branch follow-up", "Old branch answer")

    assert next(path for path in continued["paths"] if path["id"] == operation_id) == candidate_before
    assert [message["content"] for message in canonical_view(continued)["messages"]][-2:] == [
        "Old branch follow-up",
        "Old branch answer",
    ]
    assert continued["active_path_id"] == original_path


@pytest.mark.parametrize("incomplete", [True, False])
def test_unfinished_regeneration_keeps_previous_selection_and_inspectable_status(incomplete):
    session = legacy()
    if incomplete:
        published, operation_id = regenerate(session, 0, "Partial", incomplete=True)
        status = "incomplete"
    else:
        operation_id = str(uuid4())
        published = interrupt(
            accept_reprocessing(session, spec(session), operation_id=operation_id, turn_id=str(uuid4())), operation_id
        )
        status = "interrupted"

    view = canonical_view(published)
    assert [message["content"] for message in view["messages"]] == [
        message["content"] for message in session["messages"]
    ]
    assert view["versions"][0]["alternatives"][-1] == {
        "message_id": operation_message_id(operation_id, "user"),
        "path_id": operation_id,
        "status": status,
        "selected": False,
    }
    inspected = canonical_view(select_path(published, operation_id))
    assert inspected["messages"][0]["content"] == "Edited question"
    assert inspected["versions"][0]["alternatives"][-1]["selected"] is True
