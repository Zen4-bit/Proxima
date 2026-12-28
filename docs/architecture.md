# Proxima System Architecture

This document describes the high-level system architecture of **Proxima v6.0.0**. The platform has transitioned from a basic browser-session proxy into a modular, multi-tier agentic ecosystem composed of three primary layers: the **Electron Hub Layer**, the **Node.js MCP Middleware Pipeline**, and the **Proxima Agent** (a Python MCP server that web AI apps reach through a personal link).

```mermaid
graph TD
    User([Developer / IDE Client]) -->|JSON-RPC / stdio| MCP[Node.js MCP Server Pipeline]
    User -->|OpenAI API / Dynamic Port| REST[REST API / WS Gateway]
    
    subgraph Electron App Boundary
        REST -->|IPC Bridge & Cancel| Electron[Electron Main Process Hub]
        Electron -->|BrowserViews| Chrome[Stealth Browser Instances]
        Electron -.->|rest-port.json| Discovery[Port Auto-Discovery]
    end
    
    subgraph Node.js Process
        MCP -->|Universal Discovery| ModelPipe[Model Discovery & Resource Pipeline]
        MCP -->|Smart Router| Router[Smart Router V2]
        MCP -->|Context Injection| C7[Context7 Doc Middleware]
        MCP -->|Semantic Vector| ONNX[ONNX Runtime Vector Memory]
    end
    
    MCP <-->|TCP Socket Port 19222 Gated by Token| Electron
    
    WebAI([ChatGPT / Claude / Gemini / Perplexity]) -->|HTTPS personal link| Agent

    subgraph Proxima Agent - Python
        Agent[Agent MCP Server] -->|CDP| DevTools[Chrome - agent profile]
        Agent -->|run_python| Worker[Persistent Python Worker]
        Agent -->|Tunnel| Link[Link Manager]
    end

    Electron <-->|stdin/stdout: approvals, activity, ask_ai| Agent
```

---

## 1. Electron Hub Layer (Main Process)

The Electron application acts as the coordinator and system host. It manages state, logins, local settings, and provides access to standard browser session runtimes.

* **Stealth Session Management (`browser-manager.cjs`):** Spins up decoupled BrowserViews matching the active providers (ChatGPT, Claude, Gemini, Perplexity). Configures custom User-Agents, stealth parameters (disabling `AutomationControlled` and Blink automation flags), and coordinates session script injections with `mtime`-based hot-reloading (`api.cjs`).
* **REST/WS Gateway (`rest-api.cjs`):** Listens on port `3210` by default (or an OS/environment-specified port) and writes active binding information to `rest-port.json` for automatic client discovery. Exposes OpenAI-compatible endpoints (`/v1/chat/completions`, `/v1/models`, `/v1/cancel`) with thinking controls (`thinking_level`, `reasoning_effort`) and active request cancellation. Supports static authorization keys (`api-key.json`).
* **Decoupled IPC Channels (`electron/ipc/`):** Communication between the Electron main process, preload scripts, and the renderer is handled via structured modules:
  * `core.cjs` — Coordinates main window visibility and state.
  * `settings.cjs` — Manages settings reading, writes, and cookie cleaning.
  * `cli.cjs` — Bridges command-line parameters to the UI thread.

---

## 2. In-Process MCP Middleware Pipeline (Node.js)

The MCP Server implements the official `@modelcontextprotocol/sdk` and acts as the intelligence pipeline. Instead of sending raw prompts to AI endpoints, all queries pass through local in-process middleware layers:

