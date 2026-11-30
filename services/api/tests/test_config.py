"""Configuration precedence and import side-effect tests."""

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from lab.config import (
    CODE_ROOT,
    DEFAULT_EMBEDDING_TOKENIZER_ROOT,
    DEFAULT_MAX_UPLOAD_BYTES,
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_SETTINGS_NAME,
    load_config,
)

API_ROOT = Path(__file__).resolve().parents[1]

IMPORT_PROBE = r"""
import importlib, json, os, pkgutil, sys, types

import lab

LAB = os.path.dirname(lab.__file__) + os.sep
reads = []


def caller():
    frame = sys._getframe(2)
    while frame and frame.f_code.co_filename.endswith(("os.py", "os>", "_collections_abc.py", "_collections_abc>")):
        frame = frame.f_back
    return frame.f_code.co_filename if frame else ""


class Recording(type(os.environ)):
    def __getitem__(self, key):
        if caller().startswith(LAB):
            reads.append(key)
        return super().__getitem__(key)

    def __contains__(self, key):
        if caller().startswith(LAB):
            reads.append(key)
        return super().__contains__(key)


environ = os.environ
os.environ = Recording(environ._data, environ.encodekey, environ.decodekey, environ.encodevalue, environ.decodevalue)
names = sorted(info.name for info in pkgutil.walk_packages(lab.__path__, "lab."))
apps = [
    name
    for name in names
    if not isinstance(getattr(importlib.import_module(name), "app", None), (type(None), types.ModuleType))
]
print(json.dumps({"modules": names, "reads": reads, "apps": apps}))
"""


def test_importing_every_lab_module_creates_no_app_and_reads_no_environment(monkeypatch):
    for name in ("LEARNING_LAB_ROOT", "OLLAMA_BASE_URL", "LEARNING_LAB_MAX_UPLOAD_BYTES"):
        monkeypatch.setenv(name, "set-but-must-not-be-read-at-import")
    env = {**os.environ, "PYTHONPATH": str(API_ROOT)}

    result = subprocess.run(
        [sys.executable, "-c", IMPORT_PROBE], cwd=API_ROOT, env=env, capture_output=True, text=True, timeout=120
    )

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout.splitlines()[-1])
    assert {"lab.asgi", "lab.config", "lab.web.app", "lab.storage", "lab.workflows.chat"} <= set(report["modules"])
    assert report["reads"] == []
    assert report["apps"] == []


def test_the_import_probe_detects_an_environment_read_inside_lab(tmp_path):
    package = tmp_path / "lab"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "reads.py").write_text('import os\nVALUE = os.environ.get("PROBE_CANARY")\nUSED = os.getenv("X")\n')
    (package / "builds.py").write_text("app = object()\n")
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}

    result = subprocess.run(
        [sys.executable, "-c", IMPORT_PROBE], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60
    )

    report = json.loads(result.stdout.splitlines()[-1])
    assert report == {"modules": ["lab.builds", "lab.reads"], "reads": ["PROBE_CANARY", "X"], "apps": ["lab.builds"]}


def test_defaults_derive_settings_from_the_state_root(monkeypatch, tmp_path):
    for name in ("LEARNING_LAB_STATE_ROOT", "LEARNING_LAB_SETTINGS", "LEARNING_LAB_POLICY_PATH"):
        monkeypatch.delenv(name, raising=False)

    config = load_config()

    assert config.state_root == CODE_ROOT / ".local"
    assert config.settings_path == CODE_ROOT / ".local" / DEFAULT_SETTINGS_NAME
    assert config.runtime_policy_path == (CODE_ROOT.parent / "AGENTS.md").resolve()
    assert config.max_upload_bytes == DEFAULT_MAX_UPLOAD_BYTES == 25 * 1024 * 1024
    assert config.ollama_base_url == DEFAULT_OLLAMA_BASE_URL
    assert config.docling_artifacts_path is None
    assert config.embedding_tokenizer_root == DEFAULT_EMBEDDING_TOKENIZER_ROOT


