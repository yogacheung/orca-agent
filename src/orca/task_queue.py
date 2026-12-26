"""Git-native task queue state machine under ops/."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STAGES = ("backlog", "in-progress", "reviews", "escalations", "done")
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,40}$")


def ensure_ops_dirs(workspace: Path) -> Path:
    """Create ops/ stage directories if missing."""
    ops_root = workspace / "ops"
    for stage in STAGES:
        (ops_root / stage).mkdir(parents=True, exist_ok=True)
    return ops_root


def validate_task_id(task_id: str) -> str:
    if not _TASK_ID_RE.match(task_id):
        raise ValueError(f"Invalid task_id '{task_id}'. Use alphanumeric, '-', or '_'.")
    return task_id


def find_task_file(workspace: Path, task_id: str) -> tuple[str, Path] | None:
    """Locate a task markdown card across all ops/ stages."""
    validate_task_id(task_id)
    ops_root = workspace / "ops"
    for stage in STAGES:
        candidate = ops_root / stage / f"{task_id}.md"
        if candidate.is_file():
            return stage, candidate
    return None


def list_tasks(workspace: Path, stage: str | None = None) -> dict[str, list[str]]:
    """List task IDs grouped by stage."""
    ensure_ops_dirs(workspace)
    stages = (stage,) if stage and stage in STAGES else STAGES
    out: dict[str, list[str]] = {}
    for st in stages:
        folder = workspace / "ops" / st
        out[st] = sorted(p.stem for p in folder.glob("*.md"))
    return out


def create_task(workspace: Path, task_id: str, title: str, body: str, stage: str = "backlog") -> Path:
    """Create a new task card in the specified stage."""
    validate_task_id(task_id)
    if stage not in STAGES:
        raise ValueError(f"Invalid stage: {stage}")
    ensure_ops_dirs(workspace)
    target = workspace / "ops" / stage / f"{task_id}.md"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    content = f"# {task_id}: {title}\n\n- **Created:** {now}\n- **Status:** {stage}\n\n{body.strip()}\n"
    target.write_text(content, encoding="utf-8")
    return target


def move_task(workspace: Path, task_id: str, dest_stage: str, note: str | None = None) -> Path:
    """Move an existing task card to a new stage, optionally appending a status note."""
    if dest_stage not in STAGES:
        raise ValueError(f"Invalid destination stage: {dest_stage}")
    found = find_task_file(workspace, task_id)
    if found is None:
        raise FileNotFoundError(f"Task '{task_id}' not found in ops/.")
    src_stage, src_path = found
    dest_dir = workspace / "ops" / dest_stage
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / src_path.name

    text = src_path.read_text(encoding="utf-8")
    if note:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        text = f"{text.rstrip()}\n\n### Update ({now} — {src_stage} -> {dest_stage})\n{note.strip()}\n"
    dest_path.write_text(text, encoding="utf-8")
    if dest_path != src_path:
        src_path.unlink()
    return dest_path


def write_escalation(
    workspace: Path,
    task_id: str,
    attempts: int,
    errors: list[str],
    diff_stat: str = "",
) -> Path:
    """Write a compact escalation report for Antigravity IDE (orca-architect)."""
    validate_task_id(task_id)
    ensure_ops_dirs(workspace)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    esc_path = workspace / "ops" / "escalations" / f"{task_id}.md"
    err_block = "\n".join(f"- Attempt {i + 1}: {e.strip()}" for i, e in enumerate(errors))
    content = (
        f"# Escalation: {task_id}\n\n"
        f"- **Timestamp:** {now}\n"
        f"- **Local Attempts:** {attempts}\n"
        f"- **Action Required:** Resolve in Antigravity IDE (`orca-architect`), then run `/orca-distill`.\n\n"
        f"## Failure Summary\n{err_block or '- No error details recorded.'}\n\n"
        f"## Diff Stats\n```text\n{diff_stat.strip() or '(no diff)'}\n```\n"
    )
    esc_path.write_text(content, encoding="utf-8")
    return esc_path


def handle_task_queue_action(
    workspace: Path,
    action: str,
    task_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Unified dispatcher for the task_queue MCP tool."""
    payload = payload or {}
    if action == "list":
        return {"tasks": list_tasks(workspace, payload.get("stage"))}
    if not task_id:
        raise ValueError(f"task_id is required for action '{action}'.")
    if action == "read":
        found = find_task_file(workspace, task_id)
        if not found:
            return {"found": False, "task_id": task_id}
        stage, path = found
        return {"found": True, "task_id": task_id, "stage": stage, "content": path.read_text(encoding="utf-8")}
    if action == "create":
        path = create_task(
            workspace,
            task_id,
            title=str(payload.get("title", task_id)),
            body=str(payload.get("body", "")),
            stage=str(payload.get("stage", "backlog")),
        )
        return {"created": True, "path": str(path.relative_to(workspace))}
    if action == "move":
        dest = str(payload.get("dest_stage", "in-progress"))
        path = move_task(workspace, task_id, dest, note=payload.get("note"))
        return {"moved": True, "dest_stage": dest, "path": str(path.relative_to(workspace))}
    if action == "escalate":
        path = write_escalation(
            workspace,
            task_id,
            attempts=int(payload.get("attempts", 3)),
            errors=[str(e) for e in payload.get("errors", [])],
            diff_stat=str(payload.get("diff_stat", "")),
        )
        return {"escalated": True, "path": str(path.relative_to(workspace))}
    raise ValueError(f"Unsupported task_queue action: {action}")
