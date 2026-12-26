"""Token-efficient stdio MCP server (`orca-toolbox`) for Antigravity IDE and Goose.

Exposes only the enabled tools declared in `config/toolbox.yaml` (default: 6 tools, <500 schema tokens).
Strictly reserves stdout for JSON-RPC 2.0 frames; all diagnostics go to stderr.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from pathlib import Path
from typing import Any

from orca import __version__
from orca.config import ToolboxConfig, is_blocked_path, load_toolbox_config, resolve_safe_path
from orca.runner import dispatch_local_worker
from orca.task_queue import handle_task_queue_action
from orca.training.trace_collector import record_trace
from orca.worktree import get_diff_summary, run_worktree_profile

PROTOCOL_VERSION = "2024-11-05"

ALL_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "repo_map": {
        "name": "repo_map",
        "description": "Compact workspace file map respecting .gitignore and blocked secret patterns.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "depth": {"type": "integer", "default": 3},
                "glob": {"type": "string", "default": "*"},
            },
        },
    },
    "task_queue": {
        "name": "task_queue",
        "description": "List, read, create, move, or escalate tasks in ops/.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "read", "create", "move", "escalate"]},
                "task_id": {"type": "string"},
                "payload": {"type": "object"},
            },
            "required": ["action"],
        },
    },
    "worktree_exec": {
        "name": "worktree_exec",
        "description": "Run allowlisted check profile (test, lint, syntax, budget) with filtered output.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "cmd_profile": {"type": "string"},
            },
            "required": ["cmd_profile"],
        },
    },
    "diff_summary": {
        "name": "diff_summary",
        "description": "Compact git diff stat and truncated hunks for review.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "branch": {"type": "string"},
                "base": {"type": "string", "default": "HEAD"},
            },
        },
    },
    "delegate_local": {
        "name": "delegate_local",
        "description": "Dispatch a task card to local Qwen coder or Gemma verifier via LiteLLM.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "role": {"type": "string", "enum": ["coder", "verifier", "specialist"]},
                "task_id": {"type": "string"},
                "skills": {"type": "array", "items": {"type": "string"}},
                "dry_run": {"type": "boolean", "default": False},
            },
            "required": ["role", "task_id"],
        },
    },
    "trace_log": {
        "name": "trace_log",
        "description": "Log a sanitized task trajectory into traces/ for Trace2Skill or MLX LoRA.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "outcome": {"type": "string", "enum": ["approved", "failed", "escalated"]},
                "notes": {"type": "string"},
                "skill": {"type": "string"},
            },
            "required": ["task_id", "outcome"],
        },
    },
}

_SKIP_DIRS = {".git", ".worktrees", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache"}


def build_repo_map(
    workspace: Path,
    rel_root: str = ".",
    depth: int = 3,
    pattern: str = "*",
    config: ToolboxConfig | None = None,
) -> dict[str, Any]:
    cfg = config or load_toolbox_config(workspace)
    root_resolved = workspace.resolve()
    start = resolve_safe_path(workspace, rel_root)
    entries: list[str] = []
    truncated = False

    def _walk(cur: Path, cur_depth: int) -> None:
        nonlocal truncated
        if cur_depth > depth or truncated:
            return
        try:
            children = sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name))
        except OSError:
            return
        for child in children:
            if child.name in _SKIP_DIRS:
                continue
            if child.is_symlink():
                try:
                    child.resolve().relative_to(root_resolved)
                except (OSError, ValueError):
                    continue
            rel = str(child.relative_to(root_resolved))
            if is_blocked_path(rel, cfg.blocked_path_patterns):
                continue
            if child.is_dir():
                entries.append(f"{rel}/")
                if len(entries) >= cfg.max_repo_map_entries:
                    truncated = True
                    return
                _walk(child, cur_depth + 1)
            elif fnmatch.fnmatch(child.name, pattern) or fnmatch.fnmatch(rel, pattern):
                entries.append(rel)
                if len(entries) >= cfg.max_repo_map_entries:
                    truncated = True
                    return

    _walk(start, 1)
    return {"entries": entries, "count": len(entries), "truncated": truncated}


class OrcaMCPServer:
    """Minimal JSON-RPC 2.0 stdio MCP server."""

    def __init__(self, workspace: Path, config_path: Path | None = None) -> None:
        self.workspace = workspace.resolve()
        self.config = load_toolbox_config(self.workspace, config_path)

    def enabled_schemas(self) -> list[dict[str, Any]]:
        return [
            ALL_TOOL_SCHEMAS[name]
            for name in self.config.enabled_tools
            if name in ALL_TOOL_SCHEMAS
        ]

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name not in self.config.enabled_tools:
            raise ValueError(f"Tool '{name}' is not enabled in toolbox config.")
        if name == "repo_map":
            return build_repo_map(
                self.workspace,
                rel_root=str(args.get("path", ".")),
                depth=int(args.get("depth", 3)),
                pattern=str(args.get("glob", "*")),
                config=self.config,
            )
        if name == "task_queue":
            return handle_task_queue_action(
                self.workspace,
                action=str(args["action"]),
                task_id=args.get("task_id"),
                payload=args.get("payload"),
            )
        if name == "worktree_exec":
            res = run_worktree_profile(
                self.workspace,
                task_id=args.get("task_id"),
                cmd_profile=str(args["cmd_profile"]),
                config=self.config,
            )
            return res.to_dict()
        if name == "diff_summary":
            return get_diff_summary(
                self.workspace,
                branch=args.get("branch"),
                base=str(args.get("base", "HEAD")),
                max_chars=self.config.max_output_chars,
            )
        if name == "delegate_local":
            res = dispatch_local_worker(
                self.workspace,
                role=str(args["role"]),
                task_id=str(args["task_id"]),
                skills=args.get("skills"),
                dry_run=bool(args.get("dry_run", False)),
            )
            return res.to_dict()
        if name == "trace_log":
            path = record_trace(
                self.workspace,
                task_id=str(args["task_id"]),
                outcome=str(args["outcome"]),
                notes=str(args.get("notes", "")),
                skill=args.get("skill"),
            )
            return {"logged": True, "path": str(path.relative_to(self.workspace))}
        raise ValueError(f"Unknown tool: {name}")

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        # Notifications have no id
        if req_id is None and method == "notifications/initialized":
            return None

        try:
            if method == "initialize":
                result: dict[str, Any] = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "orca-toolbox", "version": __version__},
                }
            elif method == "tools/list":
                result = {"tools": self.enabled_schemas()}
            elif method == "tools/call":
                tool_name = str(params["name"])
                tool_args = params.get("arguments") or {}
                output = self.call_tool(tool_name, tool_args)
                result = {
                    "content": [{"type": "text", "text": json.dumps(output, indent=2)}],
                    "isError": False,
                }
            elif method == "ping":
                result = {}
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }

    def serve_stdio(self) -> None:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                sys.stderr.write(f"[orca-toolbox] Invalid JSON: {exc}\n")
                continue
            resp = self.handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Orca-Agent token-efficient MCP stdio server.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory.")
    parser.add_argument("--config", default=None, help="Optional toolbox YAML/JSON path.")
    args = parser.parse_args(argv)

    server = OrcaMCPServer(
        workspace=Path(args.workspace),
        config_path=Path(args.config) if args.config else None,
    )
    server.serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
