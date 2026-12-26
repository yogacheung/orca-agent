---
name: orca-delegate
description: "Dispatch an atomic ops/backlog task to local orca-coder (Qwen3.6) and verify with local orca-verifier (Gemma 4) in an isolated Git worktree with zero cloud token leakage."
---
# Orca Local Delegation

## Goal
Offload scoped coding and verification tasks to local Apple Silicon models via LiteLLM without consuming Antigravity Pro quota.

## Steps
1. **Inspect Queue:** Call `task_queue(action="list")` or inspect `ops/backlog/`.
2. **Dispatch Coder:** Call `delegate_local(role="coder", task_id="T-XXX")` (or run `python3 -m orca.cli dispatch T-XXX`).
   - Automatically creates isolated Git worktree `.worktrees/T-XXX` on branch `agent/T-XXX`.
   - Runs `orca-coder` (`orca-local-coder`) with only the task card + assigned skill + 6 minimal tools.
3. **Verify Locally:** Call `delegate_local(role="verifier", task_id="T-XXX")` (or `python3 -m orca.cli verify T-XXX`).
   - `orca-verifier` inspects `diff_summary` and `worktree_exec(profile="test")` in read-only mode.
4. **Handle Escalation:** If a task hits 3 failed attempts, read `ops/escalations/T-XXX.md`, resolve the blocker in Antigravity IDE, and immediately run `/orca-distill` to teach local workers the fix.

## Constraints
- Never bypass worktree isolation or allow `orca-coder` to commit directly to `main`.
- Keep escalation diffs minimal so Pro context stays lean.
