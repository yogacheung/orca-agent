---
trigger: glob
globs: "**/*.py"
description: "Python 3.11+ coding standards, typing, and MCP stdio hygiene for Orca-Agent."
---
# Python Standards

- Target Python 3.11+ with explicit type annotations and `from __future__ import annotations`.
- Prefer standard library modules in `src/orca/` so the core runtime and MCP server operate with zero mandatory third-party installs.
- **MCP Stdio Hygiene:** Never write logs, debug prints, or warnings to `stdout` inside `mcp_server.py` (all diagnostics must go to `stderr`); `stdout` is strictly reserved for JSON-RPC frames.
- Keep helper functions atomic and unit-testable under `tests/`.
- Never hardcode secrets, API keys, or absolute user home paths; read from environment variables or workspace-relative paths.
