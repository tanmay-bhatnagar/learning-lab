"""Model-history projection and context attachment for saved chat sessions."""

from __future__ import annotations

import copy

import pytest

from lab.chat_session import history_messages, with_session_context


def test_history_projects_only_role_content_and_nonempty_thinking():
    session = {
        "messages": [
            {
                "id": "00000000-0000-4000-8000-000000000001",
                "role": "user",
                "content": "Question",
                "file_ids": ["paper"],
                "chat_operation": {"schema_version": 1, "status": "completed"},
            },
            {
                "id": "00000000-0000-4000-8000-000000000002",
                "role": "assistant",
                "content": "Answer",
                "thinking": "Reasoning",
                "model": "local",
                "operation_id": "00000000-0000-4000-8000-000000000003",
                "turn_id": "00000000-0000-4000-8000-000000000004",
                "retrieval": {"mode": "keyword", "citations": [{"chunk_id": "c"}]},
                "incomplete": True,
            },
            {"role": "assistant", "content": "No reasoning", "thinking": ""},
        ]
    }
    before = copy.deepcopy(session)

    history = history_messages(session)

    assert history == [
        {"role": "user", "content": "Question"},
        {"role": "assistant", "content": "Answer", "thinking": "Reasoning"},
        {"role": "assistant", "content": "No reasoning"},
    ]
    assert session == before


@pytest.mark.parametrize("session", [{}, {"messages": []}])
def test_history_of_an_empty_session_is_empty(session):
    assert history_messages(session) == []


def test_context_attachment_returns_a_new_session():
    session = {"messages": [{"role": "user", "content": "Q"}], "context": {"used": 1}}

    updated = with_session_context(session, {"used": 2})

    assert updated == {"messages": session["messages"], "context": {"used": 2}}
    assert session["context"] == {"used": 1}
