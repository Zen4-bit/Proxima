# Building & Deploying Proxima (Windows / macOS / Linux)

This document covers how Proxima is packaged for each OS, how the bundled
Python agent is provisioned on end-user machines, and the security defaults
that apply to production builds.

## 1. Build commands

```bash
npm install            # install Node deps (run on each target OS for native modules)

npm run build:win      # Windows  → NSIS installer (.exe) [x64]
npm run build:mac      # macOS    → DMG [x64 + arm64]
npm run build:linux    # Linux    → AppImage + .deb [x64]
npm run build:all      # all three (only on a host that can target them)
```

> **Important:** electron-builder cannot cross-compile everything from one OS.
> Build Windows on Windows, macOS on macOS (required for signing/notarization),
> and Linux on Linux (or in CI with a matrix of runners).

## 2. What gets bundled

`package.json > build.extraResources` ships:

- `src/tools/py`, `data` — runtime assets.
- `proxima-agent/` — the full Python agent **source**, with the dev `.venv`,
  `__pycache__`, `*.egg-info`, and tests **excluded** via filter.
- `build/wheels/*.whl` — shipped as `agent-wheel` to enable direct wheel installation into the user's managed environment without source directory writes.
- `build/offline/python` and `build/offline/wheels` — shipped as `python` and `wheels` when pre-populated for fully offline installations (see §3a).

The dev virtualenv is intentionally **never** bundled — a venv hardcodes
absolute interpreter paths and is not relocatable across machines or OSes.

## 3. First-run Python provisioning

The Python agent (the MCP server behind the Proxima Agent link) needs a real Python
environment on the user's machine. On first launch, `electron/python-env.cjs`:

1. Locates the bundled `proxima-agent` source.
2. Picks a **base interpreter** — preferring a **bundled standalone Python**
   (`resources/python`, if shipped — see §3a) so **no system Python is needed**;
   otherwise a system Python ≥ 3.11 (`py -3` / `python3` / version-specific).
3. Creates a **managed venv** under the per-user data dir
   (`userData/py-env`) — a writable location, never Program Files.
4. Installs the agent into that venv — **offline-first**: if a bundled
   wheelhouse (`resources/wheels`) is present, it installs with
   `pip --no-index --find-links` (no internet); otherwise it installs from PyPI
   with retries. If the offline set is incomplete it transparently falls back
   to online so the user is never stuck.
5. Caches the resulting interpreter for fast subsequent launches.

This runs in the background and reports progress to the UI via the
`python-env-progress` / `env-status` IPC channels. If no Python is available
(no bundle and no system Python), the app shows a non-blocking banner with
install guidance and a **Retry setup** button (no silent failures).

The agent controller (`electron/agent/remote-agent.cjs`) resolves the
interpreter through this manager, preferring the managed venv, then a dev
`.venv` (local development only), then the bundled/system Python.

## 3a. Optional offline bundle (advanced)

`python-env.cjs` provisions the agent with pip: if a prebuilt wheelhouse is
bundled at `resources/wheels`, it installs strictly offline (`pip --no-index`);
otherwise it installs the agent and its dependencies from PyPI on first run
(needs internet once, then reuses the cached venv).

`package.json > build.extraResources` copies `build/offline/python` and
`build/offline/wheels` into the app as `resources/python` and `resources/wheels`
when present. These folders are git-ignored (large + platform-specific) and only
placeholders are committed, so a build with no offline bundle still succeeds and
falls back to system Python + PyPI. Populating them (with a relocatable CPython
and a `pip wheel` wheelhouse for the target OS/arch) is left to the maintainer;
Proxima no longer ships a script that auto-downloads a Python interpreter.

## 3b. Run from source (macOS / Linux / Windows)

Install the prerequisites yourself, then run:

```bash
# Prerequisites: Node.js >= 18 and Python >= 3.11 on PATH
npm install       # installs Node deps (also runs automatically on `npm start`)
npm start         # launches Proxima; the agent venv is provisioned on first run
```

On first launch, `python-env.cjs` creates a managed venv from your system
Python and installs the agent (offline from the bundled wheelhouse if present,
otherwise from PyPI).

## 4. Native dependency detection

`electron/env-check.cjs` validates optional native tools at startup and surfaces
the result in the UI banner:

| Dependency        | Required | Feature                         | Notes |
|-------------------|----------|---------------------------------|-------|
| Python 3.11+      | Yes      | Proxima Agent (tools for AI apps) | Provisioned automatically if present |
| Google Chrome     | Yes*     | Browser automation (CDP)         | *for browser-control features |
| Tesseract OCR     | No       | Screen text reading              | macOS has a native OCR fallback |
| xdotool + wmctrl  | No (Linux)| Desktop window control          | `apt install xdotool wmctrl` |

## 5. Security defaults (production)

- **Local API auth is enforced when a key is configured.** Once the user
  generates an API key, requests without a valid `Authorization: Bearer` token
  (or `x-api-key` header) are rejected (`401`), including WebSocket upgrades
  (`?api_key=` is accepted there). The `Origin` header never stands in for the
  key. With no key configured, only loopback access is allowed and the UI flags
  the "open" state.
- **Host header is checked.** Only `localhost`, `127.0.0.1` and `[::1]` (plus any
  names in `PROXIMA_ALLOWED_HOSTS`) are served, which blocks DNS-rebinding pages.
