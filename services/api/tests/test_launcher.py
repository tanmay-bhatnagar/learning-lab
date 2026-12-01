import importlib.util
from pathlib import Path
import socket

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("process_helpers", ROOT / "scripts/process_helpers.py")
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)


def test_occupied_port_uses_another_port_without_closing_existing_listener():
    with socket.socket() as existing:
        existing.bind(("127.0.0.1", 0))
        existing.listen()
        port = existing.getsockname()[1]
        alternate = helpers.available_port(port)
        assert alternate != port
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            connection, _ = existing.accept()
            connection.close()
        with socket.socket() as candidate:
            candidate.bind(("127.0.0.1", alternate))


class _Process:
    args = ["service"]

    def __init__(self, returncode=None):
        self.returncode = returncode

    def poll(self):
        return self.returncode


def test_wait_ready_reports_early_child_exit():
    process = _Process(returncode=7)
    with pytest.raises(RuntimeError, match="service exited during startup"):
        helpers.wait_ready("http://127.0.0.1/health", [process])


def test_wait_ready_returns_after_http_200(monkeypatch):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class Opener:
        def open(self, _url, timeout):
            assert timeout == 0.5
            return Response()

    monkeypatch.setattr(helpers.urllib.request, "build_opener", lambda *_args: Opener())
    helpers.wait_ready("http://127.0.0.1/health", [_Process()])


def test_wait_ready_times_out_without_sleeping(monkeypatch):
    now = iter([0.0, 0.0, 1.1])
    monkeypatch.setattr(helpers.time, "monotonic", lambda: next(now))
    monkeypatch.setattr(helpers.time, "sleep", lambda _seconds: None)

    class Opener:
        def open(self, _url, timeout):
            raise OSError("not ready")

    monkeypatch.setattr(helpers.urllib.request, "build_opener", lambda *_args: Opener())
    with pytest.raises(RuntimeError, match="Startup timed out"):
        helpers.wait_ready("http://127.0.0.1/health", [_Process()], timeout=1)
