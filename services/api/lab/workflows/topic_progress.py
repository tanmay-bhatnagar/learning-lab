"""Request-scoped LangGraph execution for explicit topic progress drafts."""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from lab.contracts import CloseableAsyncStream, ModelGateway, StoreProtocol
from lab.errors import Conflict, InvalidInput, TooLarge
from lab.runtime_policy import load_runtime_policy
from lab.topic_progress import ProgressRecord, progress_context_json
from lab.topic_progress_draft import (
    MAX_DRAFT_RESPONSE_BYTES,
    PROGRESS_DRAFT_SCHEMA,
    build_progress_draft_messages,
    parse_progress_draft,
    select_path_range,
)
from lab.topic_progress_store import TopicProgressStore
from lab.workflows.runtime import invoke_graph

logger = logging.getLogger(__name__)

TOPIC_PROGRESS_RECURSION_LIMIT = 7


class TopicProgressState(TypedDict, total=False):
    progress: str


@dataclass(frozen=True, slots=True)
class TopicProgressDraftRequest:
    topic_id: str
    conversation_id: str
    expected_revision: int
    start_index: int
    end_index: int
    model: str
    context_limit: int
    think: bool | str | None
    path_id: str | None = None
    session_revision: str | None = None
    message_ids: list[str] | None = None


@dataclass
class TopicProgressDraftArtifacts:
    selected_messages: list[dict[str, str]] = field(default_factory=list)
    selected_path_id: str | None = None
    selected_session_revision: str | None = None
    selected_message_ids: list[str] = field(default_factory=list)
    progress: ProgressRecord | None = None
    runtime_policy: str | None = None
    prompt: list[dict[str, str]] = field(default_factory=list)
    prompt_context: dict[str, int | bool] = field(default_factory=dict)
    response: str = ""
    response_bytes: int = 0
    draft: str | None = None


@dataclass
class TopicProgressDraftContext:
    store: StoreProtocol
    progress_store: TopicProgressStore
    runtime_policy_path: Path
    model_backend: ModelGateway
    generation_lock: asyncio.Lock
    request: TopicProgressDraftRequest
    initial_progress: ProgressRecord
    artifacts: TopicProgressDraftArtifacts = field(default_factory=TopicProgressDraftArtifacts)


async def plan_range(
    _state: TopicProgressState,
    runtime: Runtime[TopicProgressDraftContext],
) -> TopicProgressState:
    ctx = runtime.context
    session = ctx.store.session(ctx.request.topic_id, ctx.request.conversation_id)
    selected = select_path_range(
        session,
        start_index=ctx.request.start_index,
        end_index=ctx.request.end_index,
        path_id=ctx.request.path_id,
        session_revision_value=ctx.request.session_revision,
        message_ids=ctx.request.message_ids,
    )
    ctx.artifacts.selected_messages = list(selected.messages)
    ctx.artifacts.selected_path_id = selected.path_id
    ctx.artifacts.selected_session_revision = selected.session_revision
    ctx.artifacts.selected_message_ids = list(selected.message_ids)
    return {}


async def preflight(
    _state: TopicProgressState,
    runtime: Runtime[TopicProgressDraftContext],
) -> TopicProgressState:
    ctx = runtime.context
    request = ctx.request
    progress = ctx.progress_store.read(request.topic_id)
    if progress["revision"] != request.expected_revision or progress != ctx.initial_progress:
        raise Conflict("Topic progress changed. Refresh it before requesting a draft.")
    session = ctx.store.session(request.topic_id, request.conversation_id)
    current_selection = select_path_range(
        session,
        start_index=request.start_index,
        end_index=request.end_index,
        path_id=request.path_id,
        session_revision_value=request.session_revision,
        message_ids=request.message_ids,
    )
    if (
        list(current_selection.messages) != ctx.artifacts.selected_messages
        or current_selection.path_id != ctx.artifacts.selected_path_id
        or current_selection.session_revision != ctx.artifacts.selected_session_revision
        or list(current_selection.message_ids) != ctx.artifacts.selected_message_ids
    ):
        raise Conflict("The selected conversation range changed. Refresh it before requesting a draft.")
    ctx.store.topic(request.topic_id)
    ctx.artifacts.progress = progress
    ctx.artifacts.runtime_policy = load_runtime_policy(ctx.runtime_policy_path)
    ctx.artifacts.prompt, ctx.artifacts.prompt_context = build_progress_draft_messages(
        active_topic=request.topic_id,
        selected_messages=ctx.artifacts.selected_messages,
        progress_json=progress_context_json(progress),
        runtime_policy=ctx.artifacts.runtime_policy,
        context_limit=request.context_limit,
    )
    return {}


