# Orca-Agent: Hybrid Cloud-Local Multi-Agent Architecture Plan (v2.0 — Audited & Enhanced)

> **Status:** Audited & Enhanced Blueprint (Ready for Phase 3 Implementation)  
> **Target Workspace:** `./orca-agent`  
> **Primary Hardware:** Apple Silicon Workstation (Antigravity IDE Control Plane) + 32GB Apple Silicon Local Node (24/7 Local Execution & Training Plane)  
> **Last Updated:** 2026-12-26

---

## 1. Executive Summary & Design Goals

**Orca-Agent** is a lean, hybrid multi-agent engineering system designed around one core principle: **use frontier cloud models in Google Antigravity IDE only where frontier intelligence creates asymmetric leverage (kickoff, architecture, skill/tool authoring, complex debugging, final audit), and offload 80–90% of routine execution, testing, refactoring, and verification to specialized local Qwen and Gemma agents running at $0/token on Apple Silicon.**

### Core Objectives
1. **Antigravity-First Project Kickoff:** Start every project inside Google Antigravity IDE to produce a crisp specification, select the **minimum viable set of agents**, and scaffold only the required skills and tools.
2. **Progressive Local Agent Customization ("IDE-as-Trainer"):** Use Antigravity IDE sessions to continuously teach and specialize local Qwen/Gemma workers through a **3-Tier Customization Ladder**—starting with zero-weight declarative skill distillation (`Trace2Skill`), advancing to tuned Ollama `Modelfile`s + compressed tool schemas, and escalating to Apple Silicon **MLX LoRA fine-tuning** only when warranted and gated by evals.
3. **Minimum Viable Agent Roster:** Avoid bloated multi-agent swarms. Operate a disciplined **3+1 roster** (1 Cloud Architect + 2 Local Workers + 1 Batch Distiller/Trainer).
4. **Token-Efficient Modular Toolbox (MCP + Atomic Scripts):** Keep Antigravity's 20,000-token customization budget lean and maximize local SLM tool-calling accuracy by exposing compact, server-side-filtered MCP tools and black-box CLI scripts.

---

## 2. Hardware & Existing Infrastructure Alignment

Orca-Agent builds directly on your existing dual-Mac environment rather than duplicating it:

| Plane | Machine | Role | Runtime Stack |
| :--- | :--- | :--- | :--- |
| **Control Plane** | Primary Dev Mac | Antigravity IDE (`v2.42.0+`), Goose (`v1.64.0`), interactive planning, PR review, escalation handling | Antigravity IDE, `.agents/` workspace config, SSH tunnel to `<local-llm-host>:4000` |
| **Execution & Training Plane** | Local 32GB Apple Silicon Node | 24/7 local LLM inference, local worker execution, trace capture, Trace2Skill distillation, offline MLX LoRA training | LiteLLM (`127.0.0.1:4000`), Ollama `>=0.19` (`OLLAMA_BACKEND=mlx`, `127.0.0.1:11434`), `mlx-lm` / `mlx-tune` |
| **Sync & State Plane** | GitHub + LAN SSH | Shared task state (`ops/`), isolated worker branches (`agent/*`), Git worktrees | Git (`pull.rebase true`, `rebase.autoStash true`), SSH `ClearAllForwardings=yes` |

### 32GB Unified Memory Budget Policy (Audited Constraint)
Because macOS swaps aggressively above ~90% unified memory (~28.8 GB on a 32GB Mac mini):
- **Inference Mode (Default):** Enforce `OLLAMA_MAX_LOADED_MODELS=1` with `OLLAMA_KEEP_ALIVE=3m` and `OLLAMA_BACKEND=mlx` (~10% lower RAM and 15–30% higher tok/s than `llama.cpp` on 32GB Apple Silicon).
  - `qwen3.6:35b-a3b` (Q4/MLX-4bit): ~19.5–22 GB RAM + KV cache (`num_ctx=32768` default, expandable to 65K).
  - `gemma4:12b` (Q4/MLX-4bit): ~8–9 GB RAM (fast swap-in for verification/triage).
- **Training Mode (Batch / Off-Hours):** `orca train` explicitly unloads active Ollama models (`keep_alive: 0`) and pauses the local worker daemon before invoking `mlx-lm` LoRA training, preventing OOM/swap thrash.

---

## 3. Hybrid Multi-Agent Topology (Minimum 3+1 Roster)

