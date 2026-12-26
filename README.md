# Orca-Agent

Hybrid cloud-local multi-agent framework for **Google Antigravity IDE** and **Apple Silicon** local models (**Qwen3.6** + **Gemma 4** via LiteLLM / Ollama MLX / `mlx-lm`).

## Architecture Overview
- **Cloud Architect (`orca-architect`, Antigravity IDE Pro):** Starts projects (`PROJECT_SPEC.md`), authors minimal skills/tools, resolves 3-retry escalations, and runs final audits (~10–15% of turns).
- **Local Builder (`orca-coder`, `qwen3.6:35b-a3b`):** Executes atomic `ops/backlog/` tasks inside isolated Git worktrees (`agent/<task-id>`) at $0/token with zero paid cloud fallback.
- **Local Verifier (`orca-verifier`, `gemma4:12b`):** Read-only diff review, allowlisted test verification, and trace scoring.
- **3-Tier Local Customization:**
  1. **Tier 1 (`Trace2Skill`):** `orca distill` compiles verified lessons into `.agents/skills/*/SKILL.md` (instant, zero weight risk).
  2. **Tier 2 (`Modelfile`):** `orca build-modelfiles` generates project-tuned Ollama personas (`num_ctx 32768`).
  3. **Tier 3 (MLX LoRA):** `orca build-dataset` + `orca train` runs stagnation-filtered 4-bit MLX QLoRA safely based on your machine's unified memory (auto-unloads Ollama first, eval-gated via `evals/smoke_suite.jsonl`).

## Quick Start

```bash
# 1. Generate your local-only machine config (gitignored: config/local.yaml)
#    Or ask your AI agent in Antigravity IDE to run this for you:
PYTHONPATH=src python3 -m orca.cli setup --auto
#    (Alternatively copy config/local.example.yaml -> config/local.yaml and edit)

# 2. Verify Antigravity 20K customization budget & flat rules
PYTHONPATH=src python3 -m orca.cli budget

# 3. Scaffold a new project with minimum agents & toolbox
PYTHONPATH=src python3 -m orca.cli init ../my-new-project --name my-new-project

# 4. Merge config/litellm-orca-routes.yaml into your local LiteLLM config.yaml

# 5. Dispatch & verify a backlog task locally (add --dry-run to preview)
PYTHONPATH=src python3 -m orca.cli dispatch T-001 --dry-run
PYTHONPATH=src python3 -m orca.cli verify T-001 --dry-run

# 6. Tier 1 Trace2Skill distillation & Tier 3 MLX LoRA dry-run
PYTHONPATH=src python3 -m orca.cli distill --skill orca-delegate --dry-run
PYTHONPATH=src python3 -m orca.cli train --base mlx-community/gemma-4-12b-it-4bit --dry-run

# 7. Connect from another Antigravity IDE (home LAN via SSH tunnel or outside via HTTPS)
PYTHONPATH=src python3 -m orca.cli connect-config --mode ssh
PYTHONPATH=src python3 -m orca.cli connect-config --mode remote --url "<your-https-url>/mcp"
```

See [PLAN.md](PLAN.md) for the v2.0 blueprint, [AUDIT_REPORT.md](AUDIT_REPORT.md) for the architectural audit, and [docs/REMOTE_ACCESS.md](docs/REMOTE_ACCESS.md) for local, LAN, SSH-tunnel, and remote HTTPS setup.
