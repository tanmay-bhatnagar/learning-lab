"""Ollama gateway failure contracts over MockTransport: malformed, rejected and interrupted responses."""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager

import httpx
import pytest

from lab.errors import EmbeddingUnavailable
from lab.models import OllamaGateway, display_name

CHAT_MODEL = "qwen3.5:4b-q8_0"
EMBED_MODEL = "nomic-embed-text"
DONE = b'{"done":true,"prompt_eval_count":3,"eval_count":1}\n'


@contextmanager
def ollama(handler):
    """Route every gateway client to `handler` and record the requested paths."""
    paths: list[str] = []

    async def recording(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        result = handler(request)
        return await result if asyncio.iscoroutine(result) else result

    def client(_self):
        return httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(recording))

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(OllamaGateway, "_client", client)
        yield paths


def installed(*names, show=None, chat=DONE, embed=None):
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": name} for name in names]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json=show if show is not None else {"capabilities": ["completion"]})
        if request.url.path == "/api/embed":
            if embed is not None:
                return embed(request)
            count = len(json.loads(request.content)["input"])
            return httpx.Response(200, json={"embeddings": [[0.5, 0.5]] * count})
        return httpx.Response(200, content=chat)

    return handle


async def collect_chat(gateway, messages=None, *, lock, model=CHAT_MODEL, **kwargs):
    return [
        event
        async for event in gateway.stream_chat(
            messages or [{"role": "user", "content": "Hi"}], model, generation_lock=lock, **kwargs
        )
    ]


def embed(gateway, texts, *, lock, model=EMBED_MODEL):
    return asyncio.run(gateway.embed_texts(texts, model, generation_lock=lock))


MALFORMED_TAG_BODIES = [
    pytest.param(b"{}", id="missing-models-key"),
    pytest.param(b"[]", id="list-body"),
    pytest.param(b'{"models": null}', id="null-models"),
    pytest.param(b'{"models": [1]}', id="non-object-entry"),
    pytest.param(b"<html>proxy</html>", id="not-json"),
]


def malformed_tags(body: bytes):
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, content=body)
        raise AssertionError(f"unexpected request {request.url.path}")

    return handle


@pytest.mark.parametrize("body", MALFORMED_TAG_BODIES)
def test_malformed_model_list_rejects_embedding_as_value_error(body):
    lock = asyncio.Lock()
    with ollama(malformed_tags(body)) as paths:
        with pytest.raises(ValueError) as raised:
            embed(OllamaGateway("http://test"), ["one"], lock=lock)
    assert not isinstance(raised.value, EmbeddingUnavailable)
    assert paths == ["/api/tags"]
    assert not lock.locked()


@pytest.mark.parametrize("body", MALFORMED_TAG_BODIES)
def test_malformed_model_list_becomes_one_visible_chat_error_event(body):
    lock = asyncio.Lock()
    with ollama(malformed_tags(body)) as paths:
        events = asyncio.run(collect_chat(OllamaGateway("http://test"), lock=lock))
    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert events[0]["message"].startswith("Ollama chat failed:")
    assert paths == ["/api/tags"]
    assert not lock.locked()


@pytest.mark.parametrize("body", MALFORMED_TAG_BODIES)
def test_malformed_model_list_is_reported_by_model_listing(body):
    with ollama(malformed_tags(body)):
        result = asyncio.run(OllamaGateway("http://test").list_models())
    assert result["models"] == []
    assert result["error"].startswith("Ollama unavailable:")


def test_listing_keeps_models_whose_metadata_loads_when_another_fails():
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "broken:1b"}, {"name": CHAT_MODEL}]})
        if json.loads(request.content)["model"] == "broken:1b":
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json={"capabilities": ["completion"]})

    with ollama(handle):
        result = asyncio.run(OllamaGateway("http://test").list_models())
    assert [model["id"] for model in result["models"]] == [CHAT_MODEL]
    assert result["error"].startswith("Model metadata unavailable")


def test_read_timeout_mid_stream_is_an_error_event_and_releases_the_lock():
    class Stalls(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"message":{"content":"partial"},"done":false}\n'
            raise httpx.ReadTimeout("model stalled")

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/chat":
            return httpx.Response(200, stream=Stalls())
        return installed(CHAT_MODEL)(request)

    lock = asyncio.Lock()
    with ollama(handle):
        events = asyncio.run(collect_chat(OllamaGateway("http://test"), lock=lock))
    assert events[0] == {"type": "token", "text": "partial"}
    assert events[-1]["type"] == "error"
    assert "model stalled" in events[-1]["message"]
    assert not any(event["type"] == "done" for event in events)
    assert not lock.locked()


@pytest.mark.parametrize(
    "line",
    [
        pytest.param(b'{"message":"text"}\n', id="message-not-object"),
        pytest.param(b'{"message":{"thinking":["x"]}}\n', id="thinking-not-text"),
        pytest.param(b"42\n", id="event-not-object"),
    ],
)
def test_malformed_stream_events_end_with_an_error_not_done(line):
    lock = asyncio.Lock()
    with ollama(installed(CHAT_MODEL, chat=line + DONE)):
        events = asyncio.run(collect_chat(OllamaGateway("http://test"), lock=lock))
    assert [event["type"] for event in events] == ["error"]
    assert events[0]["message"].startswith("Ollama chat failed: Invalid Ollama stream")