Every project starts with **at most 2 active local workers** orchestrated by Antigravity IDE. Additional specialist personas are instantiated *only* if a project's domain explicitly demands them (e.g., a dedicated security auditor or UI builder).

| Agent ID | Role | Backing Model & Route | Permissions / Scope | Token Cost |
| :--- | :--- | :--- | :--- | :--- |
| **`orca-architect`** | Project Kickoff, Spec Design, Toolbox/Skill Authoring, Complex Escalation, Final Audit | Antigravity IDE (Gemini Pro / Frontier, explicit route `orca-architect-pro`) | Full workspace design; writes `PROJECT_SPEC.md`, `ops/backlog/*.md`, skills, and MCP configs | Cloud Pro (capped at ~10–15% of project turns) |
| **`orca-coder`** | Primary Local Builder (scaffolding, feature implementation, refactoring, unit tests) | Local `ollama_chat/qwen3.6:35b-a3b` (MoE, 3B active, 73.4% SWE-bench Verified) via `orca-local-coder` | Isolated Git worktree (`agent/<task-id>`); write access to `src/`, `tests/`; scoped toolbox only | **$0 / token** |
| **`orca-verifier`** | Local Verifier, Linter, Diff Reviewer, Triage & Trace Scorer | Local `ollama_chat/gemma4:12b` (or `gemma4:26b-a4b` MoE) via `orca-local-verifier` | **Read-only** on code + test execution; writes `ops/reviews/*.md` and scores traces | **$0 / token** |
| **`orca-trainer`** | Offline Distiller & Fine-Tuner (triggered from IDE or weekly schedule) | Batch Python + `Trace2Skill` + `mlx-lm` / `mlx-tune` | Reads `traces/approved/`, updates `.agents/skills/`, Ollama `Modelfile`s, and MLX LoRA adapters | **$0 / token** (local) |

### Strict Routing & Zero-Leakage Circuit Breaker
To guarantee local work never silently drains paid Pro/Neon quotas:
- **Route 1 — `orca-local-coder`:** Primary `ollama_chat/qwen3.6:35b-a3b` -> Fallback `ollama_chat/qwen3-coder:30b` -> **Hard Stop (No Cloud Fallback)**.
- **Route 2 — `orca-local-verifier`:** Primary `ollama_chat/gemma4:12b` -> Fallback `gemini-free-flash` (free tier only, optional flag) -> **Hard Stop**.
- **Route 3 — `orca-architect-pro`:** Explicit Antigravity IDE / manual escalation only.
- **Escalation Rule:** If `orca-coder` fails verification (`orca-verifier` + pytest/lint) **3 consecutive times** on the same task, it stops immediately, writes a compact `ops/escalations/<task-id>.md` (error log + minimal diff + attempted hypotheses), and hands off to `orca-architect` in Antigravity IDE.

---

## 4. The 3-Tier Local Agent Customization & "Training" Pipeline

Instead of jumping straight to risky weight fine-tuning, Antigravity IDE customizes local Qwen and Gemma agents across three progressive tiers:

### Tier 1: Declarative Skill Distillation (`Trace2Skill`) — *Default, Instant, Zero-Weight*
Based on 2026 trajectory-to-skill distillation research (`Trace2Skill`), human-written skills often underperform on 35B models, whereas skills distilled from real frontier + error trajectories yield **+17.5 to +27.0 percentage point** gains without updating a single weight.
1. **Capture:** Whenever `orca-architect` solves an escalated task or completes a kickoff pattern in Antigravity IDE, `orca trace capture` logs the prompt, tool calls, diff, and verification outcome to `traces/raw/`.
2. **Distill:** `orca distill` runs an Error Analyst + Success Analyst pass (using `orca-architect` once, or `qwen3.6:35b-a3b` locally) to extract concrete failure modes, exact CLI invocations, and negative constraints.
3. **Compile to Skill:** Outputs or patches a concise, `agentskills.io`-compliant `SKILL.md` in `.agents/skills/<skill-name>/` (validated by `skill-budget-auditor` and `skill-vetter`).
4. **Immediate Effect:** Both Antigravity IDE and local workers immediately inherit the distilled skill on the next turn.

