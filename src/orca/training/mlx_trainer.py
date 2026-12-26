"""Tier 2 Ollama Modelfile compiler and Tier 3 MLX LoRA runner with host-memory safety lock."""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from orca.config import load_local_settings

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
_PARAM_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[bB]\b")


def estimate_param_billions(model_name: str) -> float | None:
    match = _PARAM_SIZE_RE.search(model_name)
    return float(match.group(1)) if match else None


def unload_ollama_models(ollama_url: str | None = None) -> list[str]:
    """Unload any resident Ollama models (`keep_alive: 0`) before MLX training."""
    base = (ollama_url or os.environ.get("OLLAMA_API_BASE") or DEFAULT_OLLAMA_URL).rstrip("/")
    unloaded: list[str] = []
    try:
        with urllib.request.urlopen(f"{base}/api/ps", timeout=5) as resp:
            running = json.loads(resp.read().decode("utf-8")).get("models", [])
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return unloaded

    for item in running:
        name = item.get("name")
        if not name:
            continue
        payload = json.dumps({"model": name, "keep_alive": 0}).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10):
                unloaded.append(name)
        except urllib.error.URLError:
            continue
    return unloaded


def compile_project_modelfiles(workspace: Path, project_name: str) -> list[str]:
    """Generate project-scoped Tier 2 Ollama Modelfiles using local.yaml model picks."""
    local_cfg = load_local_settings(workspace)
    out_dir = workspace / "agents" / "modelfiles"
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    templates = {
        f"orca-coder-{project_name}.Modelfile": (
            f"FROM {local_cfg.coder_model}\n"
            "PARAMETER num_ctx 32768\n"
            "PARAMETER temperature 0.15\n"
            "PARAMETER repeat_penalty 1.05\n"
            f'SYSTEM """You are orca-coder for project {project_name}. '
            "Work strictly inside isolated agent/* worktrees, keep diffs minimal and typed, "
            'and run allowlisted test profiles before finishing."""\n'
        ),
        f"orca-verifier-{project_name}.Modelfile": (
            f"FROM {local_cfg.verifier_model}\n"
            "PARAMETER num_ctx 32768\n"
            "PARAMETER temperature 0.05\n"
            "PARAMETER repeat_penalty 1.05\n"
            f'SYSTEM """You are orca-verifier for project {project_name}. '
            "Operate read-only, check acceptance criteria and security guardrails, "
            'and emit concise JSON verdict APPROVED or CHANGES_REQUESTED."""\n'
        ),
    }

    for fname, body in templates.items():
        target = out_dir / fname
        target.write_text(body, encoding="utf-8")
        written.append(str(target.relative_to(workspace)))
    return written


def run_mlx_lora(
    workspace: Path,
    base_model: str,
    dataset_dir: Path | None = None,
    adapter_dir: Path | None = None,
    iters: int = 400,
    batch_size: int = 1,
    num_layers: int = 16,
    max_local_params_b: float | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Run 4-bit MLX LoRA fine-tuning with host-memory-aware guardrails from config/local.yaml."""
    local_cfg = load_local_settings(workspace)
    cap_b = max_local_params_b if max_local_params_b is not None else local_cfg.max_local_lora_params_b()
    params_b = estimate_param_billions(base_model)
    if params_b is not None and params_b > cap_b:
        raise ValueError(
            f"Refusing local MLX LoRA on {base_model} (~{params_b}B > {cap_b}B cap for {local_cfg.unified_memory_gb}GB RAM). "
            "Use Tier 1 Trace2Skill / Tier 2 Modelfile locally, or burst to a cloud GPU."
        )

    data_path = dataset_dir or (workspace / "traces" / "dataset")
    out_adapter = adapter_dir or (workspace / "adapters" / "latest")
    cmd = [
        "python3",
        "-m",
        "mlx_lm.lora",
        "--model",
        base_model,
        "--train",
        "--data",
        str(data_path),
        "--adapter-path",
        str(out_adapter),
        "--iters",
        str(iters),
        "--batch-size",
        str(batch_size),
        "--num-layers",
        str(num_layers),
    ]

    if dry_run:
        return {
            "dry_run": True,
            "base_model": base_model,
            "estimated_params_b": params_b,
            "host_ram_gb": local_cfg.unified_memory_gb,
            "max_local_params_b": cap_b,
            "command": cmd,
            "memory_guard": f"Will unload resident Ollama models at {local_cfg.ollama_url} before training.",
        }

    if not (data_path / "train.jsonl").is_file():
        raise FileNotFoundError(f"Missing dataset at {data_path / 'train.jsonl'}. Run `orca build-dataset` first.")

    unloaded = unload_ollama_models(local_cfg.ollama_url)
    out_adapter.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, cwd=str(workspace), capture_output=True, text=True, check=False)
    return {
        "dry_run": False,
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "unloaded_ollama_models": unloaded,
        "adapter_path": str(out_adapter),
        "stdout_tail": proc.stdout[-1500:],
        "stderr_tail": proc.stderr[-1500:],
    }
