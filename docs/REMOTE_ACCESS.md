# Connecting Local & Remote Antigravity IDEs to Orca-Agent

Orca-Agent supports **4 connection topologies** so you can host local Qwen/Gemma workers on one machine (e.g., an Apple Silicon desktop/mini) and connect from **any other Antigravity IDE**—locally, over your home network, or from outside.

| Mode | When to Use | Transport | Security Model |
| :--- | :--- | :--- | :--- |
| **`local`** | Antigravity IDE runs on the same machine as `orca-toolbox` | `stdio` | Process-local, zero network ports |
| **`ssh`** | Another laptop/workstation on your home LAN (recommended for LAN) | SSH local port-forward to loopback | Encrypted SSH key auth, zero open LAN ports |
| **`lan`** | Multiple trusted machines on the same home Wi-Fi/LAN | Streamable HTTP (`POST /mcp`) | Mandatory Bearer token (`>= 24` chars) + Origin check |
| **`remote`** | Outside home network (campus, coffee shop, travel) | HTTPS Streamable HTTP via Tailscale Serve or Cloudflare Tunnel | TLS + Mandatory Bearer token + optional `--read-only` |

> **Antigravity IDE Transport Rule:** Antigravity supports **Local (`stdio`)** and **Remote (`Streamable HTTP`)** via `serverUrl`. Legacy HTTP+SSE (`sseUrl`) is not supported, and remote endpoints outside loopback must use **HTTPS**.

---

## Mode 1: Same Machine (`local` — `stdio`)
Already configured via `.agents/mcp_config.json`. Print a fresh snippet anytime:
```bash
PYTHONPATH=src python3 -m orca.cli connect-config --mode local
```

---

## Mode 2: Home Network via SSH Tunnel (`ssh` — Recommended for LAN)
No open LAN ports and no VPN overhead.

1. **On the LLM Host Node** (stays bound to loopback `127.0.0.1`):
   ```bash
   export ORCA_MCP_TOKEN="$(PYTHONPATH=src python3 -m orca.cli serve --generate-token)"
   PYTHONPATH=src python3 -m orca.cli serve --host 127.0.0.1 --port 8765
   ```
2. **On Your Remote Laptop (running Antigravity IDE):**
   ```bash
   ssh -N -L 4000:127.0.0.1:4000 -L 8765:127.0.0.1:8765 <your-ssh-alias>
   ```
3. **Generate Antigravity IDE `mcp_config.json`:**
   ```bash
   PYTHONPATH=src python3 -m orca.cli connect-config --mode ssh
   ```

---

## Mode 3: Direct Home LAN (`lan` — Authenticated Streamable HTTP)
`orca serve` **fails closed** and refuses to bind `0.0.0.0` unless `ORCA_MCP_TOKEN` (`>= 24` chars) is set.

1. **On the LLM Host Node:**
   ```bash
   export ORCA_MCP_TOKEN="$(PYTHONPATH=src python3 -m orca.cli serve --generate-token)"
   PYTHONPATH=src python3 -m orca.cli serve --host 0.0.0.0 --port 8765
   ```
2. **On Another Antigravity IDE on the Home LAN:**
   ```bash
   PYTHONPATH=src python3 -m orca.cli connect-config --mode lan --url "<your-lan-url>/mcp"
   ```
   Paste the `mcp_config` block into `~/.gemini/config/mcp_config.json` (or `<workspace>/.agents/mcp_config.json`) and export the matching `ORCA_MCP_TOKEN`.

---

## Mode 4: Outside Home Network (`remote` — HTTPS Streamable HTTP)
**Never expose raw HTTP port 8765 directly to the public internet.** Keep `orca serve` bound to `127.0.0.1:8765` with `ORCA_MCP_TOKEN` set, and terminate HTTPS using either:

- **Tailscale Serve (Private Mesh HTTPS — Recommended):**
  Run `tailscale serve --bg --https=443 8765` on the host node so only devices on your private Tailnet reach it over HTTPS, then run `orca connect-config --mode remote --url "<your-tailnet-https-url>/mcp"`.
- **Cloudflare Tunnel (Zero Open Ports):**
  Point a Cloudflare Tunnel at local port `8765`, then run `orca connect-config --mode remote --url "<your-tunnel-https-url>/mcp"`.

For shared or untrusted remote clients, start the host with `--read-only` so only `repo_map` and `diff_summary` are exposed (`worktree_exec` and `delegate_local` are blocked at the transport boundary).