async def generate(
    _state: TopicProgressState,
    runtime: Runtime[TopicProgressDraftContext],
) -> TopicProgressState:
    ctx = runtime.context
    art = ctx.artifacts
    if not art.prompt:
        raise RuntimeError("Topic progress draft prompt is missing after preflight.")
    stream: CloseableAsyncStream | None = None
    completed = False
    try:
        stream = ctx.model_backend.stream_chat(
            art.prompt,
            ctx.request.model,
            ctx.request.think,
            ctx.request.context_limit,
            context_metadata=art.prompt_context,
            generation_lock=ctx.generation_lock,
            response_schema=PROGRESS_DRAFT_SCHEMA,
        )
        async for event in stream:
            event_type = event.get("type")
            if event_type == "thinking":
                continue
            if event_type == "token":
                text = event.get("text")
                if not isinstance(text, str):
                    raise InvalidInput("The model returned malformed progress draft text.")
                try:
                    text_bytes = len(text.encode("utf-8"))
                except UnicodeEncodeError:
                    raise InvalidInput("The model returned malformed progress draft text.") from None
                if art.response_bytes + text_bytes > MAX_DRAFT_RESPONSE_BYTES:
                    raise TooLarge(
                        "The model response exceeded the progress draft limit. Retry with a smaller selection."
                    )
                art.response += text
                art.response_bytes += text_bytes
                continue
            if event_type == "error":
                raise InvalidInput("The model could not complete the progress draft. Retry generation.")
            if event_type == "done":
                completed = True
                break
            raise InvalidInput("The model returned an unsupported progress draft event.")
        if not completed:
            raise InvalidInput("The model stream ended before the progress draft was complete. Retry generation.")
    except asyncio.CancelledError:
        raise
    except (InvalidInput, TooLarge):
        raise
    except Exception as exc:  # noqa: BLE001 - provider exceptions are logged by type, never exposed to the client
        logger.error("Topic progress draft generation failed (%s)", type(exc).__name__)
        raise InvalidInput("The model could not complete the progress draft. Retry generation.") from None
    finally:
        if stream is not None:
            generation_failed = sys.exc_info()[0] is not None
            try:
                await stream.aclose()
            except asyncio.CancelledError:
                raise
            except BaseException as exc:  # noqa: BLE001 - close errors must not replace generation/cancellation result
                logger.error("Topic progress draft stream cleanup failed (%s)", type(exc).__name__)
                if not generation_failed:
                    raise InvalidInput(
                        "The progress draft stream could not be closed safely. Retry generation."
                    ) from None
    return {}


async def validate(
    _state: TopicProgressState,
    runtime: Runtime[TopicProgressDraftContext],
) -> TopicProgressState:
    runtime.context.artifacts.draft = parse_progress_draft(runtime.context.artifacts.response)
    return {}


def compile_topic_progress_graph() -> CompiledStateGraph[TopicProgressState, TopicProgressDraftContext, Any, Any]:
    """Compile the four-stage draft graph once for an application instance."""
    graph: StateGraph[TopicProgressState, TopicProgressDraftContext] = StateGraph(
        TopicProgressState,
        context_schema=TopicProgressDraftContext,
    )
    graph.add_node("plan_range", plan_range)
    graph.add_node("preflight", preflight)
    graph.add_node("generate", generate)
    graph.add_node("validate", validate)
    graph.add_edge(START, "plan_range")
    graph.add_edge("plan_range", "preflight")
    graph.add_edge("preflight", "generate")
    graph.add_edge("generate", "validate")
    graph.add_edge("validate", END)
    return graph.compile()


async def run_topic_progress_draft(
    graph: CompiledStateGraph[TopicProgressState, TopicProgressDraftContext, Any, Any],
    context: TopicProgressDraftContext,
) -> dict[str, object]:
    """Invoke the sole graph entrypoint and return the unsaved editor candidate."""
    await invoke_graph(graph, {}, context=context, recursion_limit=TOPIC_PROGRESS_RECURSION_LIMIT)
    progress = context.artifacts.progress
    draft = context.artifacts.draft
    if progress is None or draft is None:
        raise RuntimeError("Topic progress draft graph finished without validated output.")
    result = {
        "revision": progress["revision"],
        "progress": draft,
        "start_index": context.request.start_index,
        "end_index": context.request.end_index,
    }
    if context.artifacts.selected_path_id is not None:
        result.update(
            path_id=context.artifacts.selected_path_id,
            session_revision=context.artifacts.selected_session_revision,
            message_ids=context.artifacts.selected_message_ids,
        )
    return result
