# Proxima Agent

Proxima Agent is an MCP server that lets web AI apps (ChatGPT, Claude, Gemini, Perplexity) work on the user's own computer. The Proxima desktop app starts it, shows the user a personal HTTPS link, asks for permission before actions, and stops it again.

The AI app is the brain: it plans, decides and calls tools. This package provides the tools, the permission checks, and the link.

---

## 1. How it fits together

```
AI app (cloud) ──HTTPS──► tunnel ──► http://127.0.0.1:<port>/mcp/<secret>
                                │
                    proxima_agent.mcp_server  (Streamable HTTP, JSON replies)
                       │            │               │
                  tool groups   permission      link manager
                  (tools/*)      policy         (tunnel, fallbacks)
                       │            │
                 proxima_agent.tools   ◄── stdin/stdout JSON lines ──► Proxima app
                 (files, code, shell,      (approvals, activity, policy,
                  browser, desktop, OCR)    regenerate / delete, ask_ai)
```

* **`mcp_server/serve.py`** runs the server. Only `/mcp/<secret>` reaches the MCP endpoint; every other path is a plain 404.
* **`mcp_server/link/`** keeps the link working. It tries, in order: a Cloudflare Quick Tunnel (`cloudflared`, found on the PC or downloaded once from Cloudflare's GitHub releases and checked against the release SHA-256), localhost.run over the system's SSH, and a direct link (router port by UPnP / NAT-PMP plus a Let's Encrypt certificate for the public IP). The first one that works is used; if it drops, the chain starts again and the app is told about the new link. Tunnel programs end with the agent (a Windows job object; on macOS / Linux a leftover is stopped on the next start). No Proxima-run server is involved.
* **`mcp_server/control.py`** is the channel to the Proxima app over stdin/stdout.
* **`mcp_server/runtime.py`** wraps every tool: permission check, activity events, automatic retry for read-only tools, output limits, and error hints from earlier fixes.
* **`mcp_server/policy.py`** holds the per-category choice (Ask / Always allow / Block) and detects risky actions in commands, Python code and UI clicks.

## 2. Tool groups

| Category | Tools |
|---|---|
| Read files & folders | `read_file` (images come back as images), `read_files`, `list_folder`, `file_info`, `search_in_files`, `find_files` |
| Create & edit files | `write_file`, `edit_file`, `multi_edit`, `insert_lines`, `delete_lines`, `append_to_file`, `create_folder`, `copy_path`, `move_path`, `delete_path` (Recycle Bin by default), `find_replace`, `rename_symbol` |
| Code analysis | `project_overview`, `code_index_health`, `find_definition`, `find_references`, `find_callers`, `find_implementations`, `change_impact`, `code_context`, `list_symbols`, `list_imports`, `check_code`, `compare_files` |
| Git | `git_status`, `git_diff`, `git_log`, `git_show`, `git_blame`, `git_commit`, `git_branch`, `git_stash` |
| Terminal commands | `run_command`, `start_process`, `process_output`, `stop_process`, `list_processes`, `edit_and_test` |
| Run Python code | `run_python` (persistent session, all helpers preloaded), `reset_python` |
| Browser control | `browser_open`, `browser_state`, `browser_click`, `browser_type`, `browser_press`, `browser_scroll`, `browser_select`, `browser_checkbox`, `browser_read`, `browser_screenshot`, `browser_tabs`, `browser_navigate`, `browser_wait`, `browser_run_js`, `browser_dialog`, `browser_upload`, `browser_drag` |
| Desktop apps, mouse & keyboard | `list_windows`, `desktop_connect`, `desktop_start_app`, `desktop_controls`, `desktop_click`, `desktop_type`, `desktop_read`, `desktop_select`, `desktop_checkbox`, `desktop_menu`, `desktop_keys`, `desktop_focus`, `mouse_click`, `keyboard_type`, `click_text_on_screen` |
| Screenshots & reading the screen | `screenshot`, `read_screen_text`, `read_image_text`, `find_text_on_screen` |
| Internet requests & downloads | `http_request` (local dev servers with `allow_local`), `download_file` |
| Agent memory | `remember`, `recall`, `list_memories`, `forget`, `save_skill`, `skill_result`, `save_lesson` |
| Ask other AI models | `list_ai_models`, `ask_ai` (through the Proxima app) |
| System info & checks | `set_working_folder`, `computer_info`, `current_state`, `verify`, `tool_help`, `tool_failure_report` |

The server also sends usage instructions when the AI app connects, and offers workflow prompts (`fix_bug`, `refactor`, `research_web`, `automate_app`).

`proxima-agent tools` prints the current list.

## 3. Permissions

Each category is **Always allow** (default), **Ask** or **Block**. Risky actions ask first in every category unless that kind of action is allowed too. When a call needs approval, the Proxima app shows *Allow once*, *Deny* or *Always allow*.

Risky actions ask even in an always-allowed category, unless the user has allowed that kind of action:
deleting files, changing system settings, formatting disks, shutting down, stopping programs, installing or removing software, rewriting Git history, deleting database data, payments, and hidden or encoded commands. Python code is scanned both as code and for the shell commands inside its strings.

## 4. Python helpers inside `run_python`

`run_python` runs in a persistent worker with everything from `proxima_agent.tools.code_env` already imported: file helpers (`read_file`, `write_file`, `edit_file`, `grep`, `find_files`, `dir_tree`), `lint` / `syntax_check`, `git_*`, `run_shell` / `powershell`, `http_get` / `http_post` / `download`, `screenshot`, `workspace()`, `verify()`, `computer`, and `list_tools()` / `describe_tool()` for discovery. The browser is `ChromeBrowser` from `proxima_agent.tools.browser_cdp`, desktop apps are `Desktop()` from `proxima_agent.tools.desktop`. The last screenshot saved during a run is returned as an image.

## 5. Running it yourself

```bash
cd proxima-agent
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -e .

proxima-agent tools                        # list tools
proxima-agent serve --local --allow-all    # http://127.0.0.1:8765/mcp/<secret>, for MCP Inspector or local clients
```

`--local` serves plain HTTP on 127.0.0.1 only, with no public link. Without the Proxima app, every approval is denied unless you pass `--allow-all`. `--staging` uses the certificate authority's test service.

Requires Python 3.11+.

## 6. Data

Everything stays in `~/.proxima-agent`: `remote/` (link secret, last link, tunnel settings, direct-link certificate and account key), `bin/` (downloaded `cloudflared`), `insights.db`, `memory.db`, `skills.db`, `learned_fixes.json`, `strategies.json`, the code index in `code-index/`, background process logs in `processes/`, and the browser profile. Screenshots go to `~/Proxima/screenshots`.

## 7. Tests

```bash
python -m unittest discover -s tests -p "test_*.py"
```