### Tier 2: Runtime Specialization (Ollama `Modelfile`s + Prompt & Schema Compression) — *Fast, Per-Project*
For each project or role, `orca build-agent` compiles a dedicated local Ollama model alias (e.g., `orca-coder-<project>`):
- **Base:** `FROM qwen3.6:35b-a3b` (or `gemma4:12b`)
- **Parameters:** `PARAMETER num_ctx 32768`, `PARAMETER temperature 0.15` (coding) or `0.05` (verification), `PARAMETER repeat_penalty 1.05`.
- **System Prompt:** Compact role contract + project invariants (stripped of verbose prose, `< 600` tokens).
- **Minimal Tool Allowlist:** Only the 5–7 tools required for that project's stack.

### Tier 3: Weight-Level Fine-Tuning (Apple Silicon MLX LoRA) — *For High-Frequency Specialized Tasks*
When a local worker repeatedly struggles with a recurring domain format (e.g., strict tool-calling JSON, proprietary DSL, custom code-review rubric, or security audit style) across **>= 150 curated passing trajectories**:
1. **Dataset Curation & Stagnation Filtering:** Filter `traces/approved/*.jsonl` to keep only verified-pass trajectories. Apply **Progress-Aware Stagnation Filtering** (drop trajectories with repetitive tool-call loops or empty reflection turns; mask observation tokens from SFT loss). Split 90/10 into `train.jsonl` / `valid.jsonl`.
2. **Model Target Selection (32GB Mac mini M6):**
   - **Local Native MLX LoRA (`mlx-lm` / `mlx-tune`):** Ideal for `Gemma 4 12B` (32GB sweet spot) and `Qwen3/3.5 4B–9B` specialized micro-agents (triage, commit formatting, test generation, schema extraction).
   - **Large MoE (`Qwen3.6 35B-A3B` / `27B`):** Prototype dataset locally, then burst to cloud GPU (Unsloth) only if Tier 1 + Tier 2 prove insufficient.
3. **Pre-Flight Memory Lock:** `orca train` unloads Ollama models, runs `mlx_lm.lora` (4-bit QLoRA, rank 16), fuses adapter (`mlx_lm.fuse`), and serves via `mlx_lm.server` or exports GGUF into Ollama.
4. **Mandatory Regression Gate:** The newly trained adapter is **never** auto-promoted. It must beat the base model on `evals/golden_suite.jsonl` (pass@1, tool-call validity, and average turns-to-solve) before `orca promote` updates LiteLLM's route.

---

## 5. Minimal Skill & Modular Toolbox Architecture

### A. Antigravity IDE Native Layout (20,000-Token Budget Enforced)
To stay 100% compatible with Antigravity IDE (`v2.42.0+`), Antigravity Plugins, and `agentskills.io` skill repositories:
- **Root Rules (`AGENTS.md`):** Ultra-lean (`< 800` tokens) always-on project invariants, routing policy, and escalation rules.
- **Flat Workspace Rules (`.agents/rules/*.md`):** Strictly **flat** (no nested subdirectories, which Antigravity ignores unless registered in `rules.json`). Uses `trigger: glob` (e.g., `**/*.py`, `**/mcp*.json`) and `trigger: model_decision` for progressive disclosure.
- **On-Demand Skills (`.agents/skills/<skill-name>/SKILL.md`):** Follows the 6-field `agentskills.io` frontmatter spec (`name`, `description`, etc.), `< 500` lines, with atomic helper scripts in `scripts/`.
- **Subagent Personas (`agents/*.md`):** Explicit role contracts (`orca-coder.md`, `orca-verifier.md`) with restricted tool allowlists and model tiers.
- **Lifecycle Safety Hooks:** Deterministic `PreToolUse` guardrails blocking destructive commands (`rm -rf`, `git push --force`, reading `.env`/SSH keys, or modifying `main` directly).

### B. `orca-toolbox`: Token-Efficient Local MCP Server
Instead of attaching 5–10 noisy third-party MCP servers (which flood context with 5,000–15,000 tokens of tool schemas), Orca-Agent provides a single, modular Python MCP server (`orca-toolbox`, stdio transport for Antigravity IDE & Goose) built on **3 Token-Reduction Patterns**:
1. **Server-Side Filtering & Projection:** Tools return compact, schema-projected JSON or concise summaries—never raw 2,000-line logs or full directory trees.
2. **Code-Mode / Composite Execution:** One deterministic `run_project_check` or `execute_toolbox_script` call runs lint + typecheck + targeted pytest server-side and returns only failing assertions (cutting 5–10 LLM round-trips down to 1).
3. **Dynamic Project Profiles (`toolbox.yaml`):** Each project declares only the tool modules it needs (e.g., `core`, `git_worktree`, `python_test`, `web_build`). Unused modules are **not registered** in `tools/list`.

