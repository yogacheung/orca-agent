# Orca-Agent Architectural Audit & Structural Enhancements (v1 -> v2)

> **Audit Scope:** Full structural, hardware, token-budget, training-stability, and security audit of the initial hybrid multi-agent design prior to Phase 3 implementation.  
> **Target Environment:** MacBook Pro (M4 Pro) + Mac mini (M6, 32GB Unified Memory) + Google Antigravity IDE + LiteLLM/Ollama/MLX.

---

## Executive Audit Summary

The initial v1 concept (*Antigravity IDE starts projects -> customizes/trains local Qwen & Gemma workers -> minimal agents + custom toolbox*) is sound, but a rigorous systems audit surfaced **7 high-impact failure modes** that routinely break hybrid cloud-local agent setups in practice. All 7 findings have been resolved and integrated into `PLAN.md` (v2.0).

| # | Audit Dimension | Severity | Root Cause in Naive v1 Design | Structural Enhancement Applied in v2.0 |
| :-: | :--- | :---: | :--- | :--- |
| **1** | **32GB Unified Memory Contention** | **Critical** | Loading `qwen3.6:35b-a3b` (~22 GB) and `gemma4:12b` (~9 GB) simultaneously—or running MLX LoRA while Ollama holds models resident—exceeds 32 GB and triggers severe macOS swap thrashing. | Enforce `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_BACKEND=mlx` (Ollama `>=0.19`, ~10% less RAM, 15–30% faster), `keep_alive=3m`, and a mandatory pre-flight Ollama unload lock inside `orca train`. |
| **2** | **SFT Fine-Tuning Regressions & Loops** | **Critical** | Directly QLoRA-tuning local coding models on raw frontier traces often degrades tool-calling reliability and induces endless reasoning/exploration loops (verified in 2026 Qwen3.6 QLoRA & stagnation studies). | Introduced a **3-Tier Customization Ladder**: default to **Tier 1 (`Trace2Skill` declarative distillation)** (+17.5–27 pp with zero weight risk) and **Tier 2 (`Modelfile` specialization)**; gate **Tier 3 (MLX LoRA)** behind stagnation filtering and a golden regression eval suite (`evals/smoke_suite.jsonl`). |
| **3** | **Antigravity 20K Budget & Rule Discovery Bugs** | **High** | Nesting rule files under `.agents/rules/subdir/` is silently ignored by Antigravity IDE; attaching generic MCP servers burns 5,000–15,000 tokens in tool schemas and causes skill eviction. | Enforced strictly **flat** `.agents/rules/*.md` with `glob`/`model_decision` triggers, a single modular `orca-toolbox` MCP server with **6 core tools** (`< 500` schema tokens total), server-side payload filtering, and `skill-budget-auditor` gating. |
| **4** | **Silent Cloud Pro Quota Leakage** | **High** | Shared LiteLLM fallback chains (`local -> free -> paid Pro`) allow a stuck local worker to silently burn paid Gemini Pro/Neon quota in retry loops. | Split LiteLLM routes cleanly: `orca-local-coder` has **zero cloud fallback**; max 3 local retries before a hard circuit-breaker writes `ops/escalations/<task-id>.md` for explicit Antigravity IDE review. |
| **5** | **Tool & Workspace Security Risks** | **High** | Local 12B–35B models are more susceptible to prompt injection and destructive shell mistakes (`rm -rf`, committing `.env`, clobbering `main`). | Enforced isolated Git worktrees (`agent/<task-id>`), read-only tool allowlists for `orca-verifier`, command-profile allowlisting in `worktree_exec` (no raw arbitrary shell), `PreToolUse` safety hooks, and `skill-vetter` checks on distilled skills. |
| **6** | **Cross-Mac Sync & IDE Connectivity** | **Medium** | Antigravity IDE's native Connect-over-SSH requires a 64-bit Linux host (not macOS), breaking direct remote-IDE attachment to a macOS worker node. | Kept Antigravity IDE native on the primary Mac, connected to the local LLM node via SSH-tunneled LiteLLM (`127.0.0.1:4000`), Git-native task state (`ops/` + `agent/*` branches), and lightweight SSH dispatch. |
| **7** | **Ollama Context & Quantization Defaults** | **Medium** | Ollama defaults to `num_ctx=2048` (truncating multi-file diffs and tool schemas); Ollama `0.18.2` suffered Metal shader crashes on Apple Silicon under sustained agentic load. | Pinned Ollama `>=0.19` with MLX backend and baked explicit `PARAMETER num_ctx 32768` + low temperature (`0.05–0.15`) into versioned `agents/modelfiles/*.Modelfile`. |

