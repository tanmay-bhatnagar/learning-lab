"""Validate project agent configuration, skill discovery, local doc links, and code structure."""

import ast
import re
import sys
import tomllib
from pathlib import Path

import yaml

ROLES = frozenset({"research", "code", "design", "debug", "review", "usage"})
EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max", "ultra"})

LAB = "services/api/lab"
WEB = "apps/web/src"
FRAMEWORKS = frozenset({"fastapi", "starlette"})
HTTP_LAYER = (f"{LAB}/asgi.py", f"{LAB}/web/")
CONFIG_MODULE = f"{LAB}/config.py"
# Today's offenders; each refactor slice deletes the entries it resolves. Stale entries fail.
PENDING = {
    "framework-import": frozenset(),
    "environment-read": frozenset(),
    "silent-catch": frozenset(),
}
UNBOUND_CATCH = re.compile(r"\bcatch\s*\{\s*(\S)?(\S)?")


def framework_imports(source: str) -> list[int]:
    """Line numbers importing a web framework."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        if any(name.split(".", 1)[0] in FRAMEWORKS for name in names):
            lines.append(node.lineno)
    return sorted(lines)


def environment_reads(source: str) -> list[int]:
    """Line numbers reading process environment through `os` or an alias of it."""
    tree = ast.parse(source)
    modules = {"os"} | {
        alias.asname
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == "os" and alias.asname
    }
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in {"environ", "getenv", "environb", "getenvb"}:
            if isinstance(node.value, ast.Name) and node.value.id in modules:
                lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            if any(alias.name in {"environ", "getenv", "environb", "getenvb"} for alias in node.names):
                lines.append(node.lineno)
    return sorted(lines)


def silent_catches(source: str) -> list[int]:
    """Line numbers of TypeScript catches that discard the error without an opening comment."""
    return [
        source.count("\n", 0, match.start()) + 1
        for match in UNBOUND_CATCH.finditer(source)
        if (match.group(1) or "") + (match.group(2) or "") not in {"//", "/*"}
    ]


def imported_modules(node: ast.Import | ast.ImportFrom, package: str) -> list[str]:
    """Absolute module names an import may bind, resolving relative imports against `package`."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    parts = package.split(".")
    parts = parts[: len(parts) - node.level + 1] if node.level else []
    base = ".".join([*parts, *([node.module] if node.module else [])])
    return [base, *(f"{base}.{alias.name}" for alias in node.names)]


def workflows_import_lab_web(source: str, package: str = "lab.workflows") -> list[int]:
    """Line numbers where a module in `package` imports lab.web (including lazy and relative imports)."""
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any(
            name == "lab.web" or name.startswith("lab.web.") for name in imported_modules(node, package)
        ):
            lines.append(node.lineno)
    return sorted(lines)


