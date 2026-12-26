"""Progress-aware stagnation-filtered SFT JSONL dataset builder for MLX LoRA."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orca.training.trace_collector import load_traces, scrub_secrets


@dataclass(slots=True)
class DatasetBuildResult:
    total_traces: int
    accepted_examples: int
    dropped_stagnant: int
    train_count: int
    valid_count: int
    train_path: str
    valid_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_traces": self.total_traces,
            "accepted_examples": self.accepted_examples,
            "dropped_stagnant": self.dropped_stagnant,
            "train_count": self.train_count,
            "valid_count": self.valid_count,
            "train_path": self.train_path,
            "valid_path": self.valid_path,
        }


def stagnation_score(messages: list[dict[str, str]], tool_calls: list[dict[str, Any]]) -> float:
    """Compute a 0.0-1.0 stagnation score (higher = repetitive loop or empty progress)."""
    if not messages:
        return 1.0
    assistant_turns = [m.get("content", "").strip() for m in messages if m.get("role") == "assistant"]
    if not assistant_turns:
        return 1.0
    empty_ratio = sum(1 for t in assistant_turns if len(t) < 8) / len(assistant_turns)

    # Detect repeated identical tool calls (classic small-model stagnation loop)
    repeat_ratio = 0.0
    if len(tool_calls) >= 2:
        sigs = [json.dumps(tc, sort_keys=True) for tc in tool_calls]
        unique = len(set(sigs))
        repeat_ratio = 1.0 - (unique / len(sigs))

    return round(min(1.0, (0.5 * empty_ratio) + (0.5 * repeat_ratio)), 3)


def build_sft_dataset(
    workspace: Path,
    out_dir: Path | None = None,
    max_stagnation: float = 0.35,
    valid_ratio: float = 0.1,
) -> DatasetBuildResult:
    """Convert approved traces into MLX-LM chat JSONL (train.jsonl + valid.jsonl)."""
    traces = load_traces(workspace, "approved")
    target_dir = out_dir or (workspace / "traces" / "dataset")
    target_dir.mkdir(parents=True, exist_ok=True)

    examples: list[dict[str, Any]] = []
    dropped = 0

    for rec in traces:
        msgs = rec.get("messages") or []
        tcalls = rec.get("tool_calls") or []
        score = stagnation_score(msgs, tcalls)
        if score > max_stagnation:
            dropped += 1
            continue
        clean_msgs = [
            {"role": str(m["role"]), "content": scrub_secrets(str(m["content"]))}
            for m in msgs
            if m.get("role") in {"system", "user", "assistant"} and str(m.get("content", "")).strip()
        ]
        if len(clean_msgs) < 2:
            dropped += 1
            continue
        examples.append({"messages": clean_msgs})

    if examples:
        valid_n = max(1, int(round(len(examples) * valid_ratio))) if len(examples) >= 2 else 0
        train_rows = examples[: len(examples) - valid_n] if valid_n else examples
        valid_rows = examples[len(examples) - valid_n :] if valid_n else []
    else:
        train_rows, valid_rows = [], []

    train_path = target_dir / "train.jsonl"
    valid_path = target_dir / "valid.jsonl"

    train_path.write_text(
        "\n".join(json.dumps(r) for r in train_rows) + ("\n" if train_rows else ""),
        encoding="utf-8",
    )
    valid_path.write_text(
        "\n".join(json.dumps(r) for r in valid_rows) + ("\n" if valid_rows else ""),
        encoding="utf-8",
    )

    return DatasetBuildResult(
        total_traces=len(traces),
        accepted_examples=len(examples),
        dropped_stagnant=dropped,
        train_count=len(train_rows),
        valid_count=len(valid_rows),
        train_path=str(train_path),
        valid_path=str(valid_path),
    )
