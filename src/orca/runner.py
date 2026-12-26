"""Local worker runner connecting to LiteLLM (Ollama/MLX) with 3-retry circuit breaker."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orca.config import load_local_settings, validate_skill_name
from orca.task_queue import find_task_file, move_task, write_escalation
from orca.worktree import ensure_worktree, get_diff_summary, run_worktree_profile

DEFAULT_LITELLM_URL = "http://127.0.0.1:4000"
ROLE_ROUTES = {
    "coder": "orca-local-coder",
    "verifier": "orca-local-verifier",
    "specialist": "orca-local-specialist",
}


@dataclass(slots=True)
class WorkerResult:
    role: str
    task_id: str
    status: str  # "ok" | "escalated" | "changes_requested" | "error"
    attempts: int
    model_route: str
    summary: str
    usage_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "task_id": self.task_id,
            "status": self.status,
            "attempts": self.attempts,
            "model_route": self.model_route,
            "summary": self.summary,
            "usage_tokens": self.usage_tokens,
        }


def load_role_contract(workspace: Path, role: str) -> str:
    contract_path = workspace / "agents" / f"orca-{role}.md"
    if contract_path.is_file():
        return contract_path.read_text(encoding="utf-8")
    return f"You are orca-{role}, a focused local engineering agent."


def load_skills_text(workspace: Path, skill_names: list[str] | None) -> str:
    if not skill_names:
        return ""
    blocks: list[str] = []
    for name in skill_names:
        safe_name = validate_skill_name(name)
        skill_path = workspace / ".agents" / "skills" / safe_name / "SKILL.md"
        if skill_path.is_file():
            blocks.append(f"### Skill: {safe_name}\n{skill_path.read_text(encoding='utf-8')}")
    return "\n\n".join(blocks)


def call_litellm_chat(
    model_route: str,
    messages: list[dict[str, str]],
    litellm_url: str | None = None,
    temperature: float = 0.15,
    timeout_sec: int = 180,
) -> tuple[str, int]:
    """Call LiteLLM OpenAI-compatible /v1/chat/completions endpoint using stdlib urllib."""
    base_url = (litellm_url or os.environ.get("ORCA_LITELLM_URL") or DEFAULT_LITELLM_URL).rstrip("/")
    api_key = os.environ.get("ORCA_LITELLM_API_KEY", "local-orca")
    endpoint = f"{base_url}/v1/chat/completions"

    payload = json.dumps(
        {
            "model": model_route,
            "messages": messages,
            "temperature": temperature,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise ConnectionError(
            f"Could not reach LiteLLM gateway at {endpoint}: {exc}"
        ) from exc

    content = data["choices"][0]["message"]["content"]
    total_tokens = int(data.get("usage", {}).get("total_tokens", 0))
    return content, total_tokens


def dispatch_local_worker(
    workspace: Path,
    role: str,
    task_id: str,
    skills: list[str] | None = None,
    max_retries: int = 3,
    dry_run: bool = False,
) -> WorkerResult:
    """Dispatch a task card to a local worker with strict 3-retry escalation circuit breaker."""
    if role not in ROLE_ROUTES:
        raise ValueError(f"Unsupported role '{role}'. Expected one of: {', '.join(ROLE_ROUTES)}")

    local_cfg = load_local_settings(workspace)
    route = {
        "coder": local_cfg.coder_route,
        "verifier": local_cfg.verifier_route,
        "specialist": ROLE_ROUTES["specialist"],
    }[role]
    found = find_task_file(workspace, task_id)
    if found is None:
        raise FileNotFoundError(f"Task '{task_id}' not found in ops/.")
    stage, task_path = found
    task_text = task_path.read_text(encoding="utf-8")

    if role == "coder" and stage == "backlog" and not dry_run:
        move_task(workspace, task_id, "in-progress", note="Claimed by local orca-coder.")

    wt_path = ensure_worktree(workspace, task_id) if not dry_run else workspace
    system_prompt = load_role_contract(workspace, role)
    skills_block = load_skills_text(workspace, skills)
    if skills_block:
        system_prompt = f"{system_prompt}\n\n## Assigned Skills\n{skills_block}"

    if dry_run:
        return WorkerResult(
            role=role,
            task_id=task_id,
            status="ok",
            attempts=0,
            model_route=route,
            summary=f"[dry-run] Would dispatch {task_id} to {route} in {wt_path}",
            usage_tokens=0,
        )

    errors: list[str] = []
    total_tokens = 0

    for attempt in range(1, max_retries + 1):
        user_prompt = f"## Task Card ({task_id})\n{task_text}\n"
        if role == "verifier":
            diff = get_diff_summary(workspace, branch=f"agent/{task_id}")
            user_prompt += f"\n## Diff Summary\n{diff['stat']}\n```diff\n{diff['diff']}\n```\n"
        if errors:
            user_prompt += f"\n## Previous Attempt Failure\n{errors[-1]}\nFix the exact root cause.\n"

        try:
            reply, tokens = call_litellm_chat(
                model_route=route,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                litellm_url=local_cfg.litellm_url,
                temperature=0.05 if role == "verifier" else 0.15,
            )
            total_tokens += tokens
        except Exception as exc:
            errors.append(str(exc))
            continue

        if role == "verifier":
            verdict_ok = "APPROVED" in reply and "CHANGES_REQUESTED" not in reply
            review_path = workspace / "ops" / "reviews" / f"{task_id}.md"
            review_path.parent.mkdir(parents=True, exist_ok=True)
            review_path.write_text(f"# Review: {task_id}\n\n{reply.strip()}\n", encoding="utf-8")
            return WorkerResult(
                role=role,
                task_id=task_id,
                status="ok" if verdict_ok else "changes_requested",
                attempts=attempt,
                model_route=route,
                summary=reply[:600],
                usage_tokens=total_tokens,
            )

        # For coder: run syntax check as fast local gate
        check = run_worktree_profile(workspace, task_id, "syntax")
        if check.returncode == 0:
            return WorkerResult(
                role=role,
                task_id=task_id,
                status="ok",
                attempts=attempt,
                model_route=route,
                summary=reply[:600],
                usage_tokens=total_tokens,
            )
        errors.append(f"syntax check failed: {check.summary}")

    # Hard 3-retry circuit breaker -> escalate to Antigravity IDE (no silent cloud fallback!)
    diff = get_diff_summary(workspace, branch=f"agent/{task_id}")
    write_escalation(workspace, task_id, attempts=max_retries, errors=errors, diff_stat=str(diff["stat"]))
    return WorkerResult(
        role=role,
        task_id=task_id,
        status="escalated",
        attempts=max_retries,
        model_route=route,
        summary=f"Escalated {task_id} to ops/escalations/{task_id}.md after {max_retries} failed local attempts.",
        usage_tokens=total_tokens,
    )
