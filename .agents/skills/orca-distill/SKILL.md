---
name: orca-distill
description: "Tier 1 Trace2Skill distillation: extract verified lessons from Antigravity IDE resolutions and local error traces into compact, reusable SKILL.md patches without weight fine-tuning."
---
# Orca Tier 1 Skill Distillation (`Trace2Skill`)

## Goal
Convert hard-won Antigravity IDE fixes and local worker failure patterns into declarative, portable `SKILL.md` rules that immediately boost local Qwen/Gemma accuracy without weight fine-tuning.

## Steps
1. **Log Trace:** Ensure the resolved task trace is recorded via `trace_log(task_id="T-XXX", outcome="approved", notes="...")`.
2. **Run Distiller:** Execute `python3 -m orca.cli distill --task T-XXX --skill <target-skill>` (or `--all-recent`).
   - Extracts failure mode, root cause, exact CLI/tool pattern, and negative constraints.
   - Emits a concise Markdown patch (`< 120` lines) under `.agents/skills/<target-skill>/SKILL.md`.
3. **Audit & Vet:** Run `python3 -m orca.cli budget` to verify the updated skill stays under the 500-line / 3,000-token workspace ceiling and contains no secrets or hardcoded home paths.

## Constraints
- Prefer Tier 1 `Trace2Skill` over Tier 3 LoRA fine-tuning whenever a failure is procedural, CLI-flag-related, or convention-based.
- Never copy raw `.env` values, credentials, or verbose stack traces verbatim into a `SKILL.md`.
