"""Sanitized trajectory capture for Trace2Skill distillation and MLX LoRA datasets."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from orca.task_queue import validate_task_id

_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-\.]{12,}['\"]?"),
    re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}\b"),
    re.compile(r"(?i)Bearer\s+[A-Za-z0-9_\-\.]{16,}"),
)


def scrub_secrets(text: str) -> str:
    """Redact common API keys, tokens, and credential assignments before persisting traces."""
    cleaned = text
    for pat in _SECRET_PATTERNS:
        cleaned = pat.sub("[REDACTED_SECRET]", cleaned)
    return cleaned


def record_trace(
    workspace: Path,
    task_id: str,
    outcome: str,
    notes: str = "",
    skill: str | None = None,
    messages: list[dict[str, str]] | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
) -> Path:
    """Persist a sanitized JSON trace under traces/approved/ or traces/raw/."""
    validate_task_id(task_id)
    if outcome not in {"approved", "failed", "escalated"}:
        raise ValueError(f"Invalid trace outcome: {outcome}")

    subdir = "approved" if outcome == "approved" else "raw"
    out_dir = workspace / "traces" / subdir
    out_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = out_dir / f"{task_id}_{ts}.json"

    sanitized_messages = [
        {"role": str(m.get("role", "user")), "content": scrub_secrets(str(m.get("content", "")))}
        for m in (messages or [])
    ]

    record = {
        "task_id": task_id,
        "timestamp": ts,
        "outcome": outcome,
        "skill": skill,
        "notes": scrub_secrets(notes),
        "messages": sanitized_messages,
        "tool_calls": tool_calls or [],
    }
    out_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return out_path


def load_traces(workspace: Path, subdir: str = "approved") -> list[dict[str, Any]]:
    """Load all JSON traces from traces/<subdir>/."""
    folder = workspace / "traces" / subdir
    if not folder.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                records.append(data)
        except json.JSONDecodeError:
            continue
    return records