* **Universal Model Discovery Pipeline (`helpers.js` & `tools-chat.js`):** Coordinates with Electron via IPC to query live session models and configured BYOK providers. Normalizes discovered model slugs, capability tags (`Fast`, `Reasoning`, `Pro`), and thinking parameters, serving both the `list_available_models` tool and the `proxima://models` MCP resource.
* **Context7 Documentation Middleware (`context7-middleware.js`):** Intercepts queries to detect library mentions (React, Vue, FastAPI, Docker, etc.) using regular expression patterns. Retrieves up-to-date documentation via `https://mcp.context7.com` and prepends it to the prompt context. Uses a local map-cache (TTL 10m, Max 200 items).
* **EMA-based Smart Router (`smart-router.js`):** Classifies incoming tasks (e.g. `code-gen`, `research`, `security`) and matches them to provider strengths. Tracks response times using an Exponential Moving Average (EMA) latency formula (`avg * 0.7 + call_time * 0.3`) and isolates failing providers for 60 seconds if they hit 3 consecutive timeouts or errors.
* **Memory & Fact Harvesting (`memory-intelligence.js`):** Harvesters parse conversation inputs to automatically extract technology stack preferences and user configurations. They live in memory for the running session only (nothing is written to disk), with a 7-day half-life decay function that archives facts below a quality threshold. Files sent to a provider have secret values (API keys, tokens, passwords, private keys) replaced with `[REDACTED]` first (`src/utils/secrets.js`).

---

## 3. Proxima Agent (`proxima-agent/`)

A Python MCP server that lets web AI apps (ChatGPT, Claude, Gemini, Perplexity) work on the user's computer. The AI app does the planning; the agent provides tools and enforces the user's permissions. The Electron app starts it only when the user turns the agent on (`electron/agent/remote-agent.cjs`).

* **Personal link (`mcp_server/link/`):** the server listens on 127.0.0.1 and answers with plain JSON (no event streams, which tunnels do not carry). The link manager tries a Cloudflare Quick Tunnel first, then localhost.run over SSH, then a direct link (router port by UPnP / NAT-PMP, a short-lived Let's Encrypt certificate for the public IP, and a TLS forwarder to the local server). Tunnels need only outgoing connections, so they work behind CGNAT, hotspots and office firewalls. The active link is watched (program exit, lost connection, and a periodic request through the public address); when it breaks the chain starts again and the new link is announced. When nothing works, the app shows one plain message and retries with a growing delay, and right away when the network changes, the PC wakes from sleep, or the user presses Try again. One agent server runs per PC (file lock). Only `/mcp/<secret>` reaches the MCP endpoint; regenerate swaps the secret without a restart, delete removes the secret, certificate and router mapping. Router errors are never shown to the user; the direct link is only a silent last fallback.
* **Tools (`mcp_server/tools/`):** 90+ tools in 13 permission categories (files, code, git, terminal, Python, browser, desktop, screen, internet, memory, other AIs, system). They wrap the existing helpers in `proxima_agent/tools/` (file ops with fuzzy edits, repo intelligence, CDP browser, desktop automation, OCR). Edits return a diff and a syntax check; browser actions return the page state; `run_python` keeps a persistent worker with all helpers preloaded.
* **Runtime (`mcp_server/runtime.py`):** every call is checked against the policy, reported to the app as activity, retried automatically when read-only and the failure is temporary, size-limited, and errors carry tips from `learned_fixes`.
* **Permissions (`mcp_server/policy.py`):** per category Ask / Always allow / Block, plus risky-action detection (deletes, system changes, installs, process kills, Git history rewrites, database drops, payments, hidden/encoded commands) in shell commands, Python code (including the commands in its strings) and UI click targets. Risky calls always ask unless that risk type is allowed.
* **Control channel (`mcp_server/control.py`):** JSON lines over stdin/stdout with the Electron app: policy updates, approval requests and answers, activity, status of the link, regenerate/delete/retry, and `ask_ai` calls that Electron routes to its providers through the same per-provider queue the MCP bridge uses.

---

## 4. Inter-Process Communication & Safety Gating

* **Token-Gated TCP Bridge (`main-v2.cjs` <-> `ipc-bridge.js`):**
  Communication between the Node.js MCP server process and the Electron Hub process occurs over a local TCP socket (`127.0.0.1`, starting at port `19222`). To prevent unauthorized local processes from hijacking the Electron browser sessions, the main process writes a cryptographically random token to `ipc-token.json` on launch. All requests sent over the TCP channel must include this token in the JSON payload to be authorized.
