// Proxima — Python Environment Manager.
// Manages creation, caching, and dependency installation for the virtualenv running proxima-agent.

const { app } = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');
const { spawnSync, spawn } = require('child_process');

const IS_WIN = process.platform === 'win32';
const MIN_PY_MINOR = 11;
const PROBE_TIMEOUT_MS = 8000;
const INSTALL_MARKER = 'proxima-install.json';

// Forces UTF-8 so non-ASCII paths survive in Python's output.
function _pyEnv() {
    return { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' };
}

function getAgentSourceDir() {
    const candidates = [];
    if (process.resourcesPath) {
        candidates.push(path.join(process.resourcesPath, 'proxima-agent'));
    }
    candidates.push(path.join(__dirname, '..', 'proxima-agent'));
    candidates.push(path.join(process.cwd(), 'proxima-agent'));
    for (const c of candidates) {
        if (fs.existsSync(path.join(c, 'pyproject.toml'))) return c;
    }
    return null;
}

function getManagedEnvDir() {
    const base = app && app.getPath ? app.getPath('userData') : path.join(os.homedir(), '.proxima-agent');
    return path.join(base, 'py-env');
}

// Locate bundled CPython and offline prebuilt wheelhouses if present.
function _firstExisting(paths) {
    for (const p of paths) {
        try { if (p && fs.existsSync(p)) return p; } catch { }
    }
    return null;
}

function getBundledPythonDir() {
    return _firstExisting([
        process.resourcesPath && path.join(process.resourcesPath, 'python'),
        path.join(__dirname, '..', 'python'),
        path.join(__dirname, '..', 'build', 'offline', 'python'),
    ]);
}

function bundledPythonExe() {
    const dir = getBundledPythonDir();
    if (!dir) return null;
    const names = IS_WIN
        ? ['python.exe', path.join('python', 'python.exe'), path.join('install', 'python.exe')]
        : ['bin/python3', 'bin/python', 'python/bin/python3', 'install/bin/python3'];
    return _firstExisting(names.map((n) => path.join(dir, n)));
}

function getWheelhouseDir() {
    const dir = _firstExisting([
        process.resourcesPath && path.join(process.resourcesPath, 'wheels'),
        path.join(__dirname, '..', 'wheels'),
        path.join(__dirname, '..', 'build', 'offline', 'wheels'),
    ]);
    if (dir) {
        try {
            if (fs.readdirSync(dir).some((f) => f.endsWith('.whl'))) return dir;
        } catch { }
    }
    return null;
}

function getBundledWheel() {
    // In development the source tree is newer than any wheel left in build/wheels.
    const dirs = app && app.isPackaged
        ? [process.resourcesPath && path.join(process.resourcesPath, 'agent-wheel')]
        : [];
    for (const dir of dirs) {
        if (!dir) continue;
        try {
            const files = fs.readdirSync(dir).filter((f) => f.endsWith('.whl') && f.startsWith('proxima_agent'));
            if (files.length > 0) return path.join(dir, files[0]);
        } catch { }
    }
    return null;
}

function venvPythonPath(envDir) {
    return IS_WIN
        ? path.join(envDir, 'Scripts', 'python.exe')
        : path.join(envDir, 'bin', 'python');
}

function _pythonVersion(exe) {
    try {
        const r = spawnSync(exe, ['-c', 'import sys;print(sys.version_info[0],sys.version_info[1])'], {
            encoding: 'utf8', timeout: PROBE_TIMEOUT_MS, env: _pyEnv(), windowsHide: true,
        });
        if (r.status !== 0 || !r.stdout) return null;
        const [maj, min] = r.stdout.trim().split(/\s+/).map(Number);
        return { major: maj, minor: min };
    } catch {
        return null;
    }
}

function findSystemPython() {
    const candidates = [];
    if (IS_WIN) {
        candidates.push(['py', ['-3']]);
        candidates.push(['python', []]);
        candidates.push(['python3', []]);
    } else {
        candidates.push(['python3', []]);
        candidates.push(['python3.12', []]);
        candidates.push(['python3.11', []]);
        candidates.push(['python', []]);
    }

    for (const [cmd, prefixArgs] of candidates) {
        try {
            const probe = spawnSync(cmd, [...prefixArgs, '-c', 'import sys;print(sys.executable)'], {
                encoding: 'utf8', timeout: PROBE_TIMEOUT_MS, env: _pyEnv(), windowsHide: true,
            });
            if (probe.status === 0 && probe.stdout) {
                const exe = probe.stdout.trim().split('\n').pop().trim();
                const ver = exe && _pythonVersion(exe);
                if (ver && (ver.major > 3 || (ver.major === 3 && ver.minor >= MIN_PY_MINOR))) {
                    return exe;
                }
            }
        } catch {
        }
    }
    return null;
}

function findBaseInterpreter() {
    const bundled = bundledPythonExe();
    if (bundled) {
        const ver = _pythonVersion(bundled);
        if (ver && (ver.major > 3 || (ver.major === 3 && ver.minor >= MIN_PY_MINOR))) {
            return { exe: bundled, bundled: true };
        }
    }
    const sys = findSystemPython();
    if (sys) return { exe: sys, bundled: false };

    return null;
}

let _state = {
    status: 'unknown',
    pythonPath: null,
    message: '',
};

let _provisioningPromise = null;

// Run a child process asynchronously without blocking the event loop.
function _spawnAsync(cmd, args, { cwd, timeout = 0 } = {}) {
    return new Promise((resolve) => {
        let proc;
        try {
            proc = spawn(cmd, args, { cwd, windowsHide: true, detached: !IS_WIN, env: _pyEnv() });
        } catch (e) {
            resolve({ status: -1, stdout: '', stderr: String(e && e.message || e) });
            return;
        }

        let stdout = '';
        let stderr = '';
        let done = false;
        let timer = null;

        const finish = (status, extraErr) => {
            if (done) return;
            done = true;
            if (timer) clearTimeout(timer);
            if (extraErr) stderr += (stderr ? '\n' : '') + extraErr;
            resolve({ status, stdout, stderr });
        };

        if (proc.stdout) proc.stdout.on('data', (d) => { stdout += d.toString(); });
        if (proc.stderr) proc.stderr.on('data', (d) => { stderr += d.toString(); });
        proc.on('error', (e) => finish(-1, String(e && e.message || e)));
        proc.on('close', (code) => finish(code == null ? -1 : code));

        if (timeout > 0) {
            timer = setTimeout(() => {
                // Kill the entire child process tree to prevent orphan processes.
                try {
                    if (IS_WIN) {
                        spawnSync('taskkill', ['/T', '/F', '/PID', String(proc.pid)], { windowsHide: true });
                    } else {
                        try { process.kill(-proc.pid, 'SIGKILL'); }
                        catch { try { proc.kill('SIGKILL'); } catch { } }
                    }
                } catch { }
                finish(-1, `timed out after ${timeout}ms`);
            }, timeout);
        }
    });
}

function getStatus() {
    return { ..._state };
}

function isInterpreterUsable(exe, requireAgent = false) {
    if (!exe) return false;
    try {
        if (!fs.existsSync(exe)) return false;
        const code = requireAgent
            ? 'import sys, mcp.server.mcpserver, proxima_agent.mcp_server.policy; sys.exit(0)'
            : 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)';
        const r = spawnSync(exe, ['-c', code], {
            encoding: 'utf8',
            timeout: 15000,
            windowsHide: true,
            env: _pyEnv(),
        });
        return r.status === 0;
    } catch {
        return false;
    }
}

