"""The shared test harness keeps every test offline and away from personal roots."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from lab.config import DEFAULT_LEARNING_ROOT, DEFAULT_PROFILE_ROOT, DEFAULT_RUNTIME_POLICY_PATH, DEFAULT_STATE_ROOT
from lab.config import load_config
from lab.models import OllamaGateway
from tests import conftest


def test_real_sync_and_async_http_are_refused_like_an_unreachable_service():
    with pytest.raises(httpx.ConnectError, match="disabled in tests"):
        httpx.get("http://localhost:11434/api/tags")

    async def fetch():
        async with httpx.AsyncClient() as client:
            await client.get("http://localhost:11434/api/tags")

    with pytest.raises(httpx.ConnectError, match="disabled in tests"):
        asyncio.run(fetch())


def test_mock_transports_still_work_under_the_network_guard():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    assert httpx.Client(transport=transport).get("http://test/").json() == {"ok": True}


def test_default_gateway_degrades_exactly_as_when_ollama_is_offline():
    result = asyncio.run(OllamaGateway().list_models())
    assert result["models"] == []
    assert "disabled in tests" in result["error"]


def test_default_config_never_points_at_personal_roots():
    config = load_config()
    personal = {DEFAULT_LEARNING_ROOT.resolve(), DEFAULT_PROFILE_ROOT.resolve(), DEFAULT_STATE_ROOT.resolve()}
    for root in (config.learning_root, config.profile_root, config.state_root, config.settings_path.parent):
        assert root.resolve() not in personal
        assert not root.resolve().is_relative_to(DEFAULT_LEARNING_ROOT.resolve())
    assert config.runtime_policy_path != DEFAULT_RUNTIME_POLICY_PATH.resolve()
    assert config.runtime_policy_path.read_text(encoding="utf-8") == "Synthetic test runtime policy."


@pytest.mark.parametrize("enabled", [None, "0", "1"])
def test_live_ollama_tests_run_only_when_explicitly_enabled(monkeypatch, enabled):
    if enabled is None:
        monkeypatch.delenv(conftest.LIVE_OLLAMA_ENV, raising=False)
    else:
        monkeypatch.setenv(conftest.LIVE_OLLAMA_ENV, enabled)

    class Item:
        def __init__(self, live):
            self.live = live
            self.markers = []

        def get_closest_marker(self, name):
            return SimpleNamespace(name=name) if self.live and name == "live_ollama" else None

        def add_marker(self, marker):
            self.markers.append(marker)

    live, offline = Item(True), Item(False)
    conftest.pytest_collection_modifyitems(None, [live, offline])

    assert offline.markers == []
    if enabled == "1":
        assert live.markers == []
    else:
        assert [marker.name for marker in live.markers] == ["skip"]
