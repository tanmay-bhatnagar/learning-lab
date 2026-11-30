import os

import httpx
import pytest

LIVE_OLLAMA_ENV = "LEARNING_LAB_LIVE_OLLAMA"
NETWORK_BLOCKED = "Real network access is disabled in tests; mark the test live_ollama to opt in."
INHERITED_ENVIRONMENT = (
    "LEARNING_LAB_SETTINGS",
    "LEARNING_LAB_MAX_UPLOAD_BYTES",
    "OLLAMA_BASE_URL",
    "DOCLING_ARTIFACTS_PATH",
    "EMBEDDING_TOKENIZER_ROOT",
)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        f"live_ollama: talks to a real local Ollama; skipped unless {LIVE_OLLAMA_ENV}=1",
    )


def pytest_collection_modifyitems(config, items):
    if os.environ.get(LIVE_OLLAMA_ENV) == "1":
        return
    skip = pytest.mark.skip(reason=f"live Ollama test; set {LIVE_OLLAMA_ENV}=1 to run it")
    for item in items:
        if item.get_closest_marker("live_ollama"):
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def isolated_runtime_policy(tmp_path_factory):
    """Keep API tests independent of the personal runtime-policy file and personal roots."""
    policy_path = tmp_path_factory.mktemp("runtime-policy") / "runtime-policy.md"
    policy_path.write_text("Synthetic test runtime policy.", encoding="utf-8")
    with pytest.MonkeyPatch.context() as isolated_env:
        isolated_env.setenv("LEARNING_LAB_POLICY_PATH", str(policy_path))
        isolated_env.setenv("LEARNING_LAB_PROFILE_ROOT", str(tmp_path_factory.mktemp("profile")))
        isolated_env.setenv("LEARNING_LAB_ROOT", str(tmp_path_factory.mktemp("learning") / "Learning"))
        isolated_env.setenv("LEARNING_LAB_STATE_ROOT", str(tmp_path_factory.mktemp("state")))
        for name in INHERITED_ENVIRONMENT:
            isolated_env.delenv(name, raising=False)
        yield


@pytest.fixture(autouse=True)
def no_real_network(request):
    """Refuse real HTTP so a test behaves like CI (Ollama unreachable) unless it opts in.

    Mock, ASGI and TestClient transports are unaffected; only httpx's real network transports refuse.
    """
    if request.node.get_closest_marker("live_ollama"):
        yield
        return

    def refuse(_transport, request):
        raise httpx.ConnectError(NETWORK_BLOCKED, request=request)

    async def refuse_async(_transport, request):
        raise httpx.ConnectError(NETWORK_BLOCKED, request=request)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(httpx.HTTPTransport, "handle_request", refuse)
        patched.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse_async)
        yield


@pytest.fixture
def parser_map_factory():
    def _factory(fn):
        return {"markitdown": fn, "anydoc": fn}

    return _factory