def test_state_root_moves_the_default_settings_but_an_explicit_settings_path_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("LEARNING_LAB_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.delenv("LEARNING_LAB_SETTINGS", raising=False)
    assert load_config().settings_path == tmp_path / "state" / "settings.json"

    monkeypatch.setenv("LEARNING_LAB_SETTINGS", str(tmp_path / "elsewhere.json"))
    assert load_config().settings_path == tmp_path / "elsewhere.json"
    assert load_config().state_root == tmp_path / "state"
    assert load_config(settings_path=tmp_path / "explicit.json").settings_path == tmp_path / "explicit.json"


def test_environment_values_apply_and_explicit_arguments_override_them(monkeypatch, tmp_path):
    monkeypatch.setenv("LEARNING_LAB_ROOT", str(tmp_path / "env-learning"))
    monkeypatch.setenv("LEARNING_LAB_MAX_UPLOAD_BYTES", "4096")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9999//")
    monkeypatch.setenv("DOCLING_ARTIFACTS_PATH", str(tmp_path / "env-docling"))
    monkeypatch.setenv("EMBEDDING_TOKENIZER_ROOT", str(tmp_path / "env-tokenizers"))
    monkeypatch.setenv("LEARNING_LAB_POLICY_PATH", str(tmp_path / "env-policy.md"))

    environmental = load_config()
    assert environmental.learning_root == tmp_path / "env-learning"
    assert environmental.max_upload_bytes == 4096
    assert environmental.ollama_base_url == "http://127.0.0.1:9999"
    assert environmental.docling_artifacts_path == (tmp_path / "env-docling").resolve()
    assert environmental.embedding_tokenizer_root == (tmp_path / "env-tokenizers").resolve()
    assert environmental.runtime_policy_path == (tmp_path / "env-policy.md").resolve()

    explicit = load_config(
        learning_root=tmp_path / "learning",
        max_upload_bytes=7,
        ollama_base_url="http://localhost:1/",
        docling_artifacts_path=None,
        embedding_tokenizer_root=tmp_path / "tokenizers",
        runtime_policy_path=tmp_path / "policy.md",
    )
    assert explicit.learning_root == tmp_path / "learning"
    assert explicit.max_upload_bytes == 7
    assert explicit.ollama_base_url == "http://localhost:1"
    assert explicit.docling_artifacts_path is None
    assert explicit.embedding_tokenizer_root == (tmp_path / "tokenizers").resolve()
    assert explicit.runtime_policy_path == (tmp_path / "policy.md").resolve()


@pytest.mark.parametrize("value", ["", "   ", "\t"])
def test_blank_optional_paths_fall_back_to_their_defaults(monkeypatch, value):
    monkeypatch.setenv("DOCLING_ARTIFACTS_PATH", value)
    monkeypatch.setenv("EMBEDDING_TOKENIZER_ROOT", value)

    config = load_config()

    assert config.docling_artifacts_path is None
    assert config.embedding_tokenizer_root == DEFAULT_EMBEDDING_TOKENIZER_ROOT
    assert load_config(embedding_tokenizer_root=None).embedding_tokenizer_root == DEFAULT_EMBEDDING_TOKENIZER_ROOT


def test_optional_paths_are_stripped_and_home_expanded(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DOCLING_ARTIFACTS_PATH", "  ~/artifacts  ")
    monkeypatch.setenv("LEARNING_LAB_PROFILE_ROOT", "~/Profile")

    config = load_config()

    assert config.docling_artifacts_path == (tmp_path / "artifacts").resolve()
    assert config.profile_root == (tmp_path / "Profile").resolve()


@pytest.mark.parametrize("value", ["", "25MB", "1.5", "ten"])
def test_an_unparseable_upload_limit_fails_configuration(monkeypatch, value):
    monkeypatch.setenv("LEARNING_LAB_MAX_UPLOAD_BYTES", value)

    with pytest.raises(ValueError):
        load_config()
    assert load_config(max_upload_bytes=10).max_upload_bytes == 10


def test_config_is_immutable(tmp_path):
    config = load_config(learning_root=tmp_path)

    with pytest.raises(dataclasses.FrozenInstanceError):
        config.max_upload_bytes = 1  # type: ignore[misc]


def test_create_app_explicit_args_override_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("LEARNING_LAB_ROOT", "/should/not/be/used")
    from lab.web.app import create_app

    root = tmp_path / "Learning"
    settings = tmp_path / "settings.json"
    app = create_app(root, settings, max_upload_bytes=12345)
    assert app.state.deps.store.root == root.resolve()
    assert app.state.deps.store.settings == settings.resolve()
    assert app.state.deps.config.max_upload_bytes == 12345


def test_profile_root_defaults_outside_topic_learning_root(monkeypatch):
    monkeypatch.delenv("LEARNING_LAB_ROOT", raising=False)
    monkeypatch.delenv("LEARNING_LAB_PROFILE_ROOT", raising=False)

    config = load_config()

    assert config.profile_root == CODE_ROOT.parent / "Profile"
    assert config.learning_root == CODE_ROOT.parent / "Learning"


def test_profile_root_accepts_explicit_and_environment_values(monkeypatch, tmp_path):
    explicit = tmp_path / "explicit-profile"
    environmental = tmp_path / "environment-profile"
    monkeypatch.setenv("LEARNING_LAB_PROFILE_ROOT", str(environmental))

    assert load_config().profile_root == environmental.resolve()
    assert load_config(profile_root=explicit).profile_root == explicit.resolve()


def test_create_app_injects_profile_root(tmp_path):
    from lab.web.app import create_app

    profile_root = tmp_path / "Profile"
    config = load_config(learning_root=tmp_path / "Learning", profile_root=profile_root)

    app = create_app(config=config)

    assert app.state.deps.config.profile_root == profile_root.resolve()
