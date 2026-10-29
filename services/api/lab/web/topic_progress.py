"""HTTP routes for reading and explicitly saving the topic progress note."""

from __future__ import annotations

import asyncio
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

from lab.topic_progress import ProgressRecord
from lab.topic_progress_store import TopicProgressStore
from lab.web.deps import AppDeps
from lab.web.locks import acquire_topic_lock, topic_lock
from lab.workflows.topic_progress import (
    TopicProgressDraftContext,
    TopicProgressDraftRequest,
    TopicProgressState,
    run_topic_progress_draft,
)


class ProgressInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    expected_revision: int = Field(ge=0)
    progress: str


class ProgressDraftInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    conversation_id: StrictStr = Field(min_length=1, max_length=80)
    expected_revision: StrictInt = Field(ge=0)
    start_index: StrictInt = Field(ge=0)
    end_index: StrictInt = Field(gt=0)
    model: StrictStr = Field(min_length=1, max_length=200)
    context_limit: StrictInt = Field(ge=1024, le=32768)
    think: bool | Literal["low", "medium", "high"] | None = None
    path_id: StrictStr | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    )
    session_revision: StrictStr | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    message_ids: list[StrictStr] | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("message_ids")
    @classmethod
    def validate_message_ids(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        try:
            if any(str(UUID(message_id)) != message_id for message_id in value):
                raise ValueError("Message identities must be canonical UUIDs.")
        except ValueError as exc:
            raise ValueError("Message identities must be canonical UUIDs.") from exc
        return value


def router(deps: AppDeps) -> APIRouter:
    routes = APIRouter()
    progress_store = TopicProgressStore(deps.store)

    @routes.get("/api/topics/{topic}/progress")
    def get_topic_progress(topic: str) -> ProgressRecord:
        return progress_store.read(topic)

    @routes.put("/api/topics/{topic}/progress")
    async def save_topic_progress(topic: str, body: ProgressInput) -> ProgressRecord:
        async with topic_lock(deps.locks, topic, reject_if_busy=True):
            return progress_store.save(
                topic,
                progress=body.progress,
                expected_revision=body.expected_revision,
            )

    @routes.post("/api/topics/{topic}/progress/draft")
    async def draft_topic_progress(topic: str, body: ProgressDraftInput, request: Request) -> dict[str, object]:
        graph = deps.topic_progress_draft_graph
        if graph is None:
            raise RuntimeError("Topic progress draft graph was not configured.")
        lease = await acquire_topic_lock(deps.locks, topic, reject_if_busy=True)
        try:
            progress = progress_store.read(topic)
            context = TopicProgressDraftContext(
                store=deps.store,
                progress_store=progress_store,
                runtime_policy_path=deps.config.runtime_policy_path,
                model_backend=deps.model_backend,
                generation_lock=deps.model_generation_lock,
                request=TopicProgressDraftRequest(
                    topic_id=topic,
                    conversation_id=body.conversation_id,
                    expected_revision=body.expected_revision,
                    start_index=body.start_index,
                    end_index=body.end_index,
                    model=body.model,
                    context_limit=body.context_limit,
                    think=body.think,
                    path_id=body.path_id,
                    session_revision=body.session_revision,
                    message_ids=list(body.message_ids) if body.message_ids is not None else None,
                ),
                initial_progress=progress,
            )
            return await _run_until_disconnect(graph, context, request)
        finally:
            lease.release()

    return routes


async def _run_until_disconnect(
    graph: CompiledStateGraph[TopicProgressState, TopicProgressDraftContext, Any, Any],
    context: TopicProgressDraftContext,
    request: Request,
) -> dict[str, object]:
    generation = asyncio.create_task(run_topic_progress_draft(graph, context))
    disconnect = asyncio.create_task(_wait_for_disconnect(request))
    try:
        done, _pending = await asyncio.wait({generation, disconnect}, return_when=asyncio.FIRST_COMPLETED)
        if generation in done:
            disconnect.cancel()
            await asyncio.gather(disconnect, return_exceptions=True)
            return generation.result()
        generation.cancel()
        await asyncio.gather(generation, return_exceptions=True)
        raise asyncio.CancelledError("client disconnected while generating a topic progress draft")
    finally:
        if not disconnect.done():
            disconnect.cancel()
        if not generation.done():
            generation.cancel()
        await asyncio.gather(disconnect, generation, return_exceptions=True)


async def _wait_for_disconnect(request: Request) -> None:
    while True:
        if await request.is_disconnected():
            return
        await asyncio.sleep(0.05)