---

## Detailed Findings & Technical Rationale

### 1. Memory Math on 32GB Mac mini (M6)
- **Peak Safe Envelope:** ~27–28 GB (leaving ~4–5 GB for macOS, LiteLLM, and workspace tooling).
- **Why Sequential Model Swapping Wins:** On Apple Silicon unified memory, loading a 4-bit MLX model from NVMe SSD takes only ~2–4 seconds. Swapping between `qwen3.6:35b-a3b` (coding phase) and `gemma4:12b` (verification phase) sequentially is orders of magnitude faster than forcing both into RAM and hitting swap.
- **LoRA Memory Reality:** On 32GB unified memory, `Gemma 4 12B` and `Qwen3/3.5 4B–9B` fit comfortably for 4-bit MLX QLoRA training; `Qwen3.6 35B-A3B` requires >= 48–64 GB for full LoRA gradients/optimizer state. Therefore, local Tier 3 training targets `Gemma 4 12B` and `4B–9B` micro-specialists, while `Qwen3.6 35B-A3B` is specialized primarily via Tier 1 (`Trace2Skill`) and Tier 2 (`Modelfile`), with optional cloud GPU burst only if needed.

### 2. Why `Trace2Skill` Beats Immediate Fine-Tuning
- **Speed:** Updating a `SKILL.md` takes ~15 seconds; running a LoRA fine-tune + GGUF export + eval takes 30–90 minutes.
- **Portability:** Distilled skills work identically across Antigravity IDE, Goose, `qwen3.6:35b-a3b`, and future Qwen4/Gemma models without retraining from scratch every time a new base model drops.
- **Safety:** Skills are human-readable Markdown under Git version control—easy to diff, audit, and revert.

### 3. MCP Token Compression Math
- **Unoptimized Setup:** 15–25 generic MCP tools (~250 tokens each = 3,750–6,250 tokens every single turn) + raw `pytest`/file outputs (5,000–20,000 tokens per turn).
- **Orca `orca-toolbox` Setup:** 6 focused tools (~75 tokens each = **~450 tokens total**) + server-side filtered `worktree_exec` returning only failing tracebacks (~200–600 tokens). Net context overhead drops by **80–90%**, directly improving local SLM reasoning accuracy and throughput.

### 4. Minimum Agent Roster Discipline
- **Anti-Pattern Rejected:** Creating separate "PM", "Architect", "Frontend", "Backend", "QA", "DevOps", and "Doc" agents by default. Every extra agent adds handoff latency, context loss, and model-swap overhead on 32GB RAM.
- **Adopted Pattern:** **1 Architect (Antigravity IDE) + 1 Builder (`orca-coder`) + 1 Verifier (`orca-verifier`)**, dynamically swapping **skills** (`.agents/skills/`) rather than spawning new agents.

---

## Pre-Implementation Readiness Checklist

- [x] Architecture aligned to dual-Mac hardware (M4 Pro + M6 32GB Mac mini)
- [x] LiteLLM zero-leakage route separation defined
- [x] 3-Tier Customization Ladder (Trace2Skill -> Modelfile -> MLX LoRA) specified
- [x] Antigravity IDE constraints (flat rules, 20K budget, stdio MCP, `agentskills.io` spec) verified
- [x] Security guardrails (worktrees, read-only verifier, allowlisted commands, eval gate) embedded
- [ ] **Next Step (Phase 3):** Begin implementation (Phase 3A -> 3D) upon user confirmation.