- **CORS is locked to loopback origins.** The gateway can execute code and
  automate the desktop, so cross-origin browser requests from non-localhost
  sites are rejected (`403`). No wildcard `Access-Control-Allow-Origin`.
- **The server binds to `127.0.0.1` only.** The one exception is the Proxima
  Agent link, and only while the user has it turned on: HTTPS, served from the
  user's PC, behind a long secret path that can be regenerated or deleted in the app.
- **Agent permissions:** every tool group starts on *Always allow*, so everyday
  work runs without prompts. Risky actions (deleting files, formatting disks,
  shutting down, installing or removing software, stopping programs, changing
  system settings, rewriting Git history, deleting database data, payments,
  hidden or encoded code) always ask in the app first, unless the user allows
  that kind of action. Any group can be set to *Ask* or *Block* in
  Settings → Proxima Agent.

## 6. macOS signing & notarization (required for distribution)

The DMG build sets `hardenedRuntime: true` and uses
`build/entitlements.mac.plist`. To distribute outside a developer machine you
must sign and notarize:

1. Provide an Apple Developer ID certificate in the keychain.
2. Set `CSC_LINK` / `CSC_KEY_PASSWORD` (or use keychain) for signing.
3. Set `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, `APPLE_TEAM_ID` for
   notarization (electron-builder runs notarize automatically when present).

Unsigned builds will be blocked by Gatekeeper on other users' Macs.

## 7. Uninstall & data removal

**Windows (.exe / NSIS):** on uninstall the user is asked *"Also remove all
Proxima data and settings?"* (`build/installer.nsh` → `customUnInstall`,
wired via `nsis.include`):

- **Yes** → deletes the Electron userData (`%APPDATA%\Proxima`): settings, the
  managed venv, the auto-downloaded Python runtime, saved API keys and the CLI
  shim, plus any `%LOCALAPPDATA%\Proxima`. It also deletes the agent's folder
  `%USERPROFILE%\.proxima-agent` (memory, code index, link files and the agent's
  own browser profile with its logins) and what the earlier agent left in
  `%USERPROFILE%\.proxima`. The user's folders are used even for an all-users
  install.
- **No** (and the silent/unattended default) → app is removed but data is kept
  for a future reinstall. An update never asks and never removes data.

Files the agent created in the user's home `Proxima` workspace are **never**
deleted (that's the user's own content).

**macOS / Linux:** `bash scripts/uninstall.sh` mirrors this choice (`--purge` to
remove data non-interactively, `--keep-data` to keep it). Quit Proxima first; the
script stops if Proxima is still running. It always removes the `proxima`
command (the shim, Proxima's own `/usr/local/bin/proxima` link and the
`# Proxima CLI` line in shell profiles, without leaving `.bak` files) and the
build files of the source folder. App data lives at
`~/Library/Application Support/Proxima` (macOS) or `~/.config/Proxima` (Linux);
a run from source (`npm start`) uses `proxima` instead of `Proxima` there. The
agent keeps its data in `~/.proxima-agent`.

## 8. Pre-release checklist

- [ ] `npm test` passes.
- [ ] A test run of the Release workflow is green (Actions → Release → Run workflow; see §9).
- [ ] Smoke-test each installer on a **clean VM** (no dev tools installed):
      app launches, env banner appears, Python setup completes, a provider
      loads, and a chat round-trip works.
- [ ] macOS build is signed + notarized.
- [ ] API key generation + auth enforcement verified.

## 9. Releasing on GitHub (automatic builds)

`.github/workflows/release.yml` builds all three installers on GitHub's machines and
publishes them as a GitHub release:

1. Write the notes under `## [Unreleased]` in `CHANGELOG.md` (or under
   `## [5.6.0] - <date>`) and commit your work.
2. Run `npm version 5.6.0` (or `npm version patch` / `npm version minor`). It first runs
   the checks GitHub runs (clean install from `package-lock.json`, syntax checks); if one
   fails, nothing is changed. Then it writes the version into `package.json`,
   `package-lock.json` and every other place that names the current version (the agent
   package and its `uv.lock`, the SDK, `docs/openapi.json`, the README and
   `docs/architecture.md`: `TARGETS` in `scripts/sync-version.mjs`) and the CHANGELOG
   heading, commits `Proxima v5.6.0` and tags `v5.6.0`.
3. Run `git push --follow-tags`.

The tag starts the builds: Windows (`.exe`), macOS (`.dmg` for Intel and Apple Silicon)
and Linux (`.AppImage`, `.deb`). The release appears only after all three have built,
with that version's CHANGELOG notes (or GitHub's automatic notes when there are none)
and the `latest*.yml` files the in-app updater reads. A tag with a hyphen
(`v5.6.0-beta.1`) becomes a pre-release, which the updater does not offer to users.

To try the builds without a release: Actions → Release → Run workflow. The installers
can be downloaded from the run page for 7 days.

If a build fails, no release is made. A one-off failure: use **Re-run failed jobs** on
the run page. A fix in the code: delete the tag (`git push --delete origin v5.6.0`,
`git tag -d v5.6.0`), commit the fix, tag again (`git tag -a v5.6.0 -m "Proxima v5.6.0"`)
and run `git push --follow-tags`.

The installers are unsigned: Windows shows a SmartScreen warning and macOS asks users to
allow the app (see the README). In-app updates work on Windows and with the Linux
AppImage; on macOS they need a signed app (§6).
