"""Configuration loading and path-safety utilities for Orca-Agent."""

from __future__ import annotations

import fnmatch
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_BLOCKED_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*id_ed25519*",
    "*id_rsa*",
)

DEFAULT_ENABLED_TOOLS = (
    "repo_map",
    "task_queue",
    "worktree_exec",
    "diff_summary",
    "delegate_local",
    "trace_log",
)

DEFAULT_COMMAND_PROFILES: dict[str, dict[str, Any]] = {
    "test": {"cmd": ["python3", "-m", "unittest", "discover", "-s", "tests", "-v"], "timeout_sec": 120},
    "lint": {"cmd": ["python3", "-m", "ruff", "check", "src", "tests"], "timeout_sec": 60},
    "syntax": {"cmd": ["python3", "-m", "compileall", "-q", "src", "tests"], "timeout_sec": 30},
    "budget": {"cmd": ["python3", "-m", "orca.cli", "budget"], "timeout_sec": 30},
}


@dataclass(slots=True)
class ToolboxConfig:
    project_name: str = "orca-agent"
    max_output_chars: int = 3000
    max_repo_map_entries: int = 120
    enabled_tools: list[str] = field(default_factory=lambda: list(DEFAULT_ENABLED_TOOLS))
    command_profiles: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {k: dict(v) for k, v in DEFAULT_COMMAND_PROFILES.items()}
    )
    blocked_path_patterns: list[str] = field(default_factory=lambda: list(DEFAULT_BLOCKED_PATTERNS))


def _load_yaml_or_json(path: Path) -> dict[str, Any]:
    """Load YAML (using PyYAML when installed) or JSON cleanly."""
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    try:
        import yaml  # type: ignore[import-untyped]

        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}
    except ImportError:
        return _parse_simple_yaml(text)


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """Minimal stdlib fallback parser for flat keys and string lists in Orca configs."""
    result: dict[str, Any] = {}
    current_list_key: str | None = None
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if indent == 0 and ":" in stripped:
            key, _, val = stripped.partition(":")
            key = key.strip()
            val = val.strip()
            if not val:
                result[key] = []
                current_list_key = key
            else:
                current_list_key = None
                if val.isdigit():
                    result[key] = int(val)
                else:
                    result[key] = val.strip('"').strip("'")
        elif current_list_key and stripped.startswith("- "):
            item = stripped[2:].strip().strip('"').strip("'")
            if isinstance(result.get(current_list_key), list):
                result[current_list_key].append(item)
    return result


def load_toolbox_config(workspace: Path, config_path: Path | None = None) -> ToolboxConfig:
    """Load workspace toolbox config with safe defaults."""
    cfg = ToolboxConfig(project_name=workspace.name)
    candidates = []
    if config_path is not None:
        candidates.append(config_path)
    env_cfg = os.environ.get("ORCA_TOOLBOX_CONFIG")
    if env_cfg:
        p = Path(env_cfg)
        candidates.append(p if p.is_absolute() else workspace / p)
    candidates.extend(
        [
            workspace / "config" / "toolbox.yaml",
            workspace / "config" / "toolbox.default.yaml",
        ]
    )

    chosen = next((p for p in candidates if p.is_file()), None)
    if chosen is None:
        return cfg

    raw = _load_yaml_or_json(chosen)
    if isinstance(raw.get("project_name"), str):
        cfg.project_name = raw["project_name"]
    if isinstance(raw.get("max_output_chars"), int):
        cfg.max_output_chars = max(500, min(raw["max_output_chars"], 20000))
    if isinstance(raw.get("max_repo_map_entries"), int):
        cfg.max_repo_map_entries = max(20, min(raw["max_repo_map_entries"], 500))
    if isinstance(raw.get("enabled_tools"), list) and raw["enabled_tools"]:
        cfg.enabled_tools = [str(t) for t in raw["enabled_tools"]]
    if isinstance(raw.get("command_profiles"), dict) and raw["command_profiles"]:
        cfg.command_profiles = {
            str(k): v for k, v in raw["command_profiles"].items() if isinstance(v, dict)
        }
    if isinstance(raw.get("blocked_path_patterns"), list) and raw["blocked_path_patterns"]:
        cfg.blocked_path_patterns = [str(p) for p in raw["blocked_path_patterns"]]
    return cfg


def is_blocked_path(rel_path: str, patterns: list[str] | tuple[str, ...] = DEFAULT_BLOCKED_PATTERNS) -> bool:
    """Return True if path matches any secret/sensitive file pattern."""
    name = Path(rel_path).name
    for pat in patterns:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_path, pat):
            return True
    return False


def resolve_safe_path(workspace: Path, user_path: str) -> Path:
    """Resolve a path strictly inside the workspace root; raise ValueError on traversal."""
    root = workspace.resolve()
    target = (root / user_path).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path escapes workspace root: {user_path}") from exc
    return target
