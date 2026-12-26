---
name: orca-kickoff
description: "Start a new project in Antigravity IDE by producing PROJECT_SPEC.md, selecting the minimum agent roster, configuring toolbox.yaml, and creating atomic ops/backlog tasks for local Qwen/Gemma workers."
---
# Orca Project Kickoff

## Goal
Use Antigravity IDE (Cloud Pro) once at project start to establish clear architecture, minimum required skills/tools, and atomic tasks so local workers execute 80–90% of the build at $0/token.

## Steps
1. **Verify Local Config:** Check if gitignored `config/local.yaml` exists. If missing, run `python3 -m orca.cli setup --auto` (or ask the user for their local LiteLLM/Ollama URL and RAM, then run `orca setup` with flags) so personal machine settings stay local-only.
2. **Define Spec:** Write a concise `PROJECT_SPEC.md` (goals, stack, file layout, non-goals, acceptance tests).
3. **Select Minimum Roster:** Default strictly to `orca-coder` (Qwen3.6) + `orca-verifier` (Gemma 4). Only add a specialist if the project cannot proceed without one.
4. **Scaffold Toolbox:** Run `python3 -m orca.cli init <project-dir> --name <project-name>` to initialize `ops/`, `config/toolbox.yaml`, `config/local.example.yaml`, `.agents/mcp_config.json`, and `AGENTS.md`.
5. **Decompose Atomic Tasks:** Create `ops/backlog/T-001.md`, `T-002.md`, etc. Each card must specify:
   - Target files (1–3 files, <= 200 LOC diff)
   - Required `.agents/skills/` to attach
   - Exact verification command (`test`, `lint`, or `syntax`)
   - Acceptance criteria checklist
6. **Audit Budget:** Run `python3 -m orca.cli budget` to verify workspace customization stays under 3,000 tokens.

## Constraints
- Do not write implementation boilerplate in Cloud Pro turns when `orca-coder` can build it from a clear task card.
- Do not enable unused MCP tools in `toolbox.yaml`.
