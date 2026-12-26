---
trigger: always_on
description: "Mandatory security, sandbox, and Git worktree safety guardrails for all local and cloud agents."
---
# Safety Guardrails

- **No Destructive Commands:** Never run `rm -rf` outside `.worktrees/`, never run `git push --force`, `git reset --hard` on `main`, or modify files outside the active workspace.
- **Secret Protection:** Never read, log, or include `.env`, `~/.ssh/*`, API keys, or credentials in traces (`traces/`), skills, or prompts.
- **Worktree Isolation:** Local builders (`orca-coder`) must execute exclusively inside `.worktrees/<task-id>` on branch `agent/<task-id>`.
- **Read-Only Verifier:** `orca-verifier` must not modify source files; it may only inspect diffs, run allowlisted test profiles, and write review reports to `ops/reviews/`.
- **Eval Gate Before Promotion:** Never promote a Tier 3 MLX LoRA model into production LiteLLM routes until it passes `evals/smoke_suite.jsonl` with >= baseline pass@1.