def test_done_reports_the_model_named_by_the_provider_stream():
    chat = b'{"model":"qwen3.5:4b-q8_0-resolved","message":{"content":"ok"}}\n' + DONE
    with ollama(installed(CHAT_MODEL, chat=chat)):
        events = asyncio.run(collect_chat(OllamaGateway("http://test"), lock=asyncio.Lock()))
    assert events[-1]["type"] == "done"
    assert events[-1]["model"] == "qwen3.5:4b-q8_0-resolved"


def test_route_budget_overflow_fails_before_contacting_ollama():
    with ollama(installed(CHAT_MODEL)) as paths:
        events = asyncio.run(
            collect_chat(
                OllamaGateway("http://test"),
                lock=asyncio.Lock(),
                context_limit=2048,
                context_metadata={"used": 2048, "limit": 2048, "estimated": True, "truncated_messages": 0},
            )
        )
    assert events == [{"type": "error", "message": "Ollama chat failed: Prompt exceeds configured context limit"}]
    assert paths == []


@pytest.mark.parametrize("images", ["aGk=", [""], [7]], ids=["not-a-list", "empty-string", "not-text"])
def test_invalid_message_images_never_reach_chat(images):
    vision = {"capabilities": ["completion", "vision"]}
    with ollama(installed(CHAT_MODEL, show=vision)) as paths:
        events = asyncio.run(
            collect_chat(
                OllamaGateway("http://test"),
                [{"role": "user", "content": "Describe", "images": images}],
                lock=asyncio.Lock(),
            )
        )
    assert events[-1]["type"] == "error"
    assert "Message images must be a list of base64 strings" in events[-1]["message"]
    assert "/api/chat" not in paths


@pytest.mark.parametrize("texts", [[], "one", [1], ["ok", None]], ids=["empty", "str", "int", "none-item"])
def test_invalid_embedding_inputs_fail_before_any_request_or_lock(texts):
    lock = asyncio.Lock()
    with ollama(installed(EMBED_MODEL)) as paths:
        with pytest.raises(ValueError, match="non-empty list of strings"):
            embed(OllamaGateway("http://test"), texts, lock=lock)
    assert paths == []


@pytest.mark.parametrize(
    "status,body,message",
    [
        (
            400,
            b"plain text refusal",
            "Ollama rejected the embedding request for 'nomic-embed-text': plain text refusal",
        ),
        (400, b'{"error":"bad input"}', "Ollama rejected the embedding request for 'nomic-embed-text': bad input"),
        (404, b'{"error":"missing"}', "Ollama embed failed (404): missing"),
    ],
)
def test_client_error_embed_responses_are_rejections_not_unavailability(status, body, message):
    def respond(_request):
        return httpx.Response(status, content=body)

    lock = asyncio.Lock()
    with ollama(installed(EMBED_MODEL, embed=respond)):
        with pytest.raises(ValueError) as raised:
            embed(OllamaGateway("http://test"), ["one"], lock=lock)
    assert str(raised.value) == message
    assert not isinstance(raised.value, EmbeddingUnavailable)
    assert not lock.locked()


def test_non_json_successful_embed_response_is_a_value_error():
    with ollama(installed(EMBED_MODEL, embed=lambda _request: httpx.Response(200, content=b"not json"))):
        with pytest.raises(ValueError):
            embed(OllamaGateway("http://test"), ["one"], lock=asyncio.Lock())


@pytest.mark.parametrize(
    "tag,show_status,show,reason",
    [
        ({"name": EMBED_MODEL}, 500, {}, "metadata unavailable"),
        ({"name": EMBED_MODEL, "remote_host": "https://ollama.com"}, 200, {}, "Remote/cloud"),
        ({"name": EMBED_MODEL}, 200, {"remote_model": "cloud-id"}, "Remote/cloud"),
    ],
    ids=["metadata-failure", "remote-tag", "remote-metadata"],
)
def test_unverifiable_or_remote_embedding_models_are_unavailable_without_embedding(tag, show_status, show, reason):
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [tag]})
        if request.url.path == "/api/show":
            return httpx.Response(show_status, json=show)
        raise AssertionError("embedding must not be requested")

    lock = asyncio.Lock()
    with ollama(handle) as paths:
        with pytest.raises(EmbeddingUnavailable, match=reason):
            embed(OllamaGateway("http://test"), ["one"], lock=lock)
    assert "/api/embed" not in paths
    assert not lock.locked()


@pytest.mark.parametrize(
    "model,details,expected",
    [
        ("qwen3.5:9b-q4_K_M", {"quantization_level": "Q4_K_M"}, "Qwen 3.5 · 9B · 4-bit"),
        ("library/gemma3:12b", {"quantization_level": "F16"}, "Gemma 3 · 12B · 16-bit"),
        ("deepseek-r1:14b", {"quantization_level": "BF16"}, "DeepSeek R1 · 14B · 16-bit"),
        ("my-model:latest", {"parameter_size": "7B", "quantization_level": "Q8_0"}, "My Model · 7B · 8-bit"),
        ("gpt-oss:20b", {"quantization_level": "MXFP4"}, "GPT-OSS · 20B · MXFP4"),
        ("plain", {}, "Plain"),
    ],
)
def test_display_names_are_stable_human_labels(model, details, expected):
    assert display_name(model, details) == expected
