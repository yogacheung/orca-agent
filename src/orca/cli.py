"""Unified Orca-Agent CLI (`orca`)."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any

from dataclasses import asdict

from orca.budget import audit_workspace_budget
from orca.config import (
    LocalSettings,
    detect_default_local_settings,
    load_local_settings,
    write_local_settings,
)
from orca.mcp_http import build_antigravity_connect_config, generate_mcp_token, serve_http_forever
from orca.mcp_server import OrcaMCPServer
from orca.runner import dispatch_local_worker
from orca.task_queue import ensure_ops_dirs, list_tasks
from orca.training.dataset_builder import build_sft_dataset
from orca.training.mlx_trainer import compile_project_modelfiles, run_mlx_lora
from orca.training.trace2skill import distill_to_skill


def init_project(target_dir: Path, project_name: str, template_root: Path) -> dict[str, Any]:
    """Scaffold a minimal Orca-Agent + Antigravity IDE workspace for a new project."""
    target = target_dir.resolve()
    target.mkdir(parents=True, exist_ok=True)
    ensure_ops_dirs(target)
    (target / "config").mkdir(parents=True, exist_ok=True)
    (target / ".agents" / "rules").mkdir(parents=True, exist_ok=True)
    (target / ".agents" / "skills").mkdir(parents=True, exist_ok=True)
    (target / "agents").mkdir(parents=True, exist_ok=True)

    copied: list[str] = []
    files_to_copy = [
        ("AGENTS.md", "AGENTS.md"),
        (".agents/mcp_config.json", ".agents/mcp_config.json"),
        (".agents/rules/routing-policy.md", ".agents/rules/routing-policy.md"),
        (".agents/rules/safety-guardrails.md", ".agents/rules/safety-guardrails.md"),
        ("config/toolbox.default.yaml", "config/toolbox.yaml"),
        ("config/local.example.yaml", "config/local.example.yaml"),
        ("agents/orca-coder.md", "agents/orca-coder.md"),
        ("agents/orca-verifier.md", "agents/orca-verifier.md"),
    ]
    for src_rel, dst_rel in files_to_copy:
        src = template_root / src_rel
        dst = target / dst_rel
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(dst_rel)

    spec_path = target / "PROJECT_SPEC.md"
    if not spec_path.exists():
        spec_path.write_text(
            f"# {project_name} — Project Spec\n\n"
            "## Goal\n_(Fill during Antigravity IDE kickoff)_\n\n"
            "## Minimum Agent Roster\n- `orca-architect` (Antigravity IDE Pro — Kickoff & Escalation)\n"
            "- `orca-coder` (Local `qwen3.6:35b-a3b`)\n"
            "- `orca-verifier` (Local `gemma4:12b`)\n\n"
            "## Acceptance Criteria\n- [ ] Unit tests pass via `worktree_exec(cmd_profile='test')`\n",
            encoding="utf-8",
        )
        copied.append("PROJECT_SPEC.md")

    return {"initialized": str(target), "project_name": project_name, "created_files": copied}


def run_eval_suite(workspace: Path, suite_path: Path) -> dict[str, Any]:
    """Validate golden eval suite structure and report case counts."""
    if not suite_path.is_file():
        raise FileNotFoundError(f"Eval suite not found: {suite_path}")
    cases = [
        json.loads(line)
        for line in suite_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_role: dict[str, int] = {}
    for case in cases:
        role = str(case.get("role", "unknown"))
        by_role[role] = by_role.get(role, 0) + 1
    return {
        "suite": str(suite_path.relative_to(workspace) if suite_path.is_relative_to(workspace) else suite_path),
        "total_cases": len(cases),
        "by_role": by_role,
        "ready": len(cases) > 0,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="orca", description="Orca-Agent hybrid cloud-local orchestration CLI.")
    p.add_argument("--workspace", default=".", help="Workspace root directory.")
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Scaffold a new Orca project workspace.")
    p_init.add_argument("target", help="Target project directory.")
    p_init.add_argument("--name", default=None, help="Project name (defaults to directory name).")

    p_setup = sub.add_parser("setup", help="Create gitignored config/local.yaml for this machine.")
    p_setup.add_argument("--auto", action="store_true", help="Auto-detect host name and RAM.")
    p_setup.add_argument("--host", default=None)
    p_setup.add_argument("--ssh-alias", default=None)
    p_setup.add_argument("--ram-gb", type=int, default=None)
    p_setup.add_argument("--litellm-url", default=None)
    p_setup.add_argument("--ollama-url", default=None)
    p_setup.add_argument("--coder-model", default=None)
    p_setup.add_argument("--verifier-model", default=None)
    p_setup.add_argument("--litellm-config-path", default=None)
    p_setup.add_argument("--skills-repo-path", default=None)
    p_setup.add_argument("--force", action="store_true", help="Overwrite existing config/local.yaml.")

    sub.add_parser("budget", help="Audit Antigravity 20K customization budget and flat rules.")
    sub.add_parser("status", help="Show ops/ task queue counts and budget health.")
    sub.add_parser("doctor", help="Check local.yaml, budget, and remote connectivity readiness.")

    p_srv = sub.add_parser("serve", help="Run Streamable HTTP MCP server for LAN/remote Antigravity IDEs.")
    p_srv.add_argument("--host", default=None, help="Bind address (defaults to config/local.yaml mcp_host).")
    p_srv.add_argument("--port", type=int, default=None, help="Bind port (defaults to config/local.yaml mcp_port).")
    p_srv.add_argument("--token-env", default="ORCA_MCP_TOKEN", help="Env var holding Bearer token.")
    p_srv.add_argument("--read-only", action="store_true", help="Restrict remote clients to read-only tools.")
    p_srv.add_argument("--generate-token", action="store_true", help="Print a fresh 32-byte Bearer token and exit.")

    p_cc = sub.add_parser("connect-config", help="Print Antigravity IDE mcp_config.json for local/ssh/lan/remote.")
    p_cc.add_argument("--mode", choices=["local", "ssh", "lan", "remote"], default="local")
    p_cc.add_argument("--url", default=None, help="Explicit Streamable HTTP /mcp URL for lan or remote mode.")

    p_disp = sub.add_parser("dispatch", help="Dispatch a task to local orca-coder.")
    p_disp.add_argument("task_id")
    p_disp.add_argument("--skills", nargs="*", default=[])
    p_disp.add_argument("--dry-run", action="store_true")

    p_ver = sub.add_parser("verify", help="Verify a task with local orca-verifier.")
    p_ver.add_argument("task_id")
    p_ver.add_argument("--dry-run", action="store_true")

    p_dist = sub.add_parser("distill", help="Tier 1 Trace2Skill distillation into SKILL.md.")
    p_dist.add_argument("--skill", required=True)
    p_dist.add_argument("--task", default=None)
    p_dist.add_argument("--dry-run", action="store_true")

    p_mf = sub.add_parser("build-modelfiles", help="Tier 2 compile project-scoped Ollama Modelfiles.")
    p_mf.add_argument("--project", required=True)

    p_ds = sub.add_parser("build-dataset", help="Tier 3 build stagnation-filtered MLX JSONL dataset.")
    p_ds.add_argument("--max-stagnation", type=float, default=0.35)

    p_tr = sub.add_parser("train", help="Tier 3 run 32GB-safe MLX LoRA training.")
    p_tr.add_argument("--base", default="mlx-community/gemma-4-12b-it-4bit")
    p_tr.add_argument("--iters", type=int, default=400)
    p_tr.add_argument("--dry-run", action="store_true")

    p_ev = sub.add_parser("eval", help="Validate golden regression eval suite.")
    p_ev.add_argument("--suite", default="evals/smoke_suite.jsonl")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    workspace = Path(args.workspace).resolve()

    if args.command == "init":
        target = Path(args.target)
        name = args.name or target.resolve().name
        res = init_project(target, name, template_root=workspace)
    elif args.command == "setup":
        cfg = detect_default_local_settings() if args.auto else load_local_settings(workspace)
        if args.host is not None:
            cfg.host = args.host
        if args.ssh_alias is not None:
            cfg.ssh_alias = args.ssh_alias
        if args.ram_gb is not None:
            cfg.unified_memory_gb = args.ram_gb
        if args.litellm_url is not None:
            cfg.litellm_url = args.litellm_url
        if args.ollama_url is not None:
            cfg.ollama_url = args.ollama_url
        if args.coder_model is not None:
            cfg.coder_model = args.coder_model
        if args.verifier_model is not None:
            cfg.verifier_model = args.verifier_model
        if args.litellm_config_path is not None:
            cfg.litellm_config_path = args.litellm_config_path
        if args.skills_repo_path is not None:
            cfg.skills_repo_path = args.skills_repo_path
        written = write_local_settings(workspace, cfg, overwrite=args.force)
        res = {"created": str(written.relative_to(workspace)), "gitignored": True, "settings": asdict(cfg)}
    elif args.command == "budget":
        server = OrcaMCPServer(workspace)
        rep = audit_workspace_budget(workspace, mcp_schemas=server.enabled_schemas())
        res = rep.to_dict()
    elif args.command == "status":
        server = OrcaMCPServer(workspace)
        rep = audit_workspace_budget(workspace, mcp_schemas=server.enabled_schemas())
        res = {"tasks": list_tasks(workspace), "budget": rep.to_dict()}
    elif args.command == "doctor":
        server = OrcaMCPServer(workspace)
        rep = audit_workspace_budget(workspace, mcp_schemas=server.enabled_schemas())
        local_cfg = load_local_settings(workspace)
        res = {
            "local_yaml_present": (workspace / "config" / "local.yaml").is_file(),
            "connection_mode": local_cfg.connection_mode,
            "mcp_bind": f"{local_cfg.mcp_host}:{local_cfg.mcp_port}",
            "host_ram_gb": local_cfg.unified_memory_gb,
            "max_local_lora_params_b": local_cfg.max_local_lora_params_b(),
            "budget_passed": rep.passed,
            "customization_tokens": rep.total_customization_tokens,
        }
    elif args.command == "serve":
        if args.generate_token:
            print(generate_mcp_token())
            return 0
        local_cfg = load_local_settings(workspace)
        serve_http_forever(
            workspace=workspace,
            host=args.host or local_cfg.mcp_host,
            port=args.port or local_cfg.mcp_port,
            token_env=args.token_env,
            read_only=args.read_only,
        )
        return 0
    elif args.command == "connect-config":
        local_cfg = load_local_settings(workspace)
        res = build_antigravity_connect_config(
            mode=args.mode,
            url=args.url or (local_cfg.remote_mcp_url or None),
            ssh_alias=local_cfg.ssh_alias or "<your-ssh-alias>",
            mcp_port=local_cfg.mcp_port,
        )
    elif args.command == "dispatch":
        res = dispatch_local_worker(workspace, "coder", args.task_id, args.skills, dry_run=args.dry_run).to_dict()
    elif args.command == "verify":
        res = dispatch_local_worker(workspace, "verifier", args.task_id, dry_run=args.dry_run).to_dict()
    elif args.command == "distill":
        res = distill_to_skill(workspace, args.skill, task_id=args.task, dry_run=args.dry_run)
    elif args.command == "build-modelfiles":
        res = {"modelfiles": compile_project_modelfiles(workspace, args.project)}
    elif args.command == "build-dataset":
        res = build_sft_dataset(workspace, max_stagnation=args.max_stagnation).to_dict()
    elif args.command == "train":
        res = run_mlx_lora(workspace, base_model=args.base, iters=args.iters, dry_run=args.dry_run)
    elif args.command == "eval":
        suite = Path(args.suite)
        if not suite.is_absolute():
            suite = workspace / suite
        res = run_eval_suite(workspace, suite)
    else:
        raise ValueError(f"Unknown command: {args.command}")

    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