function _installIdentity() {
    const parts = [];
    const wheel = getBundledWheel();
    if (wheel) {
        try { parts.push(`wheel=${path.basename(wheel)}:${fs.statSync(wheel).size}`); } catch { }
    }
    const agentDir = getAgentSourceDir();
    if (agentDir) {
        try {
            const crypto = require('crypto');
            const toml = fs.readFileSync(path.join(agentDir, 'pyproject.toml'));
            parts.push('requirements=' + crypto.createHash('sha256').update(toml).digest('hex').slice(0, 16));
        } catch { }
    }
    return parts.join(';') || 'unknown';
}

function _installedIdentity(envDir) {
    try {
        return JSON.parse(fs.readFileSync(path.join(envDir, INSTALL_MARKER), 'utf8')).identity || null;
    } catch {
        return null;
    }
}

function _markInstalled(envDir) {
    try {
        fs.writeFileSync(path.join(envDir, INSTALL_MARKER), JSON.stringify({ identity: _installIdentity(), installedAt: Date.now() }));
    } catch (e) {
        console.warn('[PyEnv] Could not save install marker:', e.message);
    }
}

function getReadyInterpreter() {
    const envDir = getManagedEnvDir();
    const py = venvPythonPath(envDir);
    if (_installedIdentity(envDir) !== _installIdentity()) return null;
    if (isInterpreterUsable(py, true)) return py;
    return null;
}