#### Core 6 Tools in `orca-toolbox` (Default Minimal Set — `< 450` tokens total schema)
1. `repo_map(path, depth, globs)` — Compact symbol/file outline (respects `.gitignore`, capped output).
2. `task_queue(action, task_id, payload)` — Read/claim/update/escalate tasks in `ops/` (`backlog`, `in-progress`, `reviews`, `done`, `escalations`).
3. `worktree_exec(task_id, cmd_profile)` — Runs allowlisted commands (`test`, `lint`, `typecheck`, `build`) inside the task's isolated Git worktree and returns **filtered failure summaries only**.
4. `diff_summary(branch, base)` — Compact hunk-level diff + file stats for `orca-verifier` and `orca-architect`.
5. `delegate_local(role, task_id, skills)` — Dispatches a scoped task from Antigravity IDE to a local worker (`orca-coder` or `orca-verifier`) via LiteLLM/Ollama and returns a concise structured result.
6. `trace_log(task_id, outcome, notes)` — Records a structured trajectory record into `traces/` for Tier 1 `Trace2Skill` distillation or Tier 3 MLX LoRA curation.

---

## 6. Repository Structure (`orca-agent/`)

```text
orca-agent/
├── AGENTS.md                        # Lean always-on Antigravity IDE contract (<800 tokens)
├── PLAN.md                          # This audited v2.0 architecture blueprint
├── AUDIT_REPORT.md                  # v1 -> v2 architectural audit & risk mitigations
├── pyproject.toml                   # Python package (`orca` CLI + `orca-toolbox` MCP server)
├── config/
│   ├── litellm-orca-routes.yaml     # Drop-in route additions for your LiteLLM config.yaml
│   ├── toolbox.default.yaml         # Minimal default tool modules & command allowlists
│   └── models.yaml                  # Local Qwen/Gemma profiles, RAM limits, ctx budgets
├── .agents/
│   ├── mcp_config.json              # Antigravity workspace MCP registration for orca-toolbox
│   ├── rules/                       # Flat workspace rules (glob & model_decision triggers)
│   │   ├── routing-policy.md
│   │   ├── python-standards.md
│   │   └── safety-guardrails.md
│   └── skills/                      # Lean, vetted Orca skills (agentskills.io compliant)
│       ├── orca-kickoff/SKILL.md    # Start project, pick min agents, scaffold toolbox
│       ├── orca-delegate/SKILL.md   # Dispatch scoped tasks to local Qwen/Gemma workers
│       ├── orca-distill/SKILL.md    # Tier 1 Trace2Skill distillation from IDE traces
│       └── orca-train/SKILL.md      # Tier 2 Modelfile + Tier 3 MLX LoRA workflow
├── agents/                          # Role contracts & Ollama Modelfile templates
│   ├── orca-coder.md
│   ├── orca-verifier.md
│   └── modelfiles/
│       ├── orca-coder.Modelfile
│       └── orca-verifier.Modelfile
├── src/orca/
│   ├── cli.py                       # `orca init | dispatch | verify | distill | train | eval | status`
│   ├── mcp_server.py                # Token-efficient `orca-toolbox` stdio MCP server
│   ├── runner.py                    # Local worker execution loop (OpenAI-compat LiteLLM client)
│   ├── worktree.py                  # Git worktree isolation & branch lifecycle manager
│   ├── budget.py                    # Token counter, 20K Antigravity budget & Pro-usage telemetry
│   └── training/
│       ├── trace_collector.py       # Captures & sanitizes trajectories into JSONL
│       ├── trace2skill.py           # Tier 1 declarative skill distillation pipeline
│       ├── dataset_builder.py       # Stagnation-filtered SFT JSONL builder (train/valid split)
│       └── mlx_trainer.py           # Tier 3 MLX LoRA wrapper with Ollama memory-unload lock
├── evals/
│   └── smoke_suite.jsonl            # Golden regression suite gating local model/LoRA promotion
├── ops/                             # Git-native task state machine (synced across Macs)
│   ├── backlog/
│   ├── in-progress/
│   ├── reviews/
│   ├── escalations/
│   └── done/
└── traces/                          # Local-only (.gitignored) trajectory logs & LoRA datasets
    ├── raw/
    └── approved/
```

---

