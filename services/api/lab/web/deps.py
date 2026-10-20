"""Shared application dependencies for HTTP routers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lab.config import AppConfig
from lab.contracts import FileRecord, IndexedChunk, ModelGateway, StoreProtocol
from lab.models import OllamaGateway
from lab.storage import Store
from lab.profile_store import ProfileStore
from lab.workflows.runtime import ActiveRuns

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph

    from lab.workflows.topic_progress import TopicProgressDraftContext, TopicProgressState

ParserFn = Callable[[bytes, str], str]
StructuredParserFn = Callable[..., tuple[dict[str, object], list[IndexedChunk]]]
ProfileParserFn = Callable[[bytes, str, str], dict[str, object]]
RetrieverFn = Callable[..., Awaitable[dict[str, object]]]


@dataclass(frozen=True, slots=True)
class ActiveSummary:
    topic: str
    file_id: str
    revision: str
    section_id: str


@dataclass(frozen=True, slots=True)
class ActivePrerequisite:
    topic: str
    file_id: str
    revision: str
    section_id: str


@dataclass
class AppDeps:
    store: Store
    profile_store: ProfileStore
    profile_parser: ProfileParserFn
    config: AppConfig
    model_backend: ModelGateway
    model_generation_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    active_uploads: set[str] = field(default_factory=set)
    active_document_map_summaries: dict[str, ActiveSummary] = field(default_factory=dict)
    active_prerequisite_attempts: dict[str, ActivePrerequisite] = field(default_factory=dict)
    structured_parser: StructuredParserFn | None = None
    retriever: RetrieverFn | None = None
    parser_map: dict[str, ParserFn] | None = None
    active_runs: ActiveRuns = field(default_factory=ActiveRuns)
    topic_progress_draft_graph: CompiledStateGraph[TopicProgressState, TopicProgressDraftContext, Any, Any] | None = (
        None
    )

    def embedder(self) -> Callable[[list[str], str], Awaitable[list[list[float]]]]:
        backend = self.model_backend

        async def serialized(texts: list[str], model: str) -> list[list[float]]:
            return await backend.embed_texts(texts, model, generation_lock=self.model_generation_lock)

        return serialized
