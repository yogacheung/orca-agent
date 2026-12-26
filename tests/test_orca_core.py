"""Core unit and integration tests for Orca-Agent (stdlib unittest; also pytest-compatible)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from orca.budget import audit_workspace_budget
from orca.cli import init_project
from orca.config import is_blocked_path, resolve_safe_path
from orca.mcp_server import OrcaMCPServer
from orca.training.dataset_builder import build_sft_dataset, stagnation_score
from orca.training.mlx_trainer import run_mlx_lora
from orca.training.trace2skill import distill_to_skill
from orca.training.trace_collector import record_trace, scrub_secrets

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestOrcaCore(unittest.TestCase):
    def test_repo_budget_passes_under_recommended_ceiling(self) -> None:
        server = OrcaMCPServer(REPO_ROOT)
        report = audit_workspace_budget(REPO_ROOT, mcp_schemas=server.enabled_schemas())
        self.assertTrue(report.passed, f"Budget errors: {report.errors}")
        self.assertEqual(report.errors, [])
        self.assertEqual(report.skills_count, 4)
        self.assertEqual(report.rules_count, 3)
        self.assertLess(report.mcp_schema_tokens, 650)
        self.assertLess(report.total_customization_tokens, 3000)

    def test_nested_rule_is_flagged_as_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            nested = tmp_path / ".agents" / "rules" / "nested" / "bad.md"
            nested.parent.mkdir(parents=True)
            nested.write_text("---\ntrigger: always_on\n---\n# Bad\n", encoding="utf-8")
            report = audit_workspace_budget(tmp_path)
            self.assertFalse(report.passed)
            self.assertTrue(any("Nested rule ignored" in e for e in report.errors))

    def test_path_safety_and_secret_scrubbing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            with self.assertRaises(ValueError):
                resolve_safe_path(tmp_path, "../../etc/passwd")
        self.assertTrue(is_blocked_path(".env.local"))
        self.assertTrue(is_blocked_path("keys/id_ed25519"))
        self.assertFalse(is_blocked_path("src/orca/cli.py"))

        dummy_key = "sk-" + ("a1b2c3d4" * 3)
        dummy_jwt = "Bearer " + ("eyJhbGciOiJIUzI1NiJ9" + "abc")
        raw = f"export API_KEY={dummy_key} {dummy_jwt}"
        cleaned = scrub_secrets(raw)
        self.assertNotIn(dummy_key, cleaned)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", cleaned)
        self.assertIn("[REDACTED_SECRET]", cleaned)

    def test_mcp_server_handshake_and_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            init_project(tmp_path, "demo-proj", template_root=REPO_ROOT)
            server = OrcaMCPServer(tmp_path)

            init_resp = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            self.assertIsNotNone(init_resp)
            assert init_resp is not None
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "orca-toolbox")

            list_resp = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            self.assertIsNotNone(list_resp)
            assert list_resp is not None
            tool_names = [t["name"] for t in list_resp["result"]["tools"]]
            self.assertEqual(len(tool_names), 6)
            self.assertIn("delegate_local", tool_names)

            create_resp = server.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "task_queue",
                        "arguments": {
                            "action": "create",
                            "task_id": "T-001",
                            "payload": {"title": "Add parser", "body": "Implement parser."},
                        },
                    },
                }
            )
            self.assertIsNotNone(create_resp)
            assert create_resp is not None
            self.assertFalse(create_resp["result"]["isError"])
            self.assertTrue((tmp_path / "ops" / "backlog" / "T-001.md").is_file())

    def test_trace2skill_distillation_and_dataset_stagnation_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            skill_md = tmp_path / ".agents" / "skills" / "demo-skill" / "SKILL.md"
            skill_md.parent.mkdir(parents=True)
            skill_md.write_text(
                "---\nname: demo-skill\ndescription: Demo skill.\n---\n# Demo\n",
                encoding="utf-8",
            )

            record_trace(
                tmp_path,
                task_id="T-010",
                outcome="approved",
                notes="Always pass --tb=short to pytest for compact error output.",
                skill="demo-skill",
                messages=[
                    {"role": "user", "content": "Run unit tests."},
                    {"role": "assistant", "content": "Running worktree_exec with test profile now."},
                ],
                tool_calls=[{"name": "worktree_exec", "args": {"cmd_profile": "test"}}],
            )
            record_trace(
                tmp_path,
                task_id="T-011",
                outcome="approved",
                notes="Stagnant loop example.",
                skill="demo-skill",
                messages=[
                    {"role": "user", "content": "Fix bug."},
                    {"role": "assistant", "content": "Retrying..."},
                ],
                tool_calls=[
                    {"name": "worktree_exec", "args": {"cmd_profile": "test"}},
                    {"name": "worktree_exec", "args": {"cmd_profile": "test"}},
                    {"name": "worktree_exec", "args": {"cmd_profile": "test"}},
                    {"name": "worktree_exec", "args": {"cmd_profile": "test"}},
                ],
            )

            dist = distill_to_skill(tmp_path, "demo-skill", task_id="T-010")
            self.assertTrue(dist["updated"])
            self.assertEqual(dist["lessons_added"], 1)
            self.assertIn("--tb=short", skill_md.read_text(encoding="utf-8"))

            self.assertGreater(
                stagnation_score([{"role": "assistant", "content": "ok"}], [{"a": 1}, {"a": 1}, {"a": 1}]),
                0.35,
            )
            ds = build_sft_dataset(tmp_path)
            self.assertEqual(ds.total_traces, 2)
            self.assertEqual(ds.accepted_examples, 1)
            self.assertEqual(ds.dropped_stagnant, 1)

    def test_mlx_trainer_enforces_32gb_ram_guardrail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            with self.assertRaisesRegex(ValueError, "Refusing local MLX LoRA"):
                run_mlx_lora(tmp_path, base_model="mlx-community/Qwen3.6-35B-A3B-4bit", dry_run=True)

            res = run_mlx_lora(tmp_path, base_model="mlx-community/gemma-4-12b-it-4bit", dry_run=True)
            self.assertTrue(res["dry_run"])
            self.assertEqual(res["estimated_params_b"], 12.0)

    def test_local_settings_setup_and_override(self) -> None:
        from orca.config import LocalSettings, load_local_settings, write_local_settings

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            custom = LocalSettings(
                host="dev-box.local",
                unified_memory_gb=64,
                coder_route="custom-coder",
            )
            written = write_local_settings(tmp_path, custom)
            self.assertTrue(written.is_file())

            loaded = load_local_settings(tmp_path)
            self.assertEqual(loaded.host, "dev-box.local")
            self.assertEqual(loaded.unified_memory_gb, 64)
            self.assertEqual(loaded.max_local_lora_params_b(), 35.0)
            self.assertEqual(loaded.coder_route, "custom-coder")

    def test_http_mcp_security_and_connect_configs(self) -> None:
        from orca.mcp_http import (
            build_antigravity_connect_config,
            generate_mcp_token,
            validate_bind_security,
        )

        # Fail closed on non-loopback bind without token
        with self.assertRaisesRegex(ValueError, "Refusing to bind non-loopback"):
            validate_bind_security("0.0.0.0", None)
        with self.assertRaisesRegex(ValueError, "Refusing to bind non-loopback"):
            validate_bind_security("0.0.0.0", "too-short")

        token = generate_mcp_token()
        self.assertGreaterEqual(len(token), 32)
        validate_bind_security("0.0.0.0", token)

        ssh_cfg = build_antigravity_connect_config("ssh", ssh_alias="my-node", mcp_port=8765)
        self.assertIn("ssh -N -L 4000:127.0.0.1:4000 -L 8765:127.0.0.1:8765 my-node", ssh_cfg["tunnel_command"])
        self.assertIn("serverUrl", ssh_cfg["mcp_config"]["mcpServers"]["orca-toolbox-remote"])

        remote_cfg = build_antigravity_connect_config("remote", url="https://orca.example.com/mcp")
        self.assertEqual(
            remote_cfg["mcp_config"]["mcpServers"]["orca-toolbox-remote"]["serverUrl"],
            "https://orca.example.com/mcp",
        )

    def test_security_hardening_git_ref_skill_traversal_and_symlinks(self) -> None:
        from orca.config import is_blocked_path, validate_skill_name
        from orca.mcp_http import validate_bind_security
        from orca.mcp_server import build_repo_map
        from orca.worktree import validate_git_ref

        for bad_ref in ("--output=/tmp/pwn", "-n", "main..evil", "HEAD;id", ""):
            with self.assertRaises(ValueError):
                validate_git_ref(bad_ref)
        self.assertEqual(validate_git_ref("agent/T-001"), "agent/T-001")

        for bad_skill in ("../../etc", "../secret", "UpperCase", "a/b"):
            with self.assertRaises(ValueError):
                validate_skill_name(bad_skill)
        self.assertEqual(validate_skill_name("orca-kickoff"), "orca-kickoff")

        with self.assertRaises(ValueError):
            validate_bind_security("", None)

        self.assertTrue(is_blocked_path("config/local.yaml"))
        self.assertFalse(is_blocked_path("config/local.example.yaml"))

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            ws.mkdir()
            outside = Path(tmp) / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            (ws / "safe.py").write_text("x = 1\n", encoding="utf-8")
            (ws / "escape.txt").symlink_to(outside)
            rmap = build_repo_map(ws)
            self.assertIn("safe.py", rmap["entries"])
            self.assertNotIn("escape.txt", rmap["entries"])


if __name__ == "__main__":
    unittest.main()