function ensureEnvironmentAsync(onProgress = () => { }) {
    if (_provisioningPromise) return _provisioningPromise;

    const log = (m) => { try { onProgress(m); } catch { } console.log('[PyEnv]', m); };

    _provisioningPromise = (async () => {
        const existing = getReadyInterpreter();
        if (existing) {
            _state = { status: 'ready', pythonPath: existing, message: 'Python environment ready' };
            return { ok: true, pythonPath: existing, status: 'ready' };
        }

        const agentDir = getAgentSourceDir();
        if (!agentDir) {
            _state = { status: 'error', pythonPath: null, message: 'Bundled agent source not found' };
            log(_state.message);
            return { ok: false, pythonPath: null, status: 'error' };
        }

        const sysPython = findBaseInterpreter();
        if (!sysPython) {
            _state = {
                status: 'missing-python',
                pythonPath: null,
                message: 'Python 3.11+ is required but was not found. Please install Python 3.11 or newer from https://www.python.org/downloads/ (on Windows, enable "Add Python to PATH" during install) and restart Proxima.',
            };
            log(_state.message);
            return { ok: false, pythonPath: null, status: 'missing-python' };
        }
        return _provisionWithBase(sysPython.exe, sysPython.bundled, agentDir, log);
    })();

    _provisioningPromise.finally(() => { _provisioningPromise = null; });

    return _provisioningPromise;
}

