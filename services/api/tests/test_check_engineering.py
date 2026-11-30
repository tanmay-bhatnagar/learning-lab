import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/check_engineering.py"
SPEC = importlib.util.spec_from_file_location("check_engineering", SCRIPT)
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)


def seed(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def no_pending(monkeypatch) -> None:
    monkeypatch.setattr(check, "PENDING", {name: frozenset() for name in check.PENDING})


def test_framework_imports_cover_every_import_form():
    source = "import fastapi\nfrom starlette.responses import Response\nimport fastapiish\nfrom .fastapi import x\n"
    assert check.framework_imports(source) == [1, 2]


def test_environment_reads_cover_attribute_call_and_import_forms():
    source = "import os\nos.environ['A']\nos.getenv('B')\nfrom os import environ\nos.path.join('a')\n"
    assert check.environment_reads(source) == [2, 3, 4]


def test_silent_catches_require_an_opening_comment():
    source = "try {} catch {\n  return 1;\n}\ntry {} catch {}\ntry {} catch {\n  // corrupt cache\n}\n"
    source += "try {} catch { /* keep status */ }\ntry {} catch (e) { throw e; }\np.catch(() => {});\n"
    assert check.silent_catches(source) == [1, 4]


def test_framework_import_outside_http_layer_fails(monkeypatch, tmp_path):
    no_pending(monkeypatch)
    root = seed(
        tmp_path,
        {
            f"{check.LAB}/web/app.py": "from fastapi import FastAPI\n",
            f"{check.LAB}/web/topics.py": "from fastapi import APIRouter\n",
            f"{check.LAB}/parsers.py": "import os\n\nfrom fastapi import HTTPException\n",
        },
    )
    assert check.structure_errors(root) == [f"{check.LAB}/parsers.py:3: framework-import is not allowed here"]


def test_environment_read_outside_config_module_fails(monkeypatch, tmp_path):
    no_pending(monkeypatch)
    root = seed(
        tmp_path,
        {
            check.CONFIG_MODULE: "import os\nROOT = os.environ.get('LEARNING_LAB_ROOT')\n",
            f"{check.LAB}/parsers.py": "import os\nROOT = os.environ.get('LEARNING_LAB_ROOT')\n",
        },
    )
    assert check.structure_errors(root) == [f"{check.LAB}/parsers.py:2: environment-read is not allowed here"]


def test_silent_catch_in_web_source_fails(monkeypatch, tmp_path):
    no_pending(monkeypatch)
    root = seed(tmp_path, {f"{check.WEB}/state/prefs.ts": "try {\n  load();\n} catch {\n  return {};\n}\n"})
    assert check.structure_errors(root) == [f"{check.WEB}/state/prefs.ts:3: silent-catch is not allowed here"]


def test_pending_exemption_allows_offender_and_fails_once_stale(monkeypatch, tmp_path):
    monkeypatch.setattr(
        check,
        "PENDING",
        {
            "framework-import": frozenset({f"{check.LAB}/parsers.py"}),
            "environment-read": frozenset({f"{check.LAB}/parsers.py"}),
            "silent-catch": frozenset(),
        },
    )
    root = seed(tmp_path, {f"{check.LAB}/parsers.py": "from fastapi import HTTPException\n"})
    assert check.structure_errors(root) == [
        f"{check.LAB}/parsers.py: stale environment-read exemption; remove it from PENDING"
    ]


def test_repository_structure_matches_pending_exemptions():
    assert check.structure_errors(SCRIPT.parents[1]) == []


def test_environment_reads_follow_aliases_of_os():
    source = (
        "import os as system\nsystem.environ['A']\nsystem.getenv('B')\nimport os.path\n"
        "from os import getenv as g\nos.environ.get('C')\nother.environ\n"
    )
    assert check.environment_reads(source) == [2, 3, 5, 6]


def test_workflow_web_imports_cover_absolute_relative_and_lazy_forms():
    source = (
        "from lab.web import deps\n"
        "import lab.web.chat\n"
        "from ..web import deps\n"
        "from .. import web\n"
        "from lab import web\n"
        "from lab import storage\n"
        "from ..storage import Store\n"
        "from . import chat\n"
        "import lab.webhooks\n"
        "def build():\n"
        "    from ..web.files import routes\n"
    )
    assert check.workflows_import_lab_web(source) == [1, 2, 3, 4, 5, 11]


def test_workflow_layering_resolves_relative_imports_by_package(monkeypatch, tmp_path):
    no_pending(monkeypatch)
    root = seed(
        tmp_path,
        {
            f"{check.LAB}/workflows/chat.py": "from ..web import deps\nfrom ..storage import Store\n",
            f"{check.LAB}/workflows/steps/plan.py": "from ...web.files import routes\nfrom ..chat import run\n",
            f"{check.LAB}/web/chat.py": "from ..workflows import chat\nfrom . import deps\n",
            f"{check.LAB}/storage.py": "from .web import deps\n",
        },
    )
    assert check.structure_errors(root) == [
        f"{check.LAB}/workflows/chat.py:1: lab/workflows must not import lab.web",
        f"{check.LAB}/workflows/steps/plan.py:1: lab/workflows must not import lab.web",
    ]


AGENT = """name = "{role}"
description = "Synthetic {role} role."
model = "synthetic-model"
model_reasoning_effort = "medium"
sandbox_mode = "{sandbox}"
developer_instructions = "Read .agents/skills/{role}/SKILL.md before work."
"""
SKILL = "---\nname: {role}\ndescription: Synthetic {role} procedure.\n---\n\n# {role}\n\nSee [docs](../../../docs/engineering.md#rules).\n"


def valid_agent_root(root: Path) -> Path:
    files = {
        ".codex/config.toml": "[agents]\nenabled = true\nmax_concurrent_threads_per_session = 3\n",
        "docs/architecture.md": "[Engineering](engineering.md) and [site](https://example.invalid/x) [top](#top)\n",
        "docs/engineering.md": "# Rules\n",
        "docs/task-template.md": "[Architecture](architecture.md#layers)\n",
    }
    for role in sorted(check.ROLES):
        sandbox = "read-only" if role in {"research", "design", "review"} else "workspace-write"
        files[f".codex/agents/{role}.toml"] = AGENT.format(role=role, sandbox=sandbox)
        files[f".agents/skills/{role}/SKILL.md"] = SKILL.format(role=role)
    return seed(root, files)


def test_validate_accepts_a_complete_synthetic_agent_root(tmp_path):
    assert check.validate(valid_agent_root(tmp_path)) == []


def edit(root: Path, relative: str, old: str, new: str) -> None:
    path = root / relative
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


@pytest.mark.parametrize(
    ("relative", "old", "new", "expected"),
    [
        (".codex/agents/code.toml", 'name = "code"', 'name = "coder"', "code: agent name must match its filename"),
        (".codex/agents/code.toml", 'model = "synthetic-model"', 'model = " "', "code: missing model"),
        (".codex/agents/code.toml", '"medium"', '"extreme"', "code: unsupported reasoning effort"),
        (
            ".codex/agents/code.toml",
            ".agents/skills/code/",
            ".agents/skills/debug/",
            "code: instructions do not route to its skill",
        ),
        (".codex/agents/code.toml", '"workspace-write"', '"danger-full-access"', "code: unexpected sandbox setting"),
        (".codex/agents/review.toml", '"read-only"', '"workspace-write"', "review: expected read-only role"),
        (".agents/skills/debug/SKILL.md", "---\nname", "--\nname", "debug: missing skill frontmatter"),
        (
            ".agents/skills/debug/SKILL.md",
            "name: debug",
            "name: debugging",
            "debug: skill name must match its directory",
        ),
        (
            ".agents/skills/debug/SKILL.md",
            "description: Synthetic debug procedure.",
            "description: ''",
            "debug: missing skill description",
        ),
        (
            ".agents/skills/debug/SKILL.md",
            "name: debug\n",
            "name: debug\nmodel: x\n",
            "debug: model selection belongs in the agent config",
        ),
        (".codex/config.toml", "enabled = true", "enabled = 1", "Project agents must be enabled."),
        (".codex/config.toml", "= 3", "= 0", "Agent concurrency must be a positive integer."),
        (".codex/config.toml", "= 3", "= true", "Agent concurrency must be a positive integer."),
        (
            "docs/architecture.md",
            "(engineering.md)",
            "(missing.md)",
            "docs/architecture.md: broken local link missing.md",
        ),
        (
            "docs/architecture.md",
            "(engineering.md)",
            "(../../outside.md)",
            "docs/architecture.md: broken local link ../../outside.md",
        ),
        (
            ".agents/skills/usage/SKILL.md",
            "engineering.md#rules",
            "gone.md#rules",
            ".agents/skills/usage/SKILL.md: broken local link ../../../docs/gone.md#rules",
        ),
    ],
)
def test_validate_reports_each_wiring_defect_exactly(tmp_path, relative, old, new, expected):
    root = valid_agent_root(tmp_path)
    edit(root, relative, old, new)
    assert check.validate(root) == [expected]


def test_validate_requires_exactly_the_six_roles_and_reports_unreadable_files(tmp_path):
    root = valid_agent_root(tmp_path)
    (root / ".codex/agents/usage.toml").unlink()
    (root / ".codex/agents/extra.toml").write_text(AGENT.format(role="extra", sandbox="read-only"))
    (root / ".codex/config.toml").write_text("[agents\n")

    errors = check.validate(root)

    assert errors[0] == "Agent configs must define exactly the six project roles."
    assert any(error.startswith("usage: [Errno 2]") for error in errors)
    assert any(error.startswith("Project config: ") for error in errors)
    assert len(errors) == 3


def test_main_passes_on_the_repository(capsys):
    assert check.main() == 0
    assert capsys.readouterr().out.startswith("PASS: six agent configs")