def structure_errors(root: Path) -> list[str]:
    """Return layering violations and stale exemptions under `root`."""
    found: dict[str, dict[str, list[int]]] = {check: {} for check in PENDING}
    workflow_web_errors: list[str] = []
    workflows_root = (root / LAB / "workflows").resolve()
    for path in sorted((root / LAB).rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        source = path.read_text()
        package = ".".join(path.relative_to(root / LAB).parent.parts)
        package = f"lab.{package}" if package else "lab"
        if path.resolve().is_relative_to(workflows_root) and (web_lines := workflows_import_lab_web(source, package)):
            for lineno in web_lines:
                workflow_web_errors.append(f"{relative}:{lineno}: lab/workflows must not import lab.web")
        if not relative.startswith(HTTP_LAYER) and (lines := framework_imports(source)):
            found["framework-import"][relative] = lines
        if relative != CONFIG_MODULE and (lines := environment_reads(source)):
            found["environment-read"][relative] = lines
    for path in sorted((root / WEB).rglob("*.ts*")):
        relative = path.relative_to(root).as_posix()
        if lines := silent_catches(path.read_text()):
            found["silent-catch"][relative] = lines
    errors = []
    for check, files in found.items():
        for relative, lines in files.items():
            if relative not in PENDING[check]:
                errors.append(f"{relative}:{lines[0]}: {check} is not allowed here")
        for relative in sorted(PENDING[check] - files.keys()):
            errors.append(f"{relative}: stale {check} exemption; remove it from PENDING")
    errors.extend(workflow_web_errors)
    return errors


def validate(root: Path) -> list[str]:
    """Return wiring errors without modifying files or calling models."""
    errors = []
    configs = root / ".codex/agents"
    skills = root / ".agents/skills"
    if {p.stem for p in configs.glob("*.toml")} != ROLES:
        errors.append("Agent configs must define exactly the six project roles.")
    if {p.parent.name for p in skills.glob("*/SKILL.md")} != ROLES:
        errors.append("Skills must define exactly the six project procedures.")
    for role in sorted(ROLES):
        config_path = configs / f"{role}.toml"
        skill_path = skills / role / "SKILL.md"
        try:
            config = tomllib.loads(config_path.read_text())
            if config.get("name") != role:
                errors.append(f"{role}: agent name must match its filename")
            for key in ("description", "developer_instructions", "model"):
                if not isinstance(config.get(key), str) or not config[key].strip():
                    errors.append(f"{role}: missing {key}")
            if config.get("model_reasoning_effort") not in EFFORTS:
                errors.append(f"{role}: unsupported reasoning effort")
            if f".agents/skills/{role}/SKILL.md" not in config.get("developer_instructions", ""):
                errors.append(f"{role}: instructions do not route to its skill")
            if config.get("sandbox_mode") not in {"read-only", "workspace-write"}:
                errors.append(f"{role}: unexpected sandbox setting")
            if role in {"research", "design", "review"} and config.get("sandbox_mode") != "read-only":
                errors.append(f"{role}: expected read-only role")
            content = skill_path.read_text()
            match = re.match(r"\A---\n(.*?)\n---\n", content, re.DOTALL)
            if not match:
                errors.append(f"{role}: missing skill frontmatter")
                continue
            meta = yaml.safe_load(match.group(1))
            if not isinstance(meta, dict) or meta.get("name") != role:
                errors.append(f"{role}: skill name must match its directory")
                continue
            if not isinstance(meta.get("description"), str) or not meta["description"].strip():
                errors.append(f"{role}: missing skill description")
            if "model" in meta or "model_reasoning_effort" in meta:
                errors.append(f"{role}: model selection belongs in the agent config")
        except (OSError, ValueError, yaml.YAMLError) as exc:
            errors.append(f"{role}: {exc}")
    try:
        global_config = tomllib.loads((root / ".codex/config.toml").read_text())
        agents = global_config["agents"]
        if agents.get("enabled") is not True:
            errors.append("Project agents must be enabled.")
        limit = agents.get("max_concurrent_threads_per_session")
        if type(limit) is not int or limit < 1:
            errors.append("Agent concurrency must be a positive integer.")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append(f"Project config: {exc}")
    documents = [*skills.rglob("*.md")]
    documents += [root / "docs" / name for name in ("architecture.md", "engineering.md", "task-template.md")]
    for document in documents:
        try:
            content = document.read_text()
        except OSError as exc:
            errors.append(str(exc))
            continue
        for target in re.findall(r"\]\(([^)]+)\)", content):
            if "://" in target or target.startswith("#"):
                continue
            path = (document.parent / target.split("#", 1)[0]).resolve()
            if not path.is_relative_to(root.resolve()) or not path.exists():
                errors.append(f"{document.relative_to(root)}: broken local link {target}")
    return errors


def main() -> int:
    """Report wiring errors; success does not certify model access or agent behavior."""
    root = Path(__file__).resolve().parents[1]
    errors = validate(root) + structure_errors(root)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("PASS: six agent configs, skill metadata, routing, local doc links, and code structure")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
