<div align="center">

<img src="assets/proxima-icon.png" alt="Proxima Logo" width="100"/>

# Proxima

### All your AI models, working under one roof.

**Run frontier LLMs directly inside Cursor, VS Code, Windsurf, or Claude Desktop using free browser login sessions or local offline providers. Ships with a self-healing Python agent, multi-agent delegation, and cross-session memory.**

[![Version](https://img.shields.io/badge/Version-v6.0.0-555555?style=for-the-badge&logo=semver)](https://github.com/Zen4-bit/Proxima/releases)
[![Platform](https://img.shields.io/badge/Windows%20·%20macOS%20·%20Linux-475569?style=for-the-badge&logo=electron&logoColor=white)](https://github.com/Zen4-bit/Proxima)
[![Website](https://img.shields.io/badge/Website-proximamcp.in-d4af37?style=for-the-badge&logo=google-chrome&logoColor=white)](https://www.proximamcp.in)
[![Sponsor](https://img.shields.io/badge/Sponsor-Proxima-d05c87?style=for-the-badge&logo=github-sponsors&logoColor=white)](https://github.com/sponsors/Zen4-bit)
[![License: Non-Commercial](https://img.shields.io/badge/License-Non--Commercial-d73a49?style=for-the-badge)](LICENSE)

<br/>

<a href="https://trendshift.io/repositories/25862?utm_source=repository-badge&amp;utm_medium=badge&amp;utm_campaign=badge-repository-25862" target="_blank" rel="noopener noreferrer"><img src="https://trendshift.io/api/badge/repositories/25862" alt="Zen4-bit%2FProxima | Trendshift" width="250" height="55"/></a>
<a href="https://trendshift.io/repositories/25862?utm_source=trendshift-badge&amp;utm_medium=badge&amp;utm_campaign=badge-trendshift-25862" target="_blank" rel="noopener noreferrer"><img src="https://trendshift.io/api/badge/trendshift/repositories/25862/daily?language=JavaScript" alt="Zen4-bit%2FProxima | Trendshift" width="250" height="55"/></a>
<a href="https://trendshift.io/repositories/25862?utm_source=trendshift-badge&amp;utm_medium=badge&amp;utm_campaign=badge-trendshift-25862" target="_blank" rel="noopener noreferrer"><img src="https://trendshift.io/api/badge/trendshift/repositories/25862/weekly?language=JavaScript" alt="Zen4-bit%2FProxima | Trendshift" width="250" height="55"/></a>

</div>

---

<details>
<summary><b>📖 Table of Contents</b></summary>

- [Why Proxima?](#why-proxima)
  - [The Solution: Proxima](#the-solution-proxima)
- [Interface Preview](#interface-preview)
- [Routing Modes](#routing-modes)
  - [1. Session Routing (Default)](#1-session-routing-default)
  - [2. BYOK (Bring Your Own Key) Routing](#2-byok-bring-your-own-key-routing)
- [Sponsor Wall](#sponsor-wall)
- [Meet Proxima Agent](#meet-proxima-agent)
  - [How to Connect](#how-to-connect)
  - [Core Agent Capabilities](#core-agent-capabilities)
  - [Permission Control](#permission-control)
- [State, Memory & Prompt Management](#state-memory--prompt-management)
  - [Context Tracking & Prompt Routing](#context-tracking--prompt-routing)
  - [Agent Memory (local)](#agent-memory-local)
- [Quick Start](#quick-start)
  - [1. Prerequisites](#1-prerequisites)
  - [2. Install & Start](#2-install--start)
  - [3. Connect to Your Editor (MCP)](#3-connect-to-your-editor-mcp)
- [Architecture](#architecture)
  - [1. System Topology & Data Flow](#1-system-topology--data-flow)
  - [2. Core Subsystems](#2-core-subsystems)
- [All MCP Tools (40)](#all-mcp-tools-40)
  - [Core Orchestration Tools](#core-orchestration-tools)
  - [Tool Catalog](#tool-catalog)
- [REST API](#rest-api)
- [WebSocket](#websocket)
- [CLI](#cli)
- [SDKs](#sdks)
- [Security & Privacy](#security--privacy)
- [Frequently Asked Questions](#frequently-asked-questions)
- [Testing](#testing)
- [Contributing](#contributing)
- [License](#license)
</details>

---

## Why Proxima?

In late 2025, I hit a massive roadblock with AI coding tools. Outdated training data caused coding models to frequently hallucinate, guess wrong solutions, and ruin codebases. I tried setting up local agents using Model Context Protocol (MCP) APIs, but the results were disappointing. The API responses were subpar and inaccurate, all while running up a bill for every single prompt.

That’s when a wild idea struck: What if we could turn actual web-based models—like ChatGPT, Gemini, Claude, and Perplexity—into local MCP servers? By routing queries directly through free, logged-in browser accounts, I could give my local agents access to frontier reasoning models. No expensive API keys required.

Proxima was born as a personal utility. I used it heavily for months to streamline my own work with no plans to open-source it. However, seeing other developers struggle with the same API costs and model hallucinations, I decided to share it. Proxima was created to provide a local, privacy-focused routing engine that connects development tools to active sessions without requiring paid subscriptions or API plans.

<details>
<summary><b>TL;DR: Common Pain Points Solve</b></summary>

*   **API Subscription Fatigue:** Stacking multiple AI subscriptions (ChatGPT Plus, Claude Pro, Perplexity Pro) adds up fast.
*   **Costly Development Keys:** Querying raw API endpoints directly from code editor extensions drains credits quickly on large codebases.
*   **Local-Model Privacy:** When running fully local models via Ollama or LM Studio, your code never leaves your machine — no cloud provider, no data exposure.
*   **Fragmented Tooling:** Constantly switching between browser windows, terminals, and editor panels disrupts your cognitive coding flow.
</details>

### The Solution: Proxima
Proxima serves as a local development gateway that centralizes and runs all your AI models together on `127.0.0.1`. By handling protocol translation and session routing in the background, it enables your coding agents and development clients to interact with multiple advanced providers or offline engines as a single, standard local endpoint.

---

## Interface Preview

<p align="center">
  <b>Configuration & Settings</b>
  &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;
  <b>Proxima Agent Permissions</b>
  <br/>
  <img src="assets/proxima-settings.png" width="49.5%" alt="Configuration & Settings" />
  <img src="assets/proxima-agent-permissions.png" width="49.5%" alt="Proxima Agent Permissions" />
</p>

---

## Routing Modes

Proxima supports two primary modes to power your editor and agent integrations:

### 1. Session Routing (Default)
*   **Free Account Emulation:** Routes prompts through your logged-in browser accounts (ChatGPT, Claude, Gemini, Perplexity) inside sandboxed background browser views.
*   **No API Keys Required:** Reuses standard local cookies and browser sessions. No passwords or credentials are saved.
*   **Renderer-Level Interception:** Captures tokens directly from internal WebSocket and API streams, bypassing brittle HTML selectors for faster and more stable routing.

<blockquote style="border-left: 4px solid #d4af37; color: #d4af37; padding: 5px 15px; margin: 15px 0;">
  <strong>Note:</strong> <small><i>Session Mode automates your existing logged-in browser sessions (like any browser automation tool). This may technically fall outside some providers' standard ToS for programmatic access. It's your account, your session, your choice — but for production/commercial use, we recommend BYOK Mode with official API keys.</i></small>
</blockquote>

### 2. BYOK (Bring Your Own Key) Routing
*   **Broad Model Support:** Support for OpenAI, Anthropic, Google, DeepSeek, Groq, xAI, OpenRouter, Together, Fireworks, Mistral, and NVIDIA.
*   **Local Offline Hardware:** Intercepts configurations to run local models via **Ollama** or **LM Studio** (plain `http://` addresses work).
*   **Auto Model:** Leave a provider on Auto and Proxima uses a current model for it. It moves to another model only when the provider reports the chosen one as unavailable or overloaded, never after a timeout or a key error.
*   **Secure Storage:** Keys are saved locally using your operating system's native keychain vault (via Electron's SafeStorage). If the keychain is unavailable, the key is stored unencrypted and Proxima says so when you save it.

---

## Sponsor Wall

<div align="center">

*Proxima keeps evolving thanks to these amazing people*

<br/>

<a href="https://bloome.im/app?ref=Zen4bit&utm_medium=github&utm_source=Zen4-bit-Proxima-ivor-202607">
  <img src="assets/bloome-home.png" width="440" alt="Bloome" style="border-radius: 12px; display: block; margin: 0 auto 10px;"/>
</a>

### [Bloome](https://bloome.im/app?ref=Zen4bit&utm_medium=github&utm_source=Zen4-bit-Proxima-ivor-202607)
💎 **Featured Sponsor**

Multiple AI agents in one shared chat — not one assistant, but a whole team. Drop in a task and they split the work, hand off, cross-check details, and push back until the output is right. They generate tables, docs and dashboards inline — zero setup, runs in the cloud on web and mobile, and shareable with your team. 👉 [Try Bloome](https://bloome.im/app?ref=Zen4bit&utm_medium=github&utm_source=Zen4-bit-Proxima-ivor-202607)

<br/>

---

<br/>

<a href="https://github.com/TheNetworker">
  <img src="https://github.com/TheNetworker.png" width="50" style="border-radius: 50%; display: block; margin: 0 auto 8px;"/>
</a>

### [@TheNetworker](https://github.com/TheNetworker)
⭐ **Star Sponsor** &nbsp;·&nbsp; 🥇 <b>First Sponsor</b>

<br/>

*Great things are built together — [Be a part of our journey →](https://github.com/sponsors/Zen4-bit)*

</div>

---

## Meet Proxima Agent

Proxima Agent lets **ChatGPT, Claude, Gemini or any other MCP client work on your own computer**. Turn it on in the Proxima app and you get a personal link. Add that link to the AI app as a custom connector (MCP server), and the AI can read and edit your files, run commands, drive a browser, use desktop apps and more, while you stay in control of every action from the Proxima app.

The agent runs on your PC. The link works on any network (home Wi-Fi, mobile hotspot, office) with nothing to set up, and it works whenever Proxima is open. The link can change when Proxima restarts; the app tells you when it does, so you can paste the new one into your AI apps.

### How to Connect

1. Open **Settings → Proxima Agent** and turn on **Agent link**.
2. Copy your link.
3. Add it in the AI app:
   * **ChatGPT:** Plugins → **+** → *Add custom MCP server* → paste the link → sign-in *None* → Create.
   * **Claude:** Settings → Connectors → *Add custom connector* → paste the link.
   * **Gemini:** gemini.google.com → Connected apps → add a custom app → paste the link (not available in every country yet).
   * **Others:** any app that can connect to an MCP server → add a remote / custom MCP server → paste the link → sign-in *None* if asked.

> The link is made with a free Cloudflare Quick Tunnel (Proxima downloads Cloudflare's official `cloudflared` the first time). If that is not available, Proxima falls back to localhost.run over SSH, and then to a direct link through your router when it supports UPnP.

### Core Agent Capabilities

*   **Files & Code:** read, write and edit files (edits return a diff and a syntax check), search across projects, find definitions and references, check what a change affects, rename symbols, lint, and edit-then-test in one call.
*   **Terminal & Python:** run commands with exit codes, keep dev servers running in the background, and run Python in a persistent session with every helper preloaded, so many steps fit in one call.
*   **Browser:** a dedicated Chrome window that keeps your logins. Open pages, click by visible text, fill forms, upload files, answer the page's pop-up questions, read pages as Markdown or as structured records, take screenshots. Each step waits until the page has finished loading and returns the page state afterwards.
*   **Desktop Apps:** control other apps through accessibility APIs, with mouse, keyboard and on-screen text reading (OCR) as a fallback.
*   **Memory:** remembers your preferences, reusable skills and per-site lessons across chats (local SQLite in `~/.proxima-agent`).
*   **Second Opinions:** ask the other AI models connected in Proxima (session or BYOK) from inside a task.

### Permission Control

Tools are grouped into categories (files, code, git, terminal, Python, browser, desktop, screen, internet, memory, other AIs, system info). Every category starts on **Always allow**, so everyday work runs without prompts; in the Proxima app you can switch any category to **Ask** or **Block**. When the agent needs permission, Proxima shows a prompt with **Allow once**, **Deny** and **Always allow**.

Risky actions, such as deleting files, installing software, stopping programs, changing system settings, force-pushing Git history, payments, or hidden/encoded commands, are detected inside commands and Python code and **always ask first**, even in an always-allowed category, unless you allow that kind of action too. Deleted files go to the Recycle Bin by default.

---

## State, Memory & Prompt Management

### Context Tracking & Prompt Routing

*   **Session Mode:** the provider website (ChatGPT, Claude, Gemini, Perplexity) keeps the conversation state; Proxima sends each message into the logged-in session.
*   **BYOK & Local Mode:** the message history your client sends goes to the provider API as given. Proxima converts roles, images and tool calls into each provider's format.

### Agent Memory (local)

Proxima Agent keeps its memory on your PC in `~/.proxima-agent`:

*   **Facts (`insights.db`):** preferences and project details the AI chose to remember.
*   **Lessons (`memory.db`):** what finally worked on a specific site or app (selectors, menu paths, commands).
*   **Skills (`skills.db`):** reusable procedures. Skills that keep working are promoted to "proven"; ones that fail are retired, based on an exponential moving average of their success.
*   **Learned fixes (`learned_fixes.json`):** recoveries that worked after a tool failed, offered as tips when the same failure happens again.
*   **Code index (`code-index/`):** functions, classes and imports of the projects you work on, for the code tools. It is kept here, never inside your project, and refreshed automatically when files change.

---

## Quick Start

Follow these steps to configure and connect Proxima to your local environment.

### 1. Prerequisites

| Platform | Requirements |
| :--- | :--- |
| **Node.js** | Version 18+ (Required to run the main server process) |
| **Python** | Version 3.11+ (Only required for the Proxima Agent) |
| **OS** | Windows · macOS · Linux support |

### 2. Install & Start

```bash
# Clone the repository
git clone https://github.com/Zen4-bit/Proxima.git
cd Proxima

# Install dependencies & start
npm install
npm start
```

> 💡 **Installers:** You can also download the latest installer from the [Releases](https://github.com/Zen4-bit/Proxima/releases) page: `.exe` for Windows, `.dmg` for macOS (`arm64` for Apple Silicon, `x64` for Intel), `.AppImage` or `.deb` for Linux. The installers are not signed yet. On Windows, choose **More info → Run anyway**. On macOS, if the app is reported as damaged or can't be opened, run `xattr -cr /Applications/Proxima.app` once in Terminal.

Once the desktop app opens:
1. **Session mode:** Log into ChatGPT, Claude, Gemini, or Perplexity in their respective tabs.
2. **BYOK mode:** Click Settings and paste your custom API keys or local host addresses.

### 3. Connect to Your Editor (MCP)

Add this server configuration block to your editor's MCP configuration settings (for example, in Cursor under *Settings -> Features -> MCP*):

```json
{
  "mcpServers": {
    "proxima": {
      "command": "node",
      "args": [
        "C:/absolute/path/to/Proxima/src/mcp/index.js"
      ]
    }
  }
}
```

> 💡 **Tip:** You can copy the exact configuration block with your machine's absolute paths directly from the **Settings ➔ MCP Configuration** tab inside the Proxima desktop app window.

---

## Troubleshooting

### Python 3.11+ Environment shows "Error" or "Missing"

**Symptoms:** The Diagnostics panel shows a red ✗ next to *Python 3.11+ Environment* even though Python is installed on your system.

**Cause:** On Windows, the app installs to `C:\Program Files\Proxima` which is a protected directory. During first-time setup, `pip install` needs to write temporary files in the source folder and fails with "Access is denied" for standard (non-admin) users.

> **Versions 5.0.0+ with bundled wheel:** This issue is resolved automatically. The installer bundles a pre-built `.whl` package that installs directly into the virtual environment without writing to the app directory. If you still see this error, make sure you're running the latest build.

**Quick Fix (older builds):**

1. Close Proxima completely.
2. Right-click the **Proxima** app (desktop shortcut or Start menu).
3. Select **"Run as administrator"**.
4. Wait for the setup to complete — you'll see the Python status turn green ✓.
5. Close and reopen normally. Admin mode is only needed once.

**macOS / Linux:** This is rare on these platforms since app directories are usually user-owned. If it occurs, run the app once with `sudo` to complete the initial setup.

### Python is installed but Proxima can't find it

Make sure Python is on your system PATH:

- **Windows:** During Python installation, check **"Add Python.exe to PATH"** at the bottom of the installer. If you missed it, re-run the installer → *Modify* → check the PATH option.
- **macOS / Linux:** Run `python3 --version` in a terminal. If not found, install via [python.org](https://www.python.org/downloads/) or your package manager.

Proxima requires **Python 3.11 or higher**.

---

## Architecture

The system consists of three primary layers: the **Proxima Runtime Host**, the **Model Context Protocol (MCP) Server**, and the **Local Agent Runtime**.

### 1. System Topology & Data Flow

Below is the complete architectural map showing how protocols, IPC bridges, and providers communicate:

```mermaid
graph TD
    subgraph Client Layer [Development Client]
        Cursor[Cursor / VS Code / Windsurf]
        ClaudeClient[Claude Desktop Client]
    end

    subgraph MCPServer [MCP Server - Node.js]
        MCPIndex[src/mcp/index.js]
        ToolHandlers["Modular Tool Handlers<br/>(tools-chat / tools-code / tools-search / tools-content / tools-workflow)"]
    end

    subgraph CoreEngine [Proxima Core Process - Electron]
        HTTPServer["HTTP Server :3210<br/>(OpenAI REST & WS)"]
        MessageBus["handleMCPRequest()<br/>(Central Message Bus)"]
        PythonAgent["Proxima Agent<br/>(personal HTTPS MCP link, python-env)"]
    end

    subgraph RoutingEngines [Routing Engines]
        SessionMode["Session Mode<br/>(Browser Manager & background BrowserViews)"]
        BYOKMode["BYOK Mode<br/>(BYOK Router)"]
    end

    subgraph Providers [AI Providers]
        WebSessions["Active Web Sessions<br/>(ChatGPT / Claude / Gemini / Perplexity)"]
        OfficialAPIs["Official LLM APIs<br/>(OpenAI / Anthropic / Groq / etc.)"]
    end

    %% Communications
    Cursor -->|StdIO JSON-RPC| MCPIndex
    ClaudeClient -->|StdIO JSON-RPC| MCPIndex
    MCPIndex --> ToolHandlers
    ToolHandlers -->|IPC TCP:19222| MessageBus
    HTTPServer --> MessageBus
    WebApps["ChatGPT / Claude / Gemini / Perplexity apps"] -->|HTTPS personal link| PythonAgent
    PythonAgent -->|ask_ai| MessageBus
    MessageBus --> SessionMode
    MessageBus --> BYOKMode
    SessionMode -->|Session Compliance| WebSessions
    BYOKMode -->|Dynamic Fallback / Decryption| OfficialAPIs
```

### 2. Core Subsystems

#### Browser Session Compliance Layer
For **Session Mode**, Proxima loads each provider inside isolated `BrowserView` containers. The compliance layer includes:
*   **User-Agent Management:** Maintains standard browser user-agent strings for compatibility.
*   **Page Context Configuration:** Sets up standard preload scripts for correct rendering and provider compatibility.
*   **Direct Response Streaming:** Engine scripts (`electron/providers/engines/*`) capture streaming tokens directly from provider HTTP responses for real-time output.

#### Worker Control Protocol (WCP)
The Agent's workflow engine uses an internal command protocol (WCP) for multi-step task delegation, research routing, and temporary state management across sub-agents. See [docs/architecture.md](docs/architecture.md) for protocol details.

Read [docs/architecture.md](docs/architecture.md) for structural diagrams and [docs/MIGRATION-v5.0-to-v5.5.md](docs/MIGRATION-v5.0-to-v5.5.md) for v5.0.0 → v5.5.0 upgrade notes.

---

## All MCP Tools (41)

Registered by the modular MCP server (`src/mcp/`). Proxima also provides dynamic model inspection via the `proxima://models` MCP resource.

### Core Orchestration Tools
The following signature capabilities represent Proxima's custom orchestration logic:

| Tool | Command | Description |
| :--- | :--- | :--- |
| **Multi-Agent Collaboration** | `crew` | Spawn a collaborative swarm of models to review, critique, and optimize code before returning it. |
| **Consensus Routing** | `smart_query` | Query multiple model providers simultaneously, cross-verify their answers, or make them debate. |
| **Codebase Intelligence** | `analyze_file` | Ingest local files, build structural symbol maps, and scan/strip credentials or secrets. |
| **Multi-Source Research** | `deep_search` | Perform targeted searches across Web, Reddit, GitHub, News, Academic, and Fact-check engines. |
| **Cross-AI Fact-Checking** | `verify` | Compare output from different providers, highlight inconsistencies, and score confidence. |
| **Algorithmic Compilation** | `solve` | Loop with compiler output and test runners to self-correct code based on diagnostic output until compilation passes. |
| **Vulnerability Scanner** | `security_audit` | Scan code snippets for SQL injections, XSS, insecure storage, and deprecated dependencies. |
| **Complex Workflow Loops** | `run_workflow` | Chaperone multi-step tasks requiring chaining and conditional validation of different tools. |

---

### Tool Catalog

<details>
<summary><b>Chat & Routing</b></summary>

| Tool | Description |
| :-- | :-- |
| `list_available_models` | Discover real-time models across active providers with capability tags and usage instructions (`refresh: true` to invalidate cache) |
| `ask_chatgpt` | Send a message to ChatGPT (supports discovered model slugs) |
| `ask_claude` | Send a message to Claude |
| `ask_gemini` | Send a message to Gemini (supports `thinking_level`: `default` · `low` · `medium` · `high`, sub-engines: `argon` · `flash` · `pro`) |
| `ask_perplexity` | Send a message to Perplexity |
| `ask_model` | Send to any session or BYOK provider (supports `thinking_level`) |
| `ask_all_ais` | Query all enabled providers simultaneously |
| `smart_query` | Auto-route with modes: `auto` · `verify` · `consensus` · `collaborate` |
| `new_conversation` | Reset a provider's conversation context |

</details>

<details>
<summary><b>Code</b></summary>

| Tool | Description |
| :-- | :-- |
| `generate_code` | Generate code from a description |
| `review_code` | Review a snippet for bugs, security, and best practices |
| `explain_code` | Line-by-line code explanation |
| `optimize_code` | Performance optimization suggestions |
| `verify_code` | Best-practices check for a stated purpose |
| `solve` | Solve a programming problem |
| `fix_error` | Fix an error with code patches |
| `explain_error` | Plain-English error explanation with fixes |
| `convert_code` | Translate code between languages/frameworks |
| `build_architecture` | Design system architecture |
| `write_tests` | Generate comprehensive test files |
| `security_audit` | Deep security vulnerability audit |

</details>

<details>
<summary><b>Search & Web</b></summary>

| Tool | Description |
| :-- | :-- |
| `deep_search` | Typed search: `web` · `reddit` · `github` · `news` · `math` · `academic` · `factcheck` · `stats` |
| `ddg_search` | Free web link search: DuckDuckGo, with Bing as backup (no provider needed) |
| `web_scrape` | URL → Markdown (SSRF-guarded) |
| `get_ui_reference` | Fetch UI design references |

</details>

<details>
<summary><b>Content</b></summary>

| Tool | Description |
| :-- | :-- |
| `content` | `summarize` · `write` · `brainstorm` · `howto` · `analyze` · `extract` · `improve` |
| `compare` | Side-by-side comparison |
| `debate` | Multi-perspective debate |
| `verify` | Cross-AI fact-checking with confidence ratings |

</details>

<details>
<summary><b>Files & Codebase</b></summary>

| Tool | Description |
| :-- | :-- |
| `analyze_file` | Codebase-pack + smart-slice + symbol extraction + secret scan |
| `review_code_file` | Review a single file on disk |

</details>

<details>
<summary><b>Workflow & Agentic</b></summary>

| Tool | Description |
| :-- | :-- |
| `run_workflow` | Execute a multi-step workflow |
| `run_loop` | Run an iterative refinement loop |
| `crew` | Multi-AI collaborative task execution |
| `proxima_cost_report` | Token usage and cost report |
| `proxima_agentic_status` | Agentic system status |

</details>

<details>
<summary><b>Utility</b></summary>

| Tool | Description |
| :-- | :-- |
| `clear_cache` | Clear internal caches (chat answers are not cached, so this is rarely needed) |
| `show_window` | Show the Proxima dashboard window |
| `hide_window` | Hide the Proxima dashboard window |
| `toggle_window` | Toggle Proxima window visibility |
| `set_headless_mode` | Run Proxima in headless mode |

</details>

---

## REST API

OpenAI-compatible HTTP gateway running at `http://localhost:3210` by default (configurable via `PROXIMA_REST_PORT` or automatically discovered via `rest-port.json`).

### Endpoints

```http
POST /v1/chat/completions      # OpenAI-compatible chat (stream, tools, thinking controls)
POST /v1/cancel                # Cancel in-flight provider generation and flush queue
GET  /v1/models                # List dynamically discovered and BYOK models
GET  /v1/functions             # Function catalog
GET  /v1/stats                 # Per-provider response statistics
POST /v1/conversations/new     # Reset conversation memory for a provider

# BYOK endpoints
GET  /v1/byok/keys             # BYOK key management
GET  /v1/byok/models           # BYOK model management

GET  /api/status               # Server status (returns active bound port & providers)
GET  /                         # Interactive documentation & Battle Mode Chat Widget
```

### Example Request

```bash
curl http://localhost:3210/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gemini",
    "message": "Analyze this architectural trade-off",
    "thinking_level": "high"
  }'
```

*   **Model Selection:** Accepts `auto`, core provider names (`claude`, `chatgpt`, `gemini`, `perplexity`), sub-engines (e.g. `gemini:pro`, `gemini:argon`), dynamically discovered model slugs (queried via `GET /v1/models`), or multi-provider arrays `["claude", "chatgpt"]`.
*   **Thinking Controls:** Optional `thinking_level` (`default`, `low`, `medium`, `high`) or OpenAI-compatible `reasoning_effort`.
*   **Function Defaults:** With no model (or `auto`), `search` and URL `analyze` use Perplexity and `code` / `security_audit` use Claude when those are turned on; otherwise the best available model answers.
*   **Web-Chat History:** In session mode the web chat keeps its own history, so Proxima sends only the newest user message (plus your system message on the first turn). Use `conversation_id` to keep separate threads apart.
*   **Cancellation:** Send `POST /v1/cancel` with optional `{"provider": "gemini"}` to abort in-flight generations immediately. A client that disconnects before its answer arrives stops only its own request.

### Authentication & Access

*   **API key (optional):** After you create a key in Proxima, send it as `Authorization: Bearer <key>` or `x-api-key: <key>`. WebSocket clients that cannot set headers (browsers) can add `?api_key=<key>` to the URL. The CLI and SDKs read `PROXIMA_API_KEY`, or the key saved by the app on the same computer.
*   **Localhost only:** Requests must be addressed to `localhost`, `127.0.0.1` or `[::1]`, which blocks DNS-rebinding pages. To use another host name (for example through a local proxy), list it in `PROXIMA_ALLOWED_HOSTS` (comma-separated). Browser pages from other origins need `PROXIMA_ALLOWED_ORIGINS`.

---

## Interactive Documentation & Battle Mode

The gateway hosts interactive documentation at `http://localhost:3210` with an embedded live chat widget:
*   **Model Discovery:** Automatically populates available models from active sessions with capability badges (`Fast`, `Reasoning`, `Pro`).
*   **Battle Mode:** Benchmark two or more models side-by-side on the same prompt with real-time status and timing comparisons.
*   **Reasoning Selector:** Dynamically displays thinking depth options when reasoning models are selected.

---

## WebSocket

Real-time bidirectional streaming at `ws://localhost:3210/ws` (requires REST API enabled). When an API key is set, connect to `ws://localhost:3210/ws?api_key=<key>` or send the `Authorization` header.

```javascript
const ws = new WebSocket("ws://localhost:3210/ws");

ws.onopen = () => {
  ws.send(JSON.stringify({
    action: "ask",
    model: "gemini",
    thinking_level: "high",
    message: "Explain closures in JavaScript",
    id: "req-1"
  }));
};

ws.onmessage = (e) => {
  const data = JSON.parse(e.data);
  console.log(data); // Streamed chunks, status events, or completion
};
```

---

## CLI

Install via **Settings ➔ Install CLI to PATH**, or `npm link`.

```bash
# Ask any provider
proxima ask "How does async/await work?"
proxima ask claude "Explain React hooks"

# Code tools
proxima code review "function f(){...}"      # actions: generate/review/debug/explain
proxima fix "SyntaxError: Unexpected token"

# Pipe build errors directly
npm run build 2>&1 | proxima fix
proxima audit 'SELECT * FROM users WHERE id=' + input

# Content tools
proxima debate "tabs vs spaces"
proxima brainstorm "dev productivity features"
proxima compare "Bun vs Node.js"
proxima translate "Hello world" --to Hindi

# Search & analyze
proxima search "latest Node.js release"
proxima analyze "https://example.com" -q "what is this?"

# Session management
proxima new <provider>          # reset a conversation
proxima models | status | stats
```

**Flags:** `-m/--model`, `--json`, `--file` (repeatable), `--to`, `--from`, `-q/--question`, `--thinking`

**Environment:** `PROXIMA_API_KEY` (only when an API key is set; read from the app if unset), `PROXIMA_REST_PORT`, `PROXIMA_HOST`

---

## SDKs

<table>
<tr>
<td>

**Python**

```python
# pip install "git+https://github.com/Zen4-bit/Proxima.git#subdirectory=sdk/python"
# or, from a clone of this repo: pip install ./sdk/python
from proxima import Proxima

client = Proxima()
response = client.chat("Hello", model="claude")
print(response.text)
```

</td>
<td>

**JavaScript**

```javascript
// Node 18+
const { Proxima } = require('./sdk/proxima');

const res = await new Proxima().chat("Hello", {
  model: "claude"
});
console.log(res.text);
```

</td>
</tr>
</table>

---

## Security & Privacy

| Principle | Implementation |
| :--- | :--- |
| **Local-first** | MCP/IPC (`:19222`) and REST/WS (`:3210`) bind to `127.0.0.1`. Only the Proxima Agent link, when you turn it on, is reachable from the internet: HTTPS, served from your PC, behind a long secret path that you can regenerate or delete. |
| **Credential isolation** | Session mode reuses existing browser logins — no passwords saved. BYOK keys are encrypted in your OS keychain (SafeStorage). |
| **No telemetry** | Only your explicit queries go to the providers you choose. |
| **Gated execution** | Every agent tool belongs to a permission category (Ask / Always allow / Block). Risky actions such as deletes, installs or system changes always ask first unless you allow them. |
| **SSRF protection** | `web_scrape` and the agent's web fetcher are SSRF-guarded. |

> **Found a vulnerability?** Follow [SECURITY.md](SECURITY.md) — use GitHub Security Advisories, don't open a public issue.

---

## Frequently Asked Questions

### Is Proxima really free?
Yes. If you use **Session Mode**, it communicates with the official web platforms through your active browser login sessions. There are no fees, and you don't need any paid API keys. You only pay if you explicitly choose **BYOK Mode** to connect your own API tokens.

### Is my data private?
Yes. Proxima itself stores nothing on external servers—no logs, chats, keys, or sessions leave your machine, and your configuration remains encrypted locally (using SafeStorage). However, remember that **Session Mode** still sends your prompts to the third-party AI provider you're logged into (that's how any AI chat works). For fully offline privacy where your code never leaves your local hardware, use local models via **BYOK Mode**.

### How does Session Mode work without passwords?
Proxima loads secure, isolated browser tabs (called BrowserViews) inside the background. When you log into ChatGPT or Claude inside these views, the browser maintains your active session logins locally on your device, just like Chrome or Firefox does. Proxima simply uses these local sessions to send standard prompts.

### Can I run local offline models?
Yes. BYOK mode supports any OpenAI-compatible custom endpoints. You can run **Ollama** or **LM Studio** offline on your own machine and route all requests through Proxima.

### Can I hide Proxima with a keyboard shortcut?
Yes. Open **Settings → General**, press **Set shortcut**, then press the keys you want: up to 3 keys, such as `Ctrl + Shift + K`, or an F-key on its own, such as `F9`. Pressing your shortcut anywhere on the computer hides Proxima completely, and pressing it again brings it back. Proxima and your connected AI apps keep working while it is hidden. Shortcuts that other apps rely on, like copy and paste, are not accepted.

### Does the agent delete or modify my files without asking?
It edits files without asking, as coding agents do, but it asks before deleting them. Every tool category starts on **Always allow**, so reading files, editing them and running commands need no prompt. Risky actions ask first: deleting files, formatting disks, shutting down or restarting the computer, installing or removing software, stopping programs, changing system settings, rewriting Git history, deleting database data, payments, and hidden or encoded code. Deletions go to the Recycle Bin. You can switch any category to **Ask** or **Block** at any time.

---

## Testing

```bash
# JavaScript test suite
npm test

# Python agent test suite
cd proxima-agent && python -m unittest discover -s tests -p "test_*.py"
```

See [TESTING.md](TESTING.md) for the full testing strategy and coverage details.

---

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for:
*   Fork ➔ Branch ➔ PR workflow
*   Coding style guidelines
*   Mock-at-boundary test strategy

Please read our [Code of Conduct](CODE_OF_CONDUCT.md) before contributing.

---

## License

Proxima is licensed under the **Proxima Personal Use License** (Personal, Non-Commercial use only).  
See [LICENSE](LICENSE) for the full license text and terms. For commercial licensing inquiries, please contact the repository author.

---

<div align="center">

<br/>

**Proxima v6.0.0** — Making every AI work together

Built by [**Zen4-bit**](https://github.com/Zen4-bit)

<br/>

[Website](https://www.proximamcp.in) · [Releases](https://github.com/Zen4-bit/Proxima/releases) · [Architecture](docs/architecture.md) · [Changelog](CHANGELOG.md)

</div>
