"""Antigravity 20,000-token customization budget auditor and rule validator."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

ANTIGRAVITY_CUSTOMIZATION_BUDGET = 20_000
ORCA_RECOMMENDED_CEILING = 3_000
MAX_SKILL_LINES = 500
MAX_SKILL_DESCRIPTION_CHARS = 1_024

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


@dataclass(slots=True)
class BudgetReport:
    workspace: str
    skills_count: int = 0
    skills_index_tokens: int = 0
    rules_count: int = 0
    rules_tokens: int = 0
    agents_md_tokens: int = 0
    mcp_schema_tokens: int = 0
    total_customization_tokens: int = 0
    budget_limit: int = ANTIGRAVITY_CUSTOMIZATION_BUDGET
    recommended_ceiling: int = ORCA_RECOMMENDED_CEILING
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.errors and self.total_customization_tokens <= self.budget_limit

    def to_dict(self) -> dict[str, object]:
        return {
            "workspace": self.workspace,
            "passed": self.passed,
            "skills_count": self.skills_count,
            "skills_index_tokens": self.skills_index_tokens,
            "rules_count": self.rules_count,
            "rules_tokens": self.rules_tokens,
            "agents_md_tokens": self.agents_md_tokens,
            "mcp_schema_tokens": self.mcp_schema_tokens,
            "total_customization_tokens": self.total_customization_tokens,
            "budget_pct": round((self.total_customization_tokens / self.budget_limit) * 100, 2),
            "recommended_ceiling": self.recommended_ceiling,
            "warnings": self.warnings,
            "errors": self.errors,
        }


def estimate_tokens(text: str) -> int:
    """Fast, deterministic token estimate (~4 chars/token)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def parse_frontmatter(text: str) -> dict[str, str]:
    """Extract simple key: value pairs from leading YAML frontmatter."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}
    data: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        data[k.strip()] = v.strip().strip('"').strip("'")
    return data


def audit_workspace_budget(workspace: Path, mcp_schemas: list[dict[str, object]] | None = None) -> BudgetReport:
    """Audit Antigravity workspace skills, flat rules, AGENTS.md, and MCP tool schema tokens."""
    report = BudgetReport(workspace=str(workspace))

    # 1. Root AGENTS.md
    agents_md = workspace / "AGENTS.md"
    if agents_md.is_file():
        content = agents_md.read_text(encoding="utf-8")
        report.agents_md_tokens = estimate_tokens(content)
        if report.agents_md_tokens > 1_000:
            report.warnings.append(
                f"AGENTS.md is {report.agents_md_tokens} tokens (recommended <= 800 tokens)."
            )

    # 2. Flat rules check (.agents/rules/*.md)
    rules_dir = workspace / ".agents" / "rules"
    if rules_dir.is_dir():
        for entry in sorted(rules_dir.rglob("*.md")):
            rel = entry.relative_to(rules_dir)
            if len(rel.parts) > 1:
                report.errors.append(
                    f"Nested rule ignored by Antigravity unless registered: .agents/rules/{rel}"
                )
                continue
            text = entry.read_text(encoding="utf-8")
            fm = parse_frontmatter(text)
            trigger = fm.get("trigger", "")
            if trigger not in {"always_on", "model_decision", "glob", "manual"}:
                report.errors.append(
                    f"Rule .agents/rules/{rel} missing valid YAML frontmatter 'trigger'."
                )
            report.rules_count += 1
            if trigger == "always_on":
                report.rules_tokens += estimate_tokens(text)
            else:
                # Progressive disclosure: only path + description count upfront
                report.rules_tokens += estimate_tokens(f"{rel} {fm.get('description', '')}")

    # 3. Skills check (.agents/skills/<name>/SKILL.md)
    skills_dir = workspace / ".agents" / "skills"
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            folder_name = skill_md.parent.name
            text = skill_md.read_text(encoding="utf-8")
            lines = text.splitlines()
            fm = parse_frontmatter(text)
            name = fm.get("name", "")
            desc = fm.get("description", "")

            if name != folder_name:
                report.errors.append(
                    f"Skill name mismatch: folder '{folder_name}' vs frontmatter name '{name}'."
                )
            if not desc:
                report.errors.append(f"Skill '{folder_name}' is missing frontmatter description.")
            elif len(desc) > MAX_SKILL_DESCRIPTION_CHARS:
                report.warnings.append(
                    f"Skill '{folder_name}' description exceeds {MAX_SKILL_DESCRIPTION_CHARS} chars."
                )
            if len(lines) > MAX_SKILL_LINES:
                report.warnings.append(
                    f"Skill '{folder_name}' has {len(lines)} lines (recommended <= {MAX_SKILL_LINES})."
                )

            report.skills_count += 1
            # Antigravity indexes name, path, and description toward the 20K customization budget
            index_entry = f"{name} {skill_md.relative_to(workspace)} {desc}"
            report.skills_index_tokens += estimate_tokens(index_entry)

    # 4. MCP tool schema tokens
    if mcp_schemas:
        report.mcp_schema_tokens = estimate_tokens(json.dumps(mcp_schemas, separators=(",", ":")))

    report.total_customization_tokens = report.skills_index_tokens + report.mcp_schema_tokens
    if report.total_customization_tokens > report.recommended_ceiling:
        report.warnings.append(
            f"Customization overhead ({report.total_customization_tokens} tokens) exceeds "
            f"Orca recommended ceiling ({report.recommended_ceiling} tokens)."
        )
    if report.total_customization_tokens > report.budget_limit:
        report.errors.append(
            f"Customization overhead ({report.total_customization_tokens} tokens) exceeds "
            f"Antigravity 20,000-token budget."
        )

    return report
