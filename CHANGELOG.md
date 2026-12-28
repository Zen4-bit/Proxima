# Changelog

All notable changes to Proxima are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project aims to follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> Dates reflect the project's 2026 development cycle. Where the repository did
> not record an exact release day, the day is omitted.

## [Unreleased]

## [6.0.0] - 2026-12-28

Proxima Agent is rebuilt as an MCP server: ChatGPT, Claude, Gemini or any other MCP client connects to it through a personal link and works on your computer, while you control every action from the Proxima app. Proxima now also ships installers for macOS and Linux.

### Added
- **Proxima Agent link:** turn on **Agent link** in Settings → Proxima Agent and add the link to ChatGPT, Claude, Gemini or any other MCP client as a custom connector. The link works on any network: it uses a free Cloudflare Quick Tunnel, with localhost.run and a direct router link (UPnP) as fallbacks, and the app tells you when the link changes.
- **99 agent tools** for files and code, Git, the terminal, Python, a dedicated Chrome window, desktop apps, reading the screen, internet requests, memory, and asking the other AIs connected in Proxima.
- **Permission control:** the tools are grouped into 13 categories, each set to **Always allow** (the default), **Ask** or **Block**. Risky actions (deleting files, installing or removing software, stopping programs, changing system settings, rewriting Git history, deleting database data, payments, hidden or encoded commands) always ask first unless you allow that kind of action. Deleted files go to the Recycle Bin by default.
- **Browser:** the agent's Chrome closes plain alerts and reports them, waits for an answer to confirm, prompt and "Leave this page?" dialogs (`browser_dialog`), uploads files, also into fields hidden behind an Upload button (`browser_upload`), and waits until each page has loaded instead of pausing for a fixed time.
- **macOS and Linux installers:** each release now has a `.dmg` for Intel and Apple Silicon Macs and an `.AppImage` and `.deb` for Linux next to the Windows `.exe`, plus the files the in-app updater reads.
- **Offline install (optional):** `scripts/prepare-offline-python.mjs` puts a standalone Python and every agent package into the installer, so the first start needs neither a system Python nor internet.
- **Shortcut to hide and show Proxima:** pick your own shortcut in Settings → General, up to 3 keys (such as `Ctrl + Shift + K`) or an F-key on its own. Pressing it anywhere hides Proxima completely, and pressing it again brings it back; Proxima keeps working while hidden. Shortcuts that apps rely on (copy, paste, save, switching windows) or that type a character on your keyboard are not accepted, and the app says so when another app already uses your shortcut.