## 7. End-to-End Project Workflow

1. **Kickoff in Antigravity IDE (`orca-architect` — Cloud Pro):**
   - Run `/orca-kickoff` (or `orca init <project-dir>`).
   - Antigravity generates `PROJECT_SPEC.md`, selects the minimum required skills (pulling from your global skills library or generating project-specific ones), configures `toolbox.yaml`, and breaks work into atomic `ops/backlog/T-001.md` cards.
2. **Local Build Loop (`orca-coder` — Local Qwen3.6-35B-A3B):**
   - Antigravity calls `delegate_local(role="coder", task_id="T-001")` (or you run `orca dispatch T-001`).
   - `orca-coder` creates an isolated Git worktree (`agent/T-001`), loads only the task card + assigned `SKILL.md` + 6 minimal toolbox tools, implements the code, and runs `worktree_exec("test")` until green.
3. **Local Verification (`orca-verifier` — Local Gemma 4 12B):**
   - Automatically inspects `diff_summary` + test output against `T-001` acceptance criteria.
   - **Pass:** Writes `ops/reviews/T-001.md` (`APPROVED`), logs trace to `traces/approved/`, ready for merge.
   - **Fail (<= 2x):** Sends concise failure feedback back to `orca-coder`.
   - **Fail (3x):** Escalates to `ops/escalations/T-001.md` for `orca-architect` in Antigravity IDE.
4. **IDE Resolution & Distillation (`orca-architect` + `orca-trainer`):**
   - Antigravity resolves the tricky edge case in 1–2 Pro turns, then runs `/orca-distill` to patch the relevant `SKILL.md` (Tier 1) so local workers never repeat that mistake.
   - Periodically (when `traces/approved/` accumulates >= 150 clean examples for a domain), run `orca train --base gemma4:12b --eval` (Tier 3) to build a specialized MLX LoRA adapter.

---

## 8. Phased Implementation Roadmap (Phase 3)

| Phase | Scope | Concrete Deliverables | Verification Gate |
| :--- | :--- | :--- | :--- |
| **3A: Core Scaffolding & Antigravity Integration** | Repo layout, `AGENTS.md`, flat `.agents/rules/`, 4 core `.agents/skills/`, `agents/` role contracts, `.gitignore` | Ready-to-open Antigravity workspace + `pyproject.toml` | `skill-budget-auditor` passes (`< 3,000` tokens total); flat rules verified |
| **3B: `orca-toolbox` MCP Server & LiteLLM Config** | Python stdio MCP server with 6 filtered tools, `toolbox.yaml` profiles, `config/litellm-orca-routes.yaml`, Ollama `Modelfile`s | Working `orca-toolbox` registered in `.agents/mcp_config.json` | MCP stdio handshake + unit tests pass; total tool schema `< 500` tokens |
| **3C: Local Worker Runner & Worktree Isolation** | `runner.py` (LiteLLM client + tool-call loop + 3-retry circuit breaker), `worktree.py`, `cli.py` (`init`, `dispatch`, `verify`, `status`), telemetry in `budget.py` | End-to-end local `orca-coder` -> `orca-verifier` execution on a sample task | Sample task completed in isolated `agent/*` worktree with **0 cloud Pro tokens** |
| **3D: Customization & Training Pipeline** | `trace_collector.py`, `trace2skill.py` (Tier 1), `dataset_builder.py` (stagnation filter), `mlx_trainer.py` (Tier 3 with Ollama unload lock), `evals/smoke_suite.jsonl` | Working `/orca-distill` + `orca train --dry-run` + golden eval harness | End-to-end trace -> distilled skill patch + validated JSONL dataset generation |

---

## 9. Target Success Metrics

- **Cloud Pro Token Reduction:** **>= 80%** of total coding, testing, and review tokens executed locally (`qwen3.6:35b-a3b` / `gemma4:12b`).
- **Antigravity Customization Overhead:** **< 15%** of Antigravity's 20,000-token customization budget (`< 3,000` tokens for Orca skills + `orca-toolbox` schemas).
- **Local First-Pass Acceptance Rate:** **>= 70%** of atomic backlog tasks passing `orca-verifier` without Cloud Pro escalation (rising to **>= 85%** after Tier 1 `Trace2Skill` distillation).
- **Zero Memory Thrash:** Peak RAM on 32GB Mac mini stays **<= 27 GB** during inference and **<= 28 GB** during MLX LoRA runs.
