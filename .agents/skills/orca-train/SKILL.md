---
name: orca-train
description: "Tier 2 Ollama Modelfile compilation and Tier 3 eval-gated MLX LoRA fine-tuning for local Gemma/Qwen agents on 32GB Apple Silicon."
---
# Orca Tier 2 & Tier 3 Local Agent Customization

## Goal
Specialize local Ollama personas (`Modelfile`) for per-project speed and, when >= 150 verified traces exist, run eval-gated 4-bit MLX QLoRA fine-tuning safely on 32GB unified memory.

## Tier 2: Build Custom Ollama Modelfiles (Fast)
1. Run `python3 -m orca.cli build-modelfiles --project <name>` to compile `agents/modelfiles/orca-coder.Modelfile` and `orca-verifier.Modelfile` with `num_ctx 32768` and compact role contracts.
2. Register in Ollama: `ollama create orca-coder -f agents/modelfiles/orca-coder.Modelfile`.

## Tier 3: MLX LoRA Fine-Tuning (Eval-Gated)
1. **Build Dataset:** Run `python3 -m orca.cli build-dataset --min-traces 150`. Automatically applies Progress-Aware Stagnation Filtering (drops repetitive tool loops) and writes `traces/dataset/train.jsonl` + `valid.jsonl`.
2. **Train Safely:** Run `python3 -m orca.cli train --base mlx-community/gemma-4-12b-it-4bit --dry-run` first, then remove `--dry-run`.
   - Automatically sends `keep_alive: 0` to Ollama to unload resident models and free 32GB unified memory before launching `mlx_lm.lora`.
3. **Regression Gate:** Run `python3 -m orca.cli eval --suite evals/smoke_suite.jsonl`. Promote to LiteLLM only if pass@1 >= baseline and tool-call validity >= 98%.

## Constraints
- Never run `mlx_lm.lora` locally on 35B+ models on 32GB RAM; restrict local Tier 3 LoRA to <= 12B models (`Gemma 4 12B`, `Qwen3 4B–9B`).
