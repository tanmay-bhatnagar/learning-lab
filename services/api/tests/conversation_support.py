"""Synthetic conversation builders shared by conversation persistence tests."""

from __future__ import annotations

import copy
import random
import uuid

from lab.chat_operations import accept_operation, publish_operation
from lab.chat_paths import session_revision
from lab.chat_reprocessing import ReprocessSpec, accept_reprocessing, canonical_view


def fixed_id(value: int) -> str:
    return str(uuid.UUID(int=value))


def random_id(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def legacy_session(turns: int = 2) -> dict[str, object]:
    messages: list[dict[str, object]] = []
    for index in range(turns):
        messages.append({"role": "user", "content": f"Question {index}", "file_ids": []})
        messages.append({"role": "assistant", "content": f"Answer {index}"})
    return {"messages": messages, "context": {"limit": 8192}}


def reprocess_spec(session: dict[str, object], target_index: int, **updates: object) -> ReprocessSpec:
    """Build a spec for the visible question at `target_index` using current selection tokens."""
    view = canonical_view(session)
    values: dict[str, object] = {
        "request_id": str(uuid.uuid4()),
        "target_message_id": view["messages"][target_index]["id"],
        "path_id": view["active_path_id"],
        "session_revision": view["session_revision"],
        "question": "Edited question",
        "file_ids": (),
        "model": "local-model",
        "think": None,
        "context_limit": 32768,
        "extra_search": False,
    }
    return ReprocessSpec(**{**values, **updates})


def regenerate(
    session: dict[str, object],
    target_index: int,
    answer: str,
    *,
    question: str = "Edited question",
    incomplete: bool = False,
) -> tuple[dict[str, object], str]:
    """Accept and publish one regeneration; return the session and its operation ID."""
    operation_id = str(uuid.uuid4())
    accepted = accept_reprocessing(
        session,
        reprocess_spec(session, target_index, question=question),
        operation_id=operation_id,
        turn_id=str(uuid.uuid4()),
    )
    assistant: dict[str, object] = {"role": "assistant", "content": answer}
    if incomplete:
        assistant["incomplete"] = True
    return publish_operation(accepted, assistant, operation_id), operation_id


def follow_up(session: dict[str, object], content: str, answer: str) -> dict[str, object]:
    """Accept and complete one ordinary turn on the selected continuation."""
    operation_id = str(uuid.uuid4())
    path_id = session.get("active_path_id") if session.get("schema_version") == 2 else None
    accepted = accept_operation(session, content, [], operation_id, str(uuid.uuid4()), path_id=path_id)
    return publish_operation(accepted, {"role": "assistant", "content": answer}, operation_id)


def interrupt(session: dict[str, object], operation_id: str) -> dict[str, object]:
    """Apply the pure part of restart recovery to one running operation without an assistant."""
    result = copy.deepcopy(session)
    for message in result["messages"]:
        marker = message.get("chat_operation")
        if isinstance(marker, dict) and marker.get("operation_id") == operation_id:
            marker["status"] = "interrupted"
    return result


def revision_token(session: dict[str, object]) -> str:
    return session_revision(session)
