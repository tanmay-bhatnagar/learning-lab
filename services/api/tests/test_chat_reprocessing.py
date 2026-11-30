"""Pure regeneration planning keeps persistence separate from model history."""

from copy import deepcopy
from uuid import uuid4

import pytest

from lab.chat_operations import publish_operation
from lab.chat_paths import select_path
from lab.chat_reprocessing import (
    ReprocessSpec,
    accept_reprocessing,
    canonical_view,
    prepare_reprocessing,
    request_fingerprint,
)
from lab.errors import Conflict, InvalidInput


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