async function _provisionWithBase(basePython, bundled, agentDir, log) {
    if (bundled) log('Using bundled/standalone Python runtime (no system Python required)');

    const envDir = getManagedEnvDir();
    _state = { status: 'installing', pythonPath: null, message: 'Setting up Python environment…' };

    try {
        const py = venvPythonPath(envDir);

        const createVenv = async () => {
            log(`Creating venv at ${envDir}`);
            fs.mkdirSync(path.dirname(envDir), { recursive: true });
            const venv = await _spawnAsync(basePython, ['-m', 'venv', envDir], { timeout: 120000 });
            if (venv.status !== 0) {
                throw new Error(`venv creation failed: ${(venv.stderr || venv.stdout || '').trim()}`);
            }
        };
        const removeVenv = () => {
            try { fs.rmSync(envDir, { recursive: true, force: true }); } catch (e) { log(`Could not remove the old environment: ${e.message}`); }
        };

        let fresh = false;
        if (fs.existsSync(envDir) && !isInterpreterUsable(py)) {
            log('The Python environment is damaged; creating it again');
            removeVenv();
        }
        if (!fs.existsSync(py)) {
            await createVenv();
            fresh = true;
        }

        const bundledWheel = getBundledWheel();
        const wheelhouse = getWheelhouseDir();

        // Best effort: the install below works with the existing pip when offline.
        await _spawnAsync(
            py,
            ['-m', 'pip', 'install', '--disable-pip-version-check', '--retries', '0', '--timeout', '8', '--upgrade', 'pip'],
            { timeout: 60000 }
        );

        const pipInstall = (extra, opts) => _spawnAsync(
            py, ['-m', 'pip', 'install', '--disable-pip-version-check', ...extra], { timeout: 600000, ...opts });

        const installAgent = async () => {
            // Uninstall first so pip reinstalls even when the version number is unchanged.
            await _spawnAsync(py, ['-m', 'pip', 'uninstall', '-y', '--disable-pip-version-check', 'proxima-agent'], { timeout: 120000 });
            if (bundledWheel) {
                log(`Installing proxima-agent from bundled wheel: ${path.basename(bundledWheel)}`);
                if (wheelhouse) {
                    const offline = await pipInstall(['--no-index', '--find-links', wheelhouse, bundledWheel]);
                    if (offline.status === 0) return offline;
                    log('Some packages are not in the bundled set; downloading them…');
                    return pipInstall(['--retries', '5', '--find-links', wheelhouse, bundledWheel]);
                }
                return pipInstall(['--retries', '5', bundledWheel]);
            }
            if (wheelhouse) {
                log('Installing proxima-agent from offline wheelhouse…');
                const offline = await pipInstall(['--no-index', '--find-links', wheelhouse, '.'], { cwd: agentDir });
                if (offline.status === 0) return offline;
                return pipInstall(['--retries', '5', '--find-links', wheelhouse, '.'], { cwd: agentDir });
            }
            log('Installing proxima-agent from source (dev mode)…');
            return pipInstall(['--retries', '5', '.'], { cwd: agentDir });
        };

        let install = await installAgent();
        if (install.status !== 0 && !fresh) {
            log('Install failed; trying again in a fresh environment');
            removeVenv();
            await createVenv();
            install = await installAgent();
        }

        if (install.status !== 0) {
            throw new Error(
                `pip install failed (${bundledWheel ? 'bundled wheel may be incompatible' : wheelhouse ? 'offline wheels may be incomplete for this OS/arch' : 'check your internet connection'}): ` +
                `${(install.stderr || install.stdout || '').trim().slice(-500)}`
            );
        }

        const verify = await _spawnAsync(py, ['-c', 'import mcp.server.mcpserver, proxima_agent.mcp_server.policy'], { timeout: 30000 });
        if (verify.status !== 0) {
            throw new Error(`agent installed but import failed: ${(verify.stderr || '').trim().slice(-300)}`);
        }

        _markInstalled(envDir);
        _state = { status: 'ready', pythonPath: py, message: 'Python environment ready' };
        log('Python environment ready');
        return { ok: true, pythonPath: py, status: 'ready' };
    } catch (e) {
        _state = { status: 'error', pythonPath: null, message: String(e.message || e) };
        log(`Setup error: ${_state.message}`);
        return { ok: false, pythonPath: null, status: 'error' };
    }
}

function resolveInterpreter() {
    const ready = getReadyInterpreter();
    if (ready) return ready;

    const agentDir = getAgentSourceDir();
    if (agentDir) {
        const devVenv = IS_WIN
            ? path.join(agentDir, '.venv', 'Scripts', 'python.exe')
            : path.join(agentDir, '.venv', 'bin', 'python');
        if (isInterpreterUsable(devVenv, true)) return devVenv;
    }

    const base = findBaseInterpreter();
    if (base && isInterpreterUsable(base.exe, true)) {
        return base.exe;
    }

    return null;
}

async function ensureReadyInterpreter(onProgress = () => { }) {
    const current = resolveInterpreter();
    if (current) return current;
    const res = await ensureEnvironmentAsync(onProgress);
    if (res && res.ok && res.pythonPath && isInterpreterUsable(res.pythonPath, true)) {
        return res.pythonPath;
    }
    return resolveInterpreter();
}

module.exports = {
    getAgentSourceDir,
    getManagedEnvDir,
    getBundledPythonDir,
    bundledPythonExe,
    getBundledWheel,
    getWheelhouseDir,
    findSystemPython,
    findBaseInterpreter,
    getReadyInterpreter,
    ensureEnvironmentAsync,
    ensureReadyInterpreter,
    resolveInterpreter,
    isInterpreterUsable,
    getStatus,
    MIN_PY_MINOR,
};
