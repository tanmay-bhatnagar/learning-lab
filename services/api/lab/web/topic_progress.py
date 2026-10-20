"""HTTP routes for reading and explicitly saving the topic progress note."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from lab.topic_progress import ProgressRecord
from lab.topic_progress_store import TopicProgressStore
from lab.web.deps import AppDeps
from lab.web.locks import topic_lock


class ProgressInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    expected_revision: int = Field(ge=0)
    progress: str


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

    return routes
