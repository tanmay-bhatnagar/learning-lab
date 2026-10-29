"""Chat and session HTTP routes."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter

from lab.contracts import Session
from lab.chat_recovery import recover_chat_session
from lab.chat_paths import select_path, upgrade_session
from lab.chat_reprocessing import ReprocessSpec, ReprocessingReplay, canonical_view, require_selection
from lab.errors import InvalidInput
from lab.query_traces import list_traces, trace_path
from lab.prerequisite_import import validated_prerequisite_imports
from lab.summary_import import validated_summary_imports
from lab.web.deps import AppDeps
from lab.web.locks import acquire_topic_lock, topic_lock
from lab.web.middleware import FinalizedStreamingResponse
from lab.web.schemas import ChatInput, PathSelectionInput, ReprocessInput
from lab.web.settings_store import load_settings
from lab.workflows.chat import admit_chat, build_chat_graphs, opt_in_evidence
from lab.workflows.chat_stream import build_optin_chat_stream_handle, build_ordinary_chat_stream_handle

logger = logging.getLogger(__name__)


def router(deps: AppDeps) -> APIRouter:
    chat_graphs = build_chat_graphs()
    routes = APIRouter()

    @routes.get("/api/topics/{topic}/messages")
    async def messages(topic: str, include_versions: bool = False):
        async with topic_lock(deps.locks, topic):
            session = recover_chat_session(deps.store, topic, "default", now=datetime.now(UTC).isoformat())
            validated_summary_imports(session, "default")
            validated_prerequisite_imports(session, "default")
            return canonical_view(session, include_versions=include_versions)

    @routes.get("/api/topics/{topic}/conversations/{conversation_id}/messages")
    async def conversation_messages(topic: str, conversation_id: str, include_versions: bool = False):
        async with topic_lock(deps.locks, topic):
            session = recover_chat_session(deps.store, topic, conversation_id, now=datetime.now(UTC).isoformat())
            validated_summary_imports(session, conversation_id)
            validated_prerequisite_imports(session, conversation_id)
            return canonical_view(session, include_versions=include_versions)

    @routes.post("/api/topics/{topic}/chat")
    async def chat(topic: str, body: ChatInput):
        return await stream_chat(topic, "default", body)

    @routes.post("/api/topics/{topic}/conversations/{conversation_id}/chat")
    async def conversation_chat(topic: str, conversation_id: str, body: ChatInput):
        return await stream_chat(topic, conversation_id, body)

    @routes.post("/api/topics/{topic}/reprocess")
    async def reprocess(topic: str, body: ReprocessInput):
        return await regenerate(topic, "default", body)

    @routes.post("/api/topics/{topic}/conversations/{conversation_id}/reprocess")
    async def conversation_reprocess(topic: str, conversation_id: str, body: ReprocessInput):
        return await regenerate(topic, conversation_id, body)

    async def regenerate(topic: str, conversation_id: str, body: ReprocessInput):
        spec = ReprocessSpec(
            request_id=body.request_id,
            target_message_id=body.target_message_id,
            path_id=body.path_id,
            session_revision=body.session_revision,
            question=body.question,
            file_ids=tuple(body.file_ids),
            model=body.model,
            think=body.think,
            context_limit=body.context_limit,
            extra_search=body.extra_search,
        )
        request = ChatInput(
            message=body.question,
            file_ids=body.file_ids,
            model=body.model,
            think=body.think,
            context_limit=body.context_limit,
            extra_search=body.extra_search,
            path_id=body.path_id,
            session_revision=body.session_revision,
        )
        return await stream_chat(topic, conversation_id, request, reprocessing=spec)

    @routes.put("/api/topics/{topic}/path")
    async def path_selection(topic: str, body: PathSelectionInput):
        return await change_path(topic, "default", body)

    @routes.put("/api/topics/{topic}/conversations/{conversation_id}/path")
    async def conversation_path_selection(topic: str, conversation_id: str, body: PathSelectionInput):
        return await change_path(topic, conversation_id, body)

    async def change_path(topic: str, conversation_id: str, body: PathSelectionInput):
        async with topic_lock(deps.locks, topic, reject_if_busy=True):
            session = recover_chat_session(deps.store, topic, conversation_id, now=datetime.now(UTC).isoformat())
            validated_summary_imports(session, conversation_id)
            validated_prerequisite_imports(session, conversation_id)
            current = upgrade_session(session)
            require_selection(session, current["active_path_id"], body.session_revision)
            selected = select_path(session, body.path_id)
            if body.path_id != current["active_path_id"]:
                selected.pop("context", None)
                deps.store.save_session(topic, selected, conversation_id)
                return canonical_view(selected)
            return canonical_view(session)

    @routes.get("/api/topics/{topic}/query-traces")
    async def query_traces(topic: str, conversation_id: str | None = None, limit: int = 100):
        if not 1 <= limit <= 1000:
            raise InvalidInput("limit must be between 1 and 1000.")
        deps.store.topic(topic)
        if conversation_id is not None:
            deps.store.conversation(topic, conversation_id)
        return {
            "traces": list_traces(trace_path(deps.store.topic(topic)), conversation_id=conversation_id, limit=limit)
        }

    async def stream_chat(
        topic: str, conversation_id: str, body: ChatInput, *, reprocessing: ReprocessSpec | None = None
    ):
        async def acquire_lease():
            return await acquire_topic_lock(deps.locks, topic, reject_if_busy=True)

        try:
            admitted = await admit_chat(
                store=deps.store,
                profile_store=deps.profile_store,
                model_backend=deps.model_backend,
                retriever=deps.retriever,
                embedder=deps.embedder(),
                runtime_policy_path=deps.config.runtime_policy_path,
                acquire_lease=acquire_lease,
                load_settings_fn=load_settings,
                topic_id=topic,
                conversation_id=conversation_id,
                message=body.message,
                file_ids=body.file_ids,
                model=body.model,
                think=body.think,
                context_limit=body.context_limit,
                extra_search=body.extra_search,
                admission_graph=chat_graphs.admission,
                reprocessing=reprocessing,
                path_id=body.path_id,
                session_revision_value=body.session_revision,
            )
        except ReprocessingReplay as replay:
            operation = replay.operation
            return {"already_accepted": True, "operation_id": operation["operation_id"], "status": operation["status"]}
        lease = admitted.lease

        def save(session: Session) -> None:
            if conversation_id == "default":
                deps.store.save_session(topic, session)
            else:
                deps.store.save_session(topic, session, conversation_id)

        register_run = deps.active_runs.register
        unregister_run = deps.active_runs.unregister
        release_lease = lease.release

        if not body.extra_search:
            handle = build_ordinary_chat_stream_handle(
                admitted=admitted,
                graphs=chat_graphs,
                model_backend=deps.model_backend,
                generation_lock=deps.model_generation_lock,
                save_session=save,
                requested_model=body.model,
                think=body.think,
                context_limit=body.context_limit,
                register_run=register_run,
                unregister_run=unregister_run,
                release_lease=release_lease,
            )
        else:
            handle = build_optin_chat_stream_handle(
                admitted=admitted,
                opt_in=opt_in_evidence(admitted),
                graphs=chat_graphs,
                store=deps.store,
                profile_store=deps.profile_store,
                model_backend=deps.model_backend,
                generation_lock=deps.model_generation_lock,
                retriever=deps.retriever,
                embedder=deps.embedder(),
                runtime_policy_path=deps.config.runtime_policy_path,
                save_session=save,
                requested_model=body.model,
                think=body.think,
                context_limit=body.context_limit,
                file_ids=body.file_ids,
                register_run=register_run,
                unregister_run=unregister_run,
                release_lease=release_lease,
            )

        try:
            return FinalizedStreamingResponse(
                handle.events(),
                on_close=handle.finish,
                media_type="application/x-ndjson",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
        except BaseException as construction_error:
            try:
                await handle.finish()
            except BaseException as cleanup_error:  # noqa: BLE001 - preserve original failure and report cleanup type
                logger.error(
                    "Chat response cleanup failed (%s after %s)",
                    type(cleanup_error).__name__,
                    type(construction_error).__name__,
                )
            raise

    return routes
