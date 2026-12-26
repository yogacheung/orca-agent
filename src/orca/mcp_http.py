"""Streamable HTTP transport for `orca-toolbox` MCP server (LAN & remote Antigravity IDE access).

Implements MCP Streamable HTTP (`POST /mcp`, `GET /health`, `DELETE /mcp`) using pure stdlib
`ThreadingHTTPServer` with fail-closed security defaults:
  - Non-loopback binds refuse to start without a Bearer token (>= 24 chars).
  - Constant-time Bearer token verification (`hmac.compare_digest`).
  - Browser Origin header check via `urllib.parse.urlparse` (DNS-rebinding protection).
  - Per-IP sliding-window rate limiting (60 req/min default) and 15s socket timeout.
  - 1 MiB request body cap and minimal unauthenticated /health response.
  - Optional `--read-only` mode restricting exposed/callable tools.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
import threading
import time
from collections import defaultdict, deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from orca.mcp_server import OrcaMCPServer

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
READ_ONLY_TOOLS = {"repo_map", "diff_summary"}
MAX_BODY_BYTES = 1_048_576  # 1 MiB
MIN_TOKEN_LEN = 24
DEFAULT_RATE_LIMIT_PER_MIN = 60
SOCKET_TIMEOUT_SEC = 15.0


def generate_mcp_token() -> str:
    """Generate a URL-safe 32-byte random Bearer token for remote MCP access."""
    return secrets.token_urlsafe(32)


def validate_bind_security(host: str, token: str | None) -> None:
    """Fail closed: refuse to expose non-loopback interface without a strong Bearer token."""
    if host not in LOOPBACK_HOSTS:
        if not token or len(token) < MIN_TOKEN_LEN:
            raise ValueError(
                f"Refusing to bind non-loopback host '{host}' without a Bearer token "
                f"(>= {MIN_TOKEN_LEN} chars). Set ORCA_MCP_TOKEN or pass --token-env."
            )


def build_antigravity_connect_config(
    mode: str,
    url: str | None = None,
    ssh_alias: str = "<your-ssh-alias>",
    mcp_port: int = 8765,
    litellm_port: int = 4000,
) -> dict[str, Any]:
    """Generate ready-to-use Antigravity IDE mcp_config.json and transport instructions."""
    if mode == "local":
        return {
            "mode": "local",
            "transport": "stdio",
            "mcp_config": {
                "mcpServers": {
                    "orca-toolbox": {
                        "command": "python3",
                        "args": ["-m", "orca.mcp_server", "--workspace", "."],
                        "env": {"PYTHONPATH": "src"},
                        "timeoutSeconds": 300,
                    }
                }
            },
        }

    if mode == "ssh":
        scheme = "http"
        endpoint = url or f"{scheme}://127.0.0.1:{mcp_port}/mcp"
        return {
            "mode": "ssh",
            "transport": "streamable-http-over-ssh-tunnel",
            "tunnel_command": (
                f"ssh -N -L {litellm_port}:127.0.0.1:{litellm_port} "
                f"-L {mcp_port}:127.0.0.1:{mcp_port} {ssh_alias}"
            ),
            "mcp_config": {
                "mcpServers": {
                    "orca-toolbox-remote": {
                        "serverUrl": endpoint,
                        "headers": {"Authorization": "Bearer ${ORCA_MCP_TOKEN}"},
                        "timeoutSeconds": 300,
                    }
                }
            },
        }

    if mode in {"lan", "remote"}:
        endpoint = url or (
            "<https-tunnel-url>/mcp" if mode == "remote" else f"<http-lan-host>:{mcp_port}/mcp"
        )
        notes = (
            "Terminate TLS with Tailscale Serve or Cloudflare Tunnel; never expose raw HTTP publicly."
            if mode == "remote"
            else "Start host with `ORCA_MCP_TOKEN=... orca serve --host 0.0.0.0`."
        )
        return {
            "mode": mode,
            "transport": "streamable-http",
            "security_note": notes,
            "mcp_config": {
                "mcpServers": {
                    "orca-toolbox-remote": {
                        "serverUrl": endpoint,
                        "headers": {"Authorization": "Bearer ${ORCA_MCP_TOKEN}"},
                        "timeoutSeconds": 300,
                    }
                }
            },
        }

    raise ValueError(f"Unsupported mode '{mode}'. Choose from: local, ssh, lan, remote.")


class StreamableHTTPMCPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying OrcaMCPServer state and security controls."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        mcp_server: OrcaMCPServer,
        bearer_token: str | None = None,
        read_only: bool = False,
        allowed_origins: set[str] | None = None,
        rate_limit_per_min: int = DEFAULT_RATE_LIMIT_PER_MIN,
    ) -> None:
        self.mcp_server = mcp_server
        self.bearer_token = bearer_token or None
        self.read_only = read_only
        self.allowed_origins = allowed_origins or set()
        self.rate_limit_per_min = rate_limit_per_min
        self._rate_lock = threading.Lock()
        self._rate_buckets: dict[str, deque[float]] = defaultdict(deque)
        super().__init__(server_address, _MCPHTTPHandler)

    def allow_request(self, client_ip: str) -> bool:
        now = time.monotonic()
        cutoff = now - 60.0
        with self._rate_lock:
            bucket = self._rate_buckets[client_ip]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.rate_limit_per_min:
                return False
            bucket.append(now)
            return True


class _MCPHTTPHandler(BaseHTTPRequestHandler):
    server: StreamableHTTPMCPServer  # type: ignore[assignment]
    timeout = SOCKET_TIMEOUT_SEC

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[orca-mcp-http] {self.address_string()} - {format % args}\n")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _check_rate_limit(self) -> bool:
        client_ip = self.client_address[0] if self.client_address else "unknown"
        if not self.server.allow_request(client_ip):
            self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Rate limit exceeded"})
            return False
        return True

    def _check_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        if origin in self.server.allowed_origins:
            return True
        parsed = urlparse(origin)
        if parsed.hostname in LOOPBACK_HOSTS:
            return True
        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Untrusted Origin header"})
        return False

    def _check_auth(self) -> bool:
        expected = self.server.bearer_token
        if not expected:
            return True
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Missing Bearer token"})
            return False
        provided = auth[7:].strip()
        if not hmac.compare_digest(provided, expected):
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid Bearer token"})
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Use POST /mcp or GET /health"})

    def do_DELETE(self) -> None:  # noqa: N802
        if self.path != "/mcp":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        if not self._check_rate_limit() or not self._check_origin() or not self._check_auth():
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/mcp":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint is POST /mcp"})
            return
        if not self._check_rate_limit() or not self._check_origin() or not self._check_auth():
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Payload empty or exceeds 1 MiB"})
            return

        raw = self.rfile.read(length)
        try:
            req = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON-RPC payload"})
            return

        if not isinstance(req, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON-RPC batching not supported"})
            return

        if self.server.read_only and req.get("method") == "tools/call":
            tool_name = str((req.get("params") or {}).get("name", ""))
            if tool_name not in READ_ONLY_TOOLS:
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "jsonrpc": "2.0",
                        "id": req.get("id"),
                        "error": {
                            "code": -32001,
                            "message": f"Tool '{tool_name}' blocked in read-only remote mode.",
                        },
                    },
                )
                return

        resp = self.server.mcp_server.handle_request(req)
        if resp is None:
            self.send_response(HTTPStatus.ACCEPTED)
            self.end_headers()
            return

        if self.server.read_only and req.get("method") == "tools/list" and "result" in resp:
            tools = resp["result"].get("tools", [])
            resp["result"]["tools"] = [t for t in tools if t.get("name") in READ_ONLY_TOOLS]

        self._send_json(HTTPStatus.OK, resp)


def create_http_mcp_server(
    workspace: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    bearer_token: str | None = None,
    read_only: bool = False,
    config_path: Path | None = None,
) -> StreamableHTTPMCPServer:
    """Validate security invariants and build a Streamable HTTP MCP server instance."""
    validate_bind_security(host, bearer_token)
    mcp = OrcaMCPServer(workspace=workspace, config_path=config_path)
    return StreamableHTTPMCPServer(
        server_address=(host, port),
        mcp_server=mcp,
        bearer_token=bearer_token,
        read_only=read_only,
    )


def serve_http_forever(
    workspace: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    token_env: str = "ORCA_MCP_TOKEN",
    read_only: bool = False,
    config_path: Path | None = None,
) -> None:
    """Run the Streamable HTTP MCP server until interrupted."""
    token = os.environ.get(token_env, "").strip() or None
    httpd = create_http_mcp_server(
        workspace=workspace,
        host=host,
        port=port,
        bearer_token=token,
        read_only=read_only,
        config_path=config_path,
    )
    sys.stderr.write(
        f"[orca-mcp-http] Listening on {host}:{port} (/mcp, /health) "
        f"[auth={'on' if token else 'off'}, read_only={read_only}]\n"
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
