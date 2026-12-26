---
trigger: model_decision
description: "Apply when deciding whether to execute a task in Antigravity IDE (Cloud Pro) vs delegating to local Qwen/Gemma workers."
---
# Hybrid Cloud-Local Routing Policy

## Keep in Antigravity IDE (`orca-architect`)
- New project kickoff (`PROJECT_SPEC.md`, `toolbox.yaml`, `ops/backlog/` decomposition).
- Authoring or auditing `.agents/skills/` and MCP tools.
- Resolving `ops/escalations/*.md` after 3 failed local attempts.
- Final security/architecture review before merging to `main`.

## Delegate to Local `orca-coder` (`qwen3.6:35b-a3b`)
- Scoped feature implementation, bug fixes, boilerplate, CLI scripts, unit tests, and refactors with clear acceptance criteria in `ops/backlog/<task-id>.md`.

## Delegate to Local `orca-verifier` (`gemma4:12b`)
- Diff review against acceptance criteria, test/lint verification, trace scoring (`traces/approved/`), and release-note or docstring checks.

## Hard Rules
- Never configure a paid cloud model as a fallback on `orca-local-coder`.
- Keep local task cards atomic (1–3 files, <= 200 LOC diff target) so `qwen3.6:35b-a3b` converges in 1–2 passes.
