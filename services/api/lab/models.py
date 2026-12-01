"""Async local Ollama adapter with explicit native tool transport; no model downloads."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import math
import re
from collections.abc import AsyncIterator

import httpx

from lab.contracts import CloseableAsyncStream
from lab.context import (
    DEFAULT_CONTEXT_LIMIT,
    estimate_messages,
    estimate_request,
    estimate_tokens,
    prepare_context,
    prepare_context_details,
    response_token_reserve,
)
from lab.errors import (
    EmbeddingUnavailable,
    ModelMetadataUnavailable,
    ModelNotInstalled,
    RemoteModelRejected,
)

_DEFAULT_OLLAMA_URL = "http://localhost:11434"
_MAX_NATIVE_RESPONSE_BYTES = 80 * 1024


def display_name(model: str, details: dict) -> str:
    family, _, tag = model.rsplit("/", 1)[-1].partition(":")
    title = {
        "qwen3.5": "Qwen 3.5",
        "qwen3": "Qwen 3",
        "gemma3": "Gemma 3",
        "deepseek-r1": "DeepSeek R1",
        "gpt-oss": "GPT-OSS",
    }.get(family.lower(), family.replace("-", " ").title())
    parameters = re.search(r"(\d+(?:\.\d+)?)b(?:-|$)", tag.lower())
    size = parameters.group(1) + "B" if parameters else details.get("parameter_size", "")
    quant = str(details.get("quantization_level", ""))
    bits = re.match(r"Q(\d+)", quant.upper())
    precision = f"{bits.group(1)}-bit" if bits else ("16-bit" if quant.upper() in {"F16", "BF16"} else quant)
    return " · ".join(str(part) for part in [title, size, precision] if part)


def context_capacity() -> int:
    """App-wide context ceiling; independent of model-advertised native context."""
    return DEFAULT_CONTEXT_LIMIT


class OllamaGateway:
    """Local Ollama HTTP adapter bound to one base URL."""

    def __init__(self, base_url: str = _DEFAULT_OLLAMA_URL) -> None:
        self._base_url = (base_url or _DEFAULT_OLLAMA_URL).rstrip("/")

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._base_url, trust_env=False, timeout=httpx.Timeout(300, connect=5))

    async def list_models(self) -> dict[str, object]:
        result: dict[str, object] = {"models": []}
        try:
            async with self._client() as client:
                tags = await self._tags(client)
                for tag in tags:
                    name = tag.get("model") or tag["name"]
                    if self._is_remote(name, tag):
                        continue
                    try:
                        info = await self._show(client, name)
                    except (httpx.HTTPError, ValueError) as exc:
                        result["error"] = f"Model metadata unavailable: {exc}"
                        continue
                    if self._is_remote(name, info):
                        continue
                    capabilities = info.get("capabilities")
                    if isinstance(capabilities, list) and capabilities and "completion" not in capabilities:
                        continue
                    details = {**tag.get("details", {}), **info.get("details", {})}
                    result["models"].append(
                        {
                            "id": name,
                            "name": tag.get("name", name),
                            "display_name": display_name(name, details),
                            "max_context_length": context_capacity(),
                            "size_bytes": tag.get("size", 0),
                            "quantization": details.get("quantization_level", ""),
                            "parameter_size": details.get("parameter_size", ""),
                            "thinking": self._thinking(name, info),
                            "vision": self._vision(info),
                            "tools": self._supports_tools(info),
                        }
                    )
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            result["error"] = f"Ollama unavailable: {exc}"
        return result

    async def supports_tools(self, model: str) -> bool:
        """Report native-tool support from the selected installed model's metadata."""
        try:
            async with self._client() as client:
                _, info = await self._resolve_local_model(client, model)
        except (httpx.HTTPError, ValueError, ModelMetadataUnavailable) as exc:
            raise ModelMetadataUnavailable("Model metadata unavailable; cannot verify native-tool support") from exc
        return self._supports_tools(info)

    async def embed_texts(
        self,
        texts: list[str],
        model: str,
        *,
        generation_lock: asyncio.Lock,
    ) -> list[list[float]]:
        if not isinstance(texts, list) or not texts or any(type(text) is not str for text in texts):
            raise ValueError("texts must be a non-empty list of strings")
        async with generation_lock:
            try:
                async with self._client() as client:
                    try:
                        await self._resolve_local_model(client, model)
                    except ModelNotInstalled as exc:
                        raise EmbeddingUnavailable(
                            f"Embedding model {model!r} is not installed locally; run `ollama pull {model}`"
                        ) from exc
                    except RemoteModelRejected as exc:
                        raise EmbeddingUnavailable(str(exc)) from exc
                    except ModelMetadataUnavailable as exc:
                        raise EmbeddingUnavailable(str(exc)) from exc
                    response = await client.post(
                        "/api/embed",
                        json={"model": model, "input": texts, "truncate": False, "keep_alive": 0},
                    )
                    if response.status_code >= 500:
                        response.raise_for_status()
                    if response.status_code >= 400:
                        try:
                            body = response.json()
                        except ValueError:
                            body = response.text
                        from lab.embedding_config import normalize_ollama_embed_error

                        raise ValueError(normalize_ollama_embed_error(model, response.status_code, body))
                    return self._validate_embeddings(texts, response.json())
            except httpx.HTTPError as exc:
                raise EmbeddingUnavailable(f"Embedding service unavailable ({type(exc).__name__}): {exc}") from exc

    async def stream_chat(
        self,
        messages: list[dict],
        model: str,
        think: bool | str | None = None,
        context_limit: int = DEFAULT_CONTEXT_LIMIT,
        context_metadata: dict | None = None,
        *,
        generation_lock: asyncio.Lock,
        response_schema: dict | None = None,
        tools: list[dict] | None = None,
    ) -> CloseableAsyncStream:
        try:
            if response_schema is not None and tools is not None:
                raise ValueError("Native tools cannot be combined with a structured response schema")
            if tools is not None and (
                not isinstance(tools, list) or not tools or any(not isinstance(tool, dict) for tool in tools)
            ):
                raise ValueError("Native tools must be a non-empty list of function definitions")
            native_exchange = tools is not None or any(
                message.get("tool_calls") or message.get("role") == "tool" for message in messages
            )
            schema_overhead = estimate_request([], tools) - estimate_messages([]) if tools is not None else 0
            protected_tool_indices = {
                index
                for index, message in enumerate(messages)
                if message.get("tool_calls") or message.get("role") == "tool"
            }
            if context_metadata is not None:
                reserve = response_token_reserve(context_limit)
                used = context_metadata.get("used", estimate_request(messages, tools))
                if native_exchange:
                    used = max(used, estimate_request(messages, tools))
                if used > context_limit - reserve:
                    raise ValueError("Prompt exceeds configured context limit")
                prompt = messages
                context = dict(context_metadata)
                if native_exchange:
                    context["used"] = used
                prediction = reserve
            elif native_exchange:
                prompt, context, prediction, _ = prepare_context_details(
                    messages,
                    context_limit,
                    protected_indices=protected_tool_indices,
                    overhead_tokens=schema_overhead,
                )
            else:
                prompt, context, prediction = prepare_context(messages, context_limit)
            async with generation_lock:
                async with self._client() as client:
                    tags = await self._tags(client)
                    tag = self._find_tag(tags, model)
                    if tag is None:
                        raise ModelNotInstalled("Requested model is not installed locally")
                    if self._is_remote(model, tag):
                        raise RemoteModelRejected("Remote/cloud models are not supported; select a local model")
                    try:
                        info = await self._show(client, model)
                    except (httpx.HTTPError, ValueError) as exc:
                        raise ModelMetadataUnavailable(
                            "Model metadata unavailable; cannot verify local inference"
                        ) from exc
                    if self._is_remote(model, info):
                        raise RemoteModelRejected("Remote/cloud models are not supported; select a local model")
                    capabilities = info.get("capabilities")
                    if native_exchange and not (isinstance(capabilities, list) and "tools" in capabilities):
                        raise ValueError("The selected local model does not support native tools")
                    if self._messages_have_images(prompt) and not self._vision(info):
                        raise ValueError(
                            "This model does not support vision; remove images or select a vision-capable model"
                        )
                    thinking = self._thinking(model, info)
                    if thinking["type"] == "toggle" and think is not None and type(think) is not bool:
                        raise ValueError("This model supports Thinking on/off, not low/medium/high effort levels")
                    if thinking["type"] == "levels" and think is not None and think not in thinking["levels"]:
                        raise ValueError("Select a supported reasoning effort: low, medium, or high")
                    payload = {
                        "model": model,
                        "messages": prompt,
                        "stream": True,
                        "keep_alive": 0,
                        "options": {"num_ctx": context_limit, "num_predict": prediction},
                    }
                    if response_schema is not None:
                        payload["format"] = response_schema
                        payload["options"]["temperature"] = 0
                    if tools is not None:
                        payload["tools"] = deepcopy(tools)
                        payload["options"]["temperature"] = 0
                    if tools is None and any(message.get("tool_calls") for message in prompt):
                        payload["options"]["temperature"] = 0
                    if thinking["type"] == "toggle" and type(think) is bool:
                        payload["think"] = think
                    elif thinking["type"] == "levels" and think in thinking["levels"]:
                        payload["think"] = think
                    generated = 0
                    response_model = model
                    async with client.stream("POST", "/api/chat", json=payload) as response:
                        response.raise_for_status()
                        async for line in response.aiter_lines():
                            if not line.strip():
                                continue
                            chunk = json.loads(line)
                            if not isinstance(chunk, dict):
                                raise ValueError("Invalid Ollama stream event")
                            if chunk.get("error"):
                                yield {"type": "error", "message": str(chunk["error"])}
                                return
                            if isinstance(chunk.get("model"), str) and chunk["model"]:
                                response_model = chunk["model"]
                            message = chunk.get("message") or {}
                            if not isinstance(message, dict):
                                raise ValueError("Invalid Ollama stream message")
                            if "role" in message and message["role"] != "assistant":
                                raise ValueError("Invalid Ollama stream message role")
                            for field, kind in [("thinking", "thinking"), ("content", "token")]:
                                text = message.get(field, "")
                                if not isinstance(text, str):
                                    raise ValueError("Invalid Ollama stream text")
                                if text:
                                    generated += estimate_tokens(text)
                                    if native_exchange and generated > _MAX_NATIVE_RESPONSE_BYTES:
                                        raise ValueError("Native tool response exceeded its byte limit")
                                    yield {"type": kind, "text": text}
                            calls = message.get("tool_calls")
                            if calls is not None:
                                if not isinstance(calls, list) or any(not isinstance(call, dict) for call in calls):
                                    raise ValueError("Invalid Ollama tool-call event")
                                if calls:
                                    generated += estimate_tokens(json.dumps(calls, ensure_ascii=False))
                                    if generated > _MAX_NATIVE_RESPONSE_BYTES:
                                        raise ValueError("Native tool response exceeded its byte limit")
                                    yield {"type": "tool_calls", "calls": deepcopy(calls)}
                            if chunk.get("done") is True:
                                if chunk.get("done_reason") == "length":
                                    yield {
                                        "type": "error",
                                        "message": "The model reached its response token budget. Partial output is saved. Try a smaller question or turn Thinking off if this model supports it.",
                                    }
                                    return
                                counts = [chunk.get("prompt_eval_count"), chunk.get("eval_count")]
                                actual = all(type(n) is int and n >= 0 for n in counts)
                                context = {
                                    **context,
                                    "used": sum(counts) if actual else context["used"] + generated,
                                    "estimated": not actual,
                                }
                                yield {"type": "done", "context": context, "model": response_model}
                                return
                        yield {"type": "error", "message": "Ollama stream ended before done"}
        except (
            httpx.HTTPError,
            ValueError,
            ModelNotInstalled,
            RemoteModelRejected,
            ModelMetadataUnavailable,
        ) as exc:
            yield {"type": "error", "message": f"Ollama chat failed: {exc}"}

    async def _resolve_local_model(self, client: httpx.AsyncClient, model: str) -> tuple[dict, dict]:
        tags = await self._tags(client)
        tag = self._find_tag(tags, model)
        if tag is None:
            raise ModelNotInstalled("Requested model is not installed locally")
        if self._is_remote(model, tag):
            raise RemoteModelRejected("Remote/cloud models are not supported; select a local model")
        try:
            info = await self._show(client, model)
        except (httpx.HTTPError, ValueError) as exc:
            raise ModelMetadataUnavailable("Model metadata unavailable; cannot verify local inference") from exc
        if self._is_remote(model, info):
            raise RemoteModelRejected("Remote/cloud models are not supported; select a local model")
        return tag, info

    async def _tags(self, client: httpx.AsyncClient) -> list[dict]:
        response = await client.get("/api/tags")
        response.raise_for_status()
        body = response.json()
        tags = body.get("models") if isinstance(body, dict) else None
        if not isinstance(tags, list) or any(not isinstance(tag, dict) for tag in tags):
            raise ValueError("Invalid Ollama model list")
        return tags

    async def _show(self, client: httpx.AsyncClient, model: str) -> dict:
        response = await client.post("/api/show", json={"model": model})
        response.raise_for_status()
        info = response.json()
        if not isinstance(info, dict):
            raise ValueError("Invalid Ollama model metadata")
        return info

    def _find_tag(self, tags: list[dict], model: str) -> dict | None:
        aliases = {model}
        if ":" not in model.rsplit("/", 1)[-1]:
            aliases.add(f"{model}:latest")
        return next((tag for tag in tags if (tag.get("model") or tag.get("name")) in aliases), None)

    def _thinking(self, model: str, info: dict) -> dict:
        if "thinking" not in info.get("capabilities", []):
            return {"type": "none"}
        name = model.rsplit("/", 1)[-1].split(":", 1)[0].lower()
        if name == "deepseek-r1":
            return {"type": "always"}
        if name == "gpt-oss":
            return {"type": "levels", "levels": ["low", "medium", "high"]}
        if name == "qwen3" and "thinking" in model.lower().split(":", 1)[-1]:
            return {"type": "always"}
        if name in {"qwen3", "qwen3.5", "deepseek-v3.1"}:
            return {"type": "toggle"}
        return {"type": "always"}

    def _is_remote(self, model: str, info: dict) -> bool:
        name = model.lower().rsplit("/", 1)[-1]
        return bool(
            info.get("remote_host") or info.get("remote_model") or name.endswith("-cloud") or name.endswith(":cloud")
        )

    def _vision(self, info: dict) -> bool:
        return "vision" in info.get("capabilities", [])

    def _supports_tools(self, info: dict) -> bool:
        capabilities = info.get("capabilities")
        return isinstance(capabilities, list) and "tools" in capabilities

    def _messages_have_images(self, messages: list[dict]) -> bool:
        return any(self._message_images(message) for message in messages)

    def _message_images(self, message: dict) -> list[str]:
        images = message.get("images")
        if not images:
            return []
        if not isinstance(images, list) or any(type(image) is not str or not image for image in images):
            raise ValueError("Message images must be a list of base64 strings")
        return images

    def _validate_embeddings(self, texts: list[str], body: object) -> list[list[float]]:
        if not isinstance(body, dict):
            raise ValueError("Invalid Ollama embed response")
        embeddings = body.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise ValueError("Invalid Ollama embed response")
        validated: list[list[float]] = []
        dimension = None
        for vector in embeddings:
            if not isinstance(vector, list) or not vector:
                raise ValueError("Invalid Ollama embed vector")
            if dimension is None:
                dimension = len(vector)
            elif len(vector) != dimension:
                raise ValueError("Invalid Ollama embed vector dimensions")
            numbers = []
            for value in vector:
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError("Invalid Ollama embed vector")
                numbers.append(float(value))
            validated.append(numbers)
        return validated
