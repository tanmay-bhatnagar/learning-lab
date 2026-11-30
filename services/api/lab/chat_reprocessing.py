"""Pure request planning and selected-history views for explicit answer versions."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from uuid import UUID

from lab.chat_operations import accept_operation
from lab.chat_paths import (
    active_messages,
    operation_message_id,
    prefix_before,
    session_revision,
    start_candidate,
    upgrade_session,
)
from lab.contracts import ChatOperation, Message, Session
from lab.errors import Conflict, CorruptData, InvalidInput


class ReprocessingReplay(Exception):
    """Signal an already accepted explicit action without dispatching another model call."""

    def __init__(self, operation: ChatOperation) -> None:
        super().__init__("This reprocessing request was already accepted.")
        self.operation = deepcopy(operation)


@dataclass(frozen=True, slots=True)
class ReprocessSpec:
    request_id: str
    target_message_id: str
    path_id: str
    session_revision: str
    question: str
    file_ids: tuple[str, ...]
    model: str
    think: bool | str | None
    context_limit: int
    extra_search: bool


@dataclass(frozen=True, slots=True)
class ReprocessPlan:
    history: tuple[Message, ...]


def require_selection(
    session: Session,
    path_id: str | None,
    session_revision_value: str | None,
) -> None:
    """Reject stale or incomplete selection tokens before a versioned mutation."""
    if path_id is None and session_revision_value is None and session.get("schema_version") != 2:
        return
    if path_id is None or session_revision_value is None:
        raise Conflict("Refresh the conversation before changing its selected answer version.")
    if session_revision(session) != session_revision_value:
        raise Conflict("The conversation changed. Refresh it before generating or selecting an answer version.")
    current = upgrade_session(session)
    if path_id != current["active_path_id"]:
        raise Conflict("The selected conversation continuation changed. Refresh it before continuing.")


def request_fingerprint(spec: ReprocessSpec) -> str:
    """Identify one explicit payload independently of its action/request UUID."""
    payload = asdict(spec)
    payload.pop("request_id")
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def prepare_reprocessing(session: Session, spec: ReprocessSpec) -> ReprocessPlan:
    """Resolve an eligible exact target without mutating or truncating the ledger."""
    for value in (spec.request_id, spec.target_message_id, spec.path_id):
        try:
            valid = str(UUID(value)) == value
        except (ValueError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise InvalidInput("Choose a valid saved question and answer version.")
    if not isinstance(spec.question, str) or not spec.question.strip():
        raise InvalidInput("The question for this answer version must not be blank.")
    require_selection(session, spec.path_id, spec.session_revision)
    return ReprocessPlan(tuple(prefix_before(session, spec.path_id, spec.target_message_id)))


def accept_reprocessing(
    session: Session,
    spec: ReprocessSpec,
    *,
    operation_id: str,
    turn_id: str,
) -> Session:
    """Accept a fresh physical question/operation on an inactive candidate path."""
    prepare_reprocessing(session, spec)
    accepted = accept_operation({"messages": []}, spec.question, list(spec.file_ids), operation_id, turn_id)
    question = accepted["messages"][-1]
    question = {
        **question,
        "id": operation_message_id(operation_id, "user"),
        "chat_operation": {
            **question["chat_operation"],
            "path_id": operation_id,
            "reprocessing": {
                "request_id": spec.request_id,
                "payload_sha256": request_fingerprint(spec),
                "origin_message_id": spec.target_message_id,
                "origin_path_id": spec.path_id,
                "candidate_path_id": operation_id,
            },
        },
    }
    return start_candidate(
        session,
        source_path_id=spec.path_id,
        target_message_id=spec.target_message_id,
        question_message=question,
        path_id=operation_id,
    )


def canonical_view(session: Session, *, include_versions: bool = True) -> dict[str, object]:
    """Project the selected continuation; never expose hidden message bodies as history."""
    if not include_versions and session.get("schema_version") != 2:
        return deepcopy(session)
    current = upgrade_session(session)
    messages = active_messages(current)
    view: dict[str, object] = {"messages": messages}
    if "context" in current:
        view["context"] = deepcopy(current["context"])
    if include_versions:
        view.update(
            session_revision=session_revision(session),
            active_path_id=current["active_path_id"],
            paths=deepcopy(current["paths"]),
            versions=_versions(current, messages),
        )
    return view


def _versions(session: Session, visible: list[Message]) -> list[dict[str, object]]:
    sources: dict[str, str] = {}
    primary_paths: dict[str, str] = {}
    paths = session["paths"]
    for path in paths:
        for message_id in path["message_ids"]:
            primary_paths.setdefault(message_id, path["id"])
        origin = path.get("origin")
        if origin is not None:
            parent = next(p for p in paths if p["id"] == origin["path_id"])
            cutoff = parent["message_ids"].index(origin["question_message_id"])
            replacement = path["message_ids"][cutoff]
            sources[replacement] = origin["question_message_id"]
            primary_paths[replacement] = path["id"]

    def family(message_id: str) -> str:
        seen: set[str] = set()
        while message_id in sources:
            if message_id in seen:
                raise CorruptData("Saved answer-version origins contain a cycle.")
            seen.add(message_id)
            message_id = sources[message_id]
        return message_id

    groups: dict[str, list[Message]] = {}
    for message in session["messages"]:
        if _is_question(message) and message["id"] in primary_paths:
            groups.setdefault(family(message["id"]), []).append(message)
    return [
        {
            "question_message_id": question["id"],
            "alternatives": [
                {
                    "message_id": candidate["id"],
                    "path_id": session["active_path_id"]
                    if candidate["id"] == question["id"]
                    else primary_paths[candidate["id"]],
                    "status": candidate.get("chat_operation", {}).get("status", "saved"),
                    "selected": candidate["id"] == question["id"],
                }
                for candidate in groups[family(question["id"])]
            ],
        }
        for question in visible
        if _is_question(question)
    ]


def _is_question(message: Message) -> bool:
    return message.get("role") == "user" and not ("summary_import" in message or "prerequisite_import" in message)
