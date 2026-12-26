"""Git worktree isolation and allowlisted server-side command execution."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from orca.config import ToolboxConfig, load_toolbox_config
from orca.task_queue import validate_task_id

_GIT_REF_RE = re.compile(r"^[A-Za-z0-9._/@^~-]{1,120}$")


def validate_git_ref(ref: str) -> str:
    """Reject git option injection (leading '-') and malformed ref strings."""
    if not ref or ref.startswith("-") or ".." in ref or not _GIT_REF_RE.match(ref):
        raise ValueError(f"Invalid or unsafe git ref: '{ref}'")
    return ref


@dataclass(slots=True)
class ExecResult:
    profile: str
    returncode: int
    summary: str
    truncated: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "profile": self.profile,
            "ok": self.returncode == 0,
            "returncode": self.returncode,
            "summary": self.summary,
            "truncated": self.truncated,
        }


def _run_git(cwd: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def is_git_repo(workspace: Path) -> bool:
    proc = _run_git(workspace, ["rev-parse", "--is-inside-work-tree"])
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def ensure_worktree(workspace: Path, task_id: str, base_branch: str = "HEAD") -> Path:
    """Create or reuse an isolated Git worktree at .worktrees/<task-id> on branch agent/<task-id>."""
    validate_task_id(task_id)
    validate_git_ref(base_branch)
    if not is_git_repo(workspace):
        return workspace

    wt_dir = workspace / ".worktrees" / task_id
    if wt_dir.is_dir():
        return wt_dir

    branch = f"agent/{task_id}"
    wt_dir.parent.mkdir(parents=True, exist_ok=True)

    check = _run_git(workspace, ["show-ref", "--verify", f"refs/heads/{branch}"])
    if check.returncode == 0:
        proc = _run_git(workspace, ["worktree", "add", str(wt_dir), branch])
    else:
        proc = _run_git(workspace, ["worktree", "add", "-b", branch, str(wt_dir), base_branch])

    if proc.returncode != 0:
        raise RuntimeError(f"Failed to create worktree for {task_id}: {proc.stderr.strip()}")
    return wt_dir


def filter_command_output(stdout: str, stderr: str, max_chars: int = 3000) -> tuple[str, bool]:
    """Filter verbose logs server-side to keep only high-signal failure lines and summary."""
    combined = "\n".join(part for part in (stdout.strip(), stderr.strip()) if part).strip()
    if not combined:
        return "(no output)", False
    if len(combined) <= max_chars:
        return combined, False

    lines = combined.splitlines()
    priority = [
        ln
        for ln in lines
        if any(tok in ln for tok in ("FAILED", "ERROR", "AssertionError", "Traceback", "E   ", "warning", "error:"))
    ]
    if priority:
        head = "\n".join(priority[:40])
        tail = "\n".join(lines[-10:])
        compact = f"{head}\n...\n{tail}"
    else:
        compact = f"{combined[: max_chars // 2]}\n...[filtered]...\n{combined[-(max_chars // 2) :]}"

    if len(compact) > max_chars:
        compact = compact[:max_chars] + "\n...[truncated]"
    return compact, True


def run_worktree_profile(
    workspace: Path,
    task_id: str | None,
    cmd_profile: str,
    config: ToolboxConfig | None = None,
) -> ExecResult:
    """Run an allowlisted command profile inside the task's worktree and return filtered output."""
    cfg = config or load_toolbox_config(workspace)
    profile_def = cfg.command_profiles.get(cmd_profile)
    if not profile_def:
        allowed = ", ".join(sorted(cfg.command_profiles))
        raise ValueError(f"Unknown command profile '{cmd_profile}'. Allowed: {allowed}")

    cmd = [str(c) for c in profile_def["cmd"]]
    timeout_sec = int(profile_def.get("timeout_sec", 120))

    if task_id:
        validate_task_id(task_id)
        candidate = workspace / ".worktrees" / task_id
        exec_cwd = candidate if candidate.is_dir() else workspace
    else:
        exec_cwd = workspace

    proc = subprocess.run(
        cmd,
        cwd=str(exec_cwd),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        check=False,
    )
    summary, truncated = filter_command_output(proc.stdout, proc.stderr, cfg.max_output_chars)
    return ExecResult(
        profile=cmd_profile,
        returncode=proc.returncode,
        summary=summary,
        truncated=truncated,
    )


def get_diff_summary(
    workspace: Path,
    branch: str | None = None,
    base: str = "HEAD",
    max_chars: int = 3000,
) -> dict[str, object]:
    """Return compact file stats and truncated unified diff for verification."""
    if not is_git_repo(workspace):
        return {"is_git_repo": False, "stat": "", "diff": "(not a git repository)"}

    safe_base = validate_git_ref(base)
    range_args = [f"{safe_base}...{validate_git_ref(branch)}"] if branch else []
    stat_proc = _run_git(workspace, ["diff", "--stat", *range_args, "--"])
    diff_proc = _run_git(workspace, ["diff", "--unified=2", *range_args, "--"])

    diff_text = diff_proc.stdout.strip()
    truncated = False
    if len(diff_text) > max_chars:
        diff_text = diff_text[:max_chars] + "\n...[diff truncated]"
        truncated = True

    return {
        "is_git_repo": True,
        "stat": stat_proc.stdout.strip() or "(clean)",
        "diff": diff_text or "(no changes)",
        "truncated": truncated,
    }
