"""Tier 1 Trace2Skill declarative skill distillation (zero weight updates)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from orca.budget import MAX_SKILL_LINES
from orca.config import validate_skill_name
from orca.training.trace_collector import load_traces, scrub_secrets

DISTILLED_HEADER = "## Distilled Lessons (Trace2Skill)"


def synthesize_lesson_bullets(traces: list[dict[str, Any]], max_lessons: int = 8) -> list[str]:
    """Extract concise, deduplicated declarative lessons from approved and failed traces."""
    seen: set[str] = set()
    bullets: list[str] = []

    for rec in traces:
        notes = scrub_secrets(str(rec.get("notes", ""))).strip()
        if not notes:
            continue
        outcome = str(rec.get("outcome", "approved"))
        task_id = str(rec.get("task_id", "unknown"))
        prefix = "DO" if outcome == "approved" else "AVOID"
        normalized = " ".join(notes.split())
        if len(normalized) > 220:
            normalized = normalized[:217] + "..."
        key = normalized.lower()
        if key in seen:
            continue
        seen.add(key)
        bullets.append(f"- **[{prefix} | {task_id}]** {normalized}")
        if len(bullets) >= max_lessons:
            break
    return bullets


def distill_to_skill(
    workspace: Path,
    skill_name: str,
    task_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Patch .agents/skills/<skill_name>/SKILL.md with distilled lessons from traces."""
    safe_skill = validate_skill_name(skill_name)
    skill_path = workspace / ".agents" / "skills" / safe_skill / "SKILL.md"
    if not skill_path.is_file():
        raise FileNotFoundError(f"Skill not found: {skill_path}")

    all_traces = load_traces(workspace, "approved") + load_traces(workspace, "raw")
    filtered = [
        t
        for t in all_traces
        if (task_id is None or t.get("task_id") == task_id)
        and (t.get("skill") in {None, "", skill_name} or task_id is not None)
    ]

    bullets = synthesize_lesson_bullets(filtered)
    if not bullets:
        return {
            "skill": skill_name,
            "updated": False,
            "lessons_added": 0,
            "reason": "No new trace notes matched filter.",
        }

    existing = skill_path.read_text(encoding="utf-8")
    new_bullets = [b for b in bullets if b not in existing]
    if not new_bullets:
        return {
            "skill": skill_name,
            "updated": False,
            "lessons_added": 0,
            "reason": "All distilled lessons already present in SKILL.md.",
        }

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    addition = "\n".join(new_bullets)
    if DISTILLED_HEADER in existing:
        updated_text = f"{existing.rstrip()}\n{addition}\n"
    else:
        updated_text = (
            f"{existing.rstrip()}\n\n{DISTILLED_HEADER}\n"
            f"_Auto-distilled via `orca distill` ({ts}):_\n{addition}\n"
        )

    line_count = len(updated_text.splitlines())
    if line_count > MAX_SKILL_LINES:
        raise ValueError(
            f"Distilled SKILL.md would exceed {MAX_SKILL_LINES} lines ({line_count}). "
            "Prune older lessons before distilling."
        )

    if not dry_run:
        skill_path.write_text(updated_text, encoding="utf-8")

    return {
        "skill": skill_name,
        "updated": not dry_run,
        "dry_run": dry_run,
        "lessons_added": len(new_bullets),
        "total_lines": line_count,
        "lessons": new_bullets,
    }