### Changed
- **Window tools:** `show_window` and `toggle_window` also bring back a minimized window, and on macOS hiding Proxima gives the keyboard back to the app you used before.
- **Secrets stay on your PC:** API keys, passwords, tokens and private keys in files attached to an AI request are hidden before the file is sent.
- **AI sites keep their permissions without popups** (microphone for voice chats, notifications, copy buttons, full screen). Other pages opened inside the app only get harmless permissions.
- **Browser identity:** the AI sites see a browser for the system you actually use (Windows, macOS or Linux), and the Firefox version used for Claude follows the current Firefox release (#71).
- **Python SDK** is now a package: `pip install "git+https://github.com/Zen4-bit/Proxima.git#subdirectory=sdk/python"`.
- **Uninstall:** removing all data also removes the agent's data in `~/.proxima-agent`, and uses your own user folders even for an all-users install. `scripts/uninstall.sh` does the same on macOS and Linux. Files in your `~/Proxima` workspace are never deleted.
- **`npm start`** downloads missing Electron files by itself when an earlier install stopped halfway.

### Removed
- The previous built-in agent loop (with sub-agents) and its web console on `localhost:8500`. The AI app you connect now plans and calls the tools, and the Proxima Agent settings in the app replace the console.
- The BYOK local brain (context compaction, fact recall and prompt-injection screening). BYOK requests now go to the provider as your client sends them.
- The conversation vault (`vault.db`).

### Fixed
- The address bar shows the page of the provider you switch to (#88).
- Perplexity sign-in is detected reliably.
- CLI: `--model` after a provider picks that provider's model, also in API-key mode.
- A message is never sent twice: only a page that reloaded or crashed before the message went out is retried.
- An answer that stops before it is complete is reported as an error instead of being returned as a result.
- Agent file edits keep the file's encoding, byte order mark and line endings.
- `edit_and_test` tests the code you just edited (old cached Python bytecode is removed first).
- Windows: adding the `proxima` command keeps entries like `%USERPROFILE%` in your PATH as they were.

### Security
- Updated the MCP SDK to 1.32.3, ws to 8.23.4, zod to 4.6.7 and electron-updater to 6.8.12, together with the packages they use (Express, Hono, cross-spawn and others), which fixes the known vulnerabilities in them.

## [5.5.0] - 2026-10

### Added
- **Universal Model Discovery & MCP Resource (`list_available_models` & `proxima://models`):** Added a shared discovery pipeline serving both the `list_available_models` tool and the `proxima://models` MCP resource, exposing real-time models across all active session and BYOK providers with availability status, capability tags (`Fast`, `Reasoning`, `Pro`), and exact usage instructions. Supports forced cache invalidation (`refresh: true`).
- **Account-Based ChatGPT Model Discovery & Selection:** Updated ChatGPT session integration for improved connectivity, real-time response streaming, and dynamic account-based model discovery based on user entitlements (Free, Plus, Team, Enterprise).
- **Account-Based Gemini Model Discovery & Multi-Engine Support:** Added account-based Gemini model discovery and multi-engine routing (`gemini:argon`, `gemini:flash`, `gemini:pro`, `gemini:latest`) with account-isolated session memory.
- **Thinking Depth & Reasoning Controls:** Added optional multi-tier thinking controls across Gemini and reasoning models (`default`, `low`, `medium`, `high`), fully supported across MCP (`ask_gemini`, `ask_model`), REST API (`thinking_level` and OpenAI-compatible `reasoning_effort`), Python SDK, JavaScript SDK, CLI (`--thinking`), Agent Web UI, and Desktop Chat widget.
- **Parameter Validation & Conflict Gating:** REST API validates `thinking_level` and OpenAI `reasoning_effort`, rejecting contradictory values or unsupported options with HTTP 400.
- **Active Request Cancellation:** Added `POST /v1/cancel` endpoint and cancellation handling across MCP, REST, and WebSocket interfaces to cleanly interrupt in-flight requests and clear provider execution queues.
- **Dynamic Port Auto-Discovery (`rest-port.json`):** The gateway writes its active listening port to `rest-port.json` on launch, allowing Python and JavaScript SDKs, CLI, and Agent to automatically discover the bound port without manual configuration.
- **Helpful MCP Guidance on Unavailable Models:** When an explicit model request is unavailable on the active account, the engine returns an actionable error directing the caller to `list_available_models` rather than performing silent model substitution.
- **Battle Mode in Chat Widget:** Added side-by-side multi-model benchmarking in the in-page chat widget, allowing direct comparison of provider responses with per-cell status and error tracking.
- **JavaScript / ESM SDK Package:** Added standalone NPM package manifest (`sdk/package.json`) and native ES module export (`sdk/proxima.mjs`) alongside the existing CommonJS library.

### Changed
- **DuckDuckGo Search Resilience:** Refactored `ddg_search` into a modular search utility with rate-limit and bot challenge detection.
- **Python Environment Verification:** Enhanced interpreter detection in `python-env.cjs` with active validation of Python version and required agent modules before launch.

### Fixed
- **Conversation Session Isolation:** Improved session clearing in `newConversation()` to wipe both active and MCP session contexts, preventing cross-turn context overlap.
- **Agent Error Handling:** Enhanced agent loop error classification to identify terminal provider failures as non-retryable, preventing unnecessary retry loops.
- **SDK & CLI Packaging:** Standardized SDK imports for both ESM and CommonJS, normalized `/v1` endpoint resolution, and improved CLI piped standard input handling.
- **Platform Compatibility:** Unified application data path resolution across platforms and improved health check resilience during startup.

## [5.0.0] - 2026-07

A major release that expands Proxima from a browser-session gateway into a full agentic platform. It introduces a modular local agentic pipeline inside the MCP process, an autonomous self-healing Python execution agent, Bring-Your-Own-Key (BYOK) mode with context compaction, and advanced repository intelligence utilities.

### Added
- **Context7 Documentation Middleware (`context7-middleware.js`)** — Automatically matches user queries against regex patterns of popular libraries (React, Next.js, Vue, Svelte, Tailwind, Express, Fastify, Docker, PyTorch, etc.) and queries the Context7 API (`https://mcp.context7.com/v1/context`) to pull the latest documentation, caching results locally (TTL 10m, Max 200) to keep LLMs updated.
- **EMA-based Smart Routing & Recovery Loop (`smart-router.js`)** — Classifies user prompts using pattern maps and routes queries to providers based on capability profiles, EMA latencies (`new_avg = old_avg * 0.7 + call_time * 0.3`), and health states. Temporarily disables a provider if it hits 3 consecutive errors.
- **Intelligent Memory Decay & Fact Harvesting (`memory-intelligence.js`)** — Automatically harvests user facts, tech stacks, and preferences from conversation inputs. Scores the quality of extracted facts and implements a 7-day half-life decay function, archiving facts that fall below a 0.10 score.
- **Risk-Weighted Safety Gating & Interactive Suggest Mode (`permissions.py`)** — Scores agent code blocks based on risk weights (e.g. `rm -rf`, `os.system` are weight 3; `pip install` is weight 2). Halt execution for manual confirmation in **Smart Mode** if risk score `>= 3`, or output an interactive `[SUGGEST]` block of alternatives in **Suggest Mode** and wait for user selection.
- **CDP Chrome Automation Driver (`tools/browser_cdp.py`)** — Standalone, 2200-line browser automation engine in Python that interfaces Google Chrome over CDP/WebSockets without Selenium or WebDriver dependencies, enabling the agent to open tabs, type, click, capture console logs, and take screenshots.
- **Context Compaction Pipeline (`pruner.cjs` & `condenser.cjs`)** — Implements token-budgeted pruning to replace verbose tool outputs with brief text summaries (e.g., `[read_file] src/server.js (15,223 chars)`) and trims assistant tool arguments. Implements a condenser that uses LLM summaries to replace middle conversation turns while leaving system prompts and recent turns intact.
- **FastAPI Console Origin Guard (`web/server.py`)** — Exposes routes on port 8500 protected by an origin-guard middleware blocking any CORS request not originating from loopback paths (`localhost` or `127.0.0.1`), and runs gateway health checks targeting `/v1/models`.
- **BYOK (Bring Your Own Key) Mode** — Use your own provider API keys instead of browser sessions. Supported providers: OpenAI, Anthropic, Google, Perplexity, and any **OpenAI-compatible** endpoint (Ollama, LM Studio, DeepSeek, Groq, OpenRouter, Together, Mistral, NVIDIA NIM, etc.) utilizing system-native OS keychain encryption (SafeStorage). Features per-provider multi-model selection and connection testing. (`electron/api/byok/`)
- **Proxima Agent Autonomous System** — Standalone local Python runtime (`proxima-agent/`) featuring:
  - **Self-Healing Run Loop** (`tools/execute.py` & `tools/self_heal.py`): Model code compilation within sandboxed workers, catching compiler/test failures and automatically patching runtime errors.
  - **Experience Learning DB** (`tools/learned_fixes.py`): Tracks execution failure->fix patterns in a local SQLite database to prevent repeating errors.
  - **Dual OCR Engine** (`tools/ocr.py`): Extract page/screen text using Tesseract OCR or macOS-native Vision APIs.
- **Proxima Agent Interactive CLI** — Interactive console shell (`proxima-agent`) supporting signal/crash trapping, runtime model selection, active file pinning, and session history management.
- **Codebase Packing & Symbol Slicing** — Specialized parser utility suite (`src/utils/`):
  - `codebase-packer.js`: Packages repositories into a single context payload with automated secret scanning and gitignore filtering.
  - `smart-slicer.js` & `symbol-extractor.js`: AST-like extraction of class/function symbols to minimize prompt context token overhead.
- **Local Cost Auditing System** — SQLite cost tracking engine (`src/cost/`) that audits raw token consumption, input/output counts, and estimated cost metrics across all active models.
- **Environment Diagnostics & Guardrails** — Runtime checks (`electron/env-check.cjs`) verifying Google Chrome, Tesseract OCR, and Linux window tools (`xdotool`, `wmctrl`), plus a pre-start script (`scripts/ensure-deps.mjs`) to auto-install missing packages.
- **New MCP Tools** — `web_scrape` (SSRF-guarded Markdown scraper), `ddg_search` (free web lookup), `run_workflow`, `run_loop`, `crew`, `proxima_cost_report`, `proxima_agentic_status`, and `analyze_file` (repository packer).
- **Streaming Responses** — SSE streaming from provider engines via a chunk callback (live token output).
- **Multi-Model Routing** — Target specific engine models dynamically (e.g. `gemini:flash`, `gemini:pro`, `gemini:auto`).
- **Offline Python Runtime Bundling** — Pinned wheels shipped with the app; the Python environment is set up offline, never downloaded from PyPI at runtime (`build/offline/`, `scripts/prepare-offline-python.mjs`, `electron/python-env.cjs`).
- **Cross-Platform Installers** — Windows (NSIS), macOS (dmg, x64+arm64), Linux (AppImage, deb).
- **Manual Cookie Import/Export** — Paste custom cookie sessions directly using EditThisCookie/Cookie-Editor format to sign a provider in (`set-cookies` / `get-cookies`).
- **Dependencies** — Added `@modelcontextprotocol/sdk` (official server standards), `zod` (strict schema validation), `better-sqlite3`, `onnxruntime-node`, and `electron-updater` (production auto-updating).
- **Full Test Suite** — Integrated JavaScript (`node --test`, `tests/`) and Python (`unittest`, `proxima-agent/tests/`) test suites, documented in `TESTING.md`.

### Changed
- **Response Capture is now Engine-Only:** Removed DOM scraping and DOM-typed response handlers. All provider responses come from the session-API engines (`electron/providers/engines/*`). Requests are serialized per provider, with a classified bounded retry (transient vs deterministic).
- **Modular Electron IPC Handlers:** Split bloated IPC main registration out of `main-v2.cjs` into specialized handlers in `electron/ipc/` (`cli.cjs`, `core.cjs`, and `settings.cjs`).
- **REST API Modularization:** Split `electron/rest-api.cjs` into `electron/api/rest-api.cjs` + `routes.cjs` (dependency-injection handler) + `tool-calling.cjs` + `pages/`, and gained BYOK/brain endpoints.
- **MCP Server Refactor:** Split single `src/mcp-server-v3.js` into modular `src/mcp/` handlers (`index`, `ipc-bridge`, `pipeline`, `helpers`, and `tools-*` modules) using a `registerTool` pattern.
- **Provider Layer Restructured:** `provider-api.cjs` → `providers/api.cjs` + `sender.cjs`; engine scripts moved to `providers/engines/`.
- **Tool Consolidation:** Consolidated search/content tools under generic `deep_search` and `content` interfaces.
- **Cache Integrity:** Clear cache on startup preserves active cookies and storage keys.
- **Version Bump:** Version bumped to 5.0.0.

### Removed
- **DOM scraping and DOM-typed send** — the typing-detection, response-polling, fingerprint-diffing, `debugDOM`, and DOM file-upload paths were removed once every provider had a working session-API engine. Failures are surfaced instead of falling back to reading the page.
- **Automatic all-provider cookie backup/restore** — replaced by manual cookie import + a Gemini-only backup before quit (Google session tokens rotate).

### Security
- SSRF protection on `web_scrape` / the Python web fetcher (DNS-resolves and rejects private/loopback/link-local/metadata addresses; IP-pins the vetted address).
- Prompt-injection scanner gates untrusted content before it enters system prompts.
- Agent safety gate fails **closed** for dangerous operations when running unattended (no console).

## [4.1.0]

### Added
- **Provider Engine System** — native browser-level communication (fetch + SSE)
  per provider, replacing pure DOM scraping; 3–10× faster with automatic DOM
  fallback still available in this release.
- **CLI tool** (`proxima ask/fix/debate/…`) with file context, git-diff piping,
  and JSON output.
- **WebSocket server** — real-time streaming at `ws://localhost:3210/ws`.
- **15 new MCP tools** — `chain_query`, `solve`, `debate`, `security_audit`,
  `verify`, `fix_error`, `build_architecture`, `write_tests`, `explain_error`,
  `convert_code`, `ask_selected`, `conversation_export`, `ask_perplexity`,
  `github_search`, `get_ui_reference`.
- **Interactive API docs** at `/docs`, `/cli`, `/ws` with a live chat widget.
- **Multi-model queries** — `model: "all"` or `model: ["claude", "chatgpt"]`.
- **Conversation export** and new REST functions (`security_audit`, `debate`),
  plus file upload via the `file` field.

### Fixed
- Staggered multi-provider queries to prevent UI freezes.
- Smart provider selection (coding → Claude, research → Perplexity).
- Response caching with TTL (5 min) and max-100 eviction.
- Rate-limit (429) detection and expired-session auto-recovery.
- Engine auto-injection on navigation with a duplicate guard.
- Claude conversation auto-recovery (404/410), ChatGPT SHA3-512 proof-of-work.
- 10 MB REST body limit with CORS headers; IPC socket-leak prevention.

---

[6.0.0]: https://github.com/Zen4-bit/Proxima/releases/tag/v6.0.0
[5.5.0]: https://github.com/Zen4-bit/Proxima/releases/tag/v5.5.0
[5.0.0]: https://github.com/Zen4-bit/Proxima/releases/tag/v5.0.0
[4.1.0]: https://github.com/Zen4-bit/Proxima/releases/tag/v4.1.0
