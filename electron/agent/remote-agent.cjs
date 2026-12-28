// Proxima — Remote Agent Controller.

const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const readline = require('readline');

const CATEGORIES = [
    { id: 'read_files', label: 'Read files & folders', hint: 'Open files, list folders and search text.', def: 'always' },
    { id: 'edit_files', label: 'Create & edit files', hint: 'Write, change, move or delete files.', def: 'always' },
    { id: 'code', label: 'Code analysis', hint: 'Understand projects, find code, check for errors.', def: 'always' },
    { id: 'git', label: 'Git', hint: 'See changes and history, commit, switch branches.', def: 'always' },
    { id: 'terminal', label: 'Terminal commands', hint: 'Run commands and keep programs running.', def: 'always' },
    { id: 'python', label: 'Run Python code', hint: 'Run scripts that can do almost anything on this PC.', def: 'always' },
    { id: 'browser', label: 'Browser control', hint: 'Open sites, click, type and read pages in Chrome.', def: 'always' },
    { id: 'desktop', label: 'Desktop apps, mouse & keyboard', hint: 'Use other apps on this PC.', def: 'always' },
    { id: 'screen', label: 'Screenshots & reading the screen', hint: 'See what is on the screen.', def: 'always' },
    { id: 'internet', label: 'Internet requests & downloads', hint: 'Call websites and download files.', def: 'always' },
    { id: 'memory', label: 'Agent memory', hint: 'Remember your preferences and how tasks were done.', def: 'always' },
    { id: 'ai', label: 'Ask other AI models', hint: 'Get a second opinion from the AIs connected in Proxima.', def: 'always' },
    { id: 'system', label: 'System info & checks', hint: 'Basic info about this PC and result checks.', def: 'always' },
];
const RISKS = {
    delete: 'Deletes files or folders',
    system: 'Changes system settings',
    disk: 'Formats or partitions a disk',
    power: 'Shuts down or restarts the computer',
    process: 'Stops running programs',
    packages: 'Installs or removes software',
    git: 'Rewrites or deletes Git history',
    database: 'Deletes database data',
    money: 'Payments or purchases',
    hidden: 'Runs hidden or encoded code',
};
const VALID = new Set(['ask', 'always', 'deny']);
const MAX_ACTIVITY = 200;
const MAX_RESTARTS = 3;
const STABLE_MS = 2 * 60 * 1000;

function agentDataDir() {
    return process.env.PROXIMA_DATA_DIR || path.join(os.homedir(), '.proxima-agent');
}

function createRemoteAgent(deps) {
    const { loadSettings, saveSettings, getWindow, resolvePython, agentDir, askAi, listAi, notify } = deps;
    const launch = deps.spawn || spawn;
    let proc = null;
    let stopping = false;
    let installing = false;
    let restarts = 0;
    let deleting = false;
    let status = { state: 'off' };
    const pending = new Map();
    const activity = [];

    function config() {
        const s = loadSettings();
        const saved = (s && s.remoteAgent) || {};
        const categories = {};
        for (const c of CATEGORIES) {
            const v = saved.categories && saved.categories[c.id];
            categories[c.id] = VALID.has(v) ? v : c.def;
        }
        const alwaysRisks = Array.isArray(saved.alwaysRisks) ? saved.alwaysRisks.filter((r) => RISKS[r]) : [];
        return { enabled: !!saved.enabled, categories, alwaysRisks };
    }

    function saveConfig(patch) {
        const s = loadSettings();
        s.remoteAgent = { ...config(), ...patch };
        saveSettings(s);
        return s.remoteAgent;
    }

    function broadcast(kind, payload) {
        const win = getWindow();
        if (win && !win.isDestroyed()) win.webContents.send('remote-agent-event', { kind, ...payload });
    }

    function send(message) {
        if (!proc || !proc.stdin || proc.stdin.destroyed) return false;
        try {
            proc.stdin.write(JSON.stringify(message) + '\n');
            return true;
        } catch (e) {
            return false;
        }
    }

    function pushPolicy() {
        const c = config();
        send({ type: 'policy', categories: c.categories, always_risks: c.alwaysRisks });
    }

    function setStatus(next) {
        status = { ...status, ...next };
        broadcast('status', { status });
    }

    function addActivity(entry) {
        if (entry.call !== undefined) {
            const existing = activity.find((a) => a.call === entry.call);
            if (existing) {
                Object.assign(existing, entry);
                broadcast('activity', { entry: existing });
                return;
            }
        }
        activity.unshift(entry);
        if (activity.length > MAX_ACTIVITY) activity.length = MAX_ACTIVITY;
        broadcast('activity', { entry });
    }

    function showApproval(request) {
        pending.set(request.id, request);
        broadcast('approval', { request });
        const win = getWindow();
        if (win && !win.isDestroyed()) {
            if (win.isMinimized()) win.restore();
            if (!win.isVisible()) win.show();
            win.focus();
        }
        try {
            notify('Proxima Agent needs your permission', request.summary || request.category_label);
        } catch (e) { }
    }

    async function handleCall(message) {
        const params = message.params || {};
        let reply;
        try {
            if (message.method === 'ask_ai') reply = await askAi(params);
            else if (message.method === 'list_ai') reply = { ok: true, models: await listAi() };
            else reply = { ok: false, error: `Unknown request: ${message.method}` };
        } catch (e) {
            reply = { ok: false, error: e.message };
        }
        send({ type: 'call_result', id: message.id, ...reply });
    }

    function handleMessage(message) {
        switch (message.type) {
            case 'status': {
                const { type, ...rest } = message;
                if (rest.state === 'ready') restarts = 0;
                if (rest.state === 'ready' && rest.reason === 'address_changed') {
                    try {
                        notify('Your Proxima Agent link changed', 'Open Proxima and copy the new link into your AI apps.');
                    } catch (e) { }
                }
                setStatus({
                    ...rest,
                    error_code: rest.error_code || null,
                    detail: rest.detail || null,
                    reason: rest.reason || null,
                    retry_in: rest.retry_in || null,
                });
                break;
            }
            case 'activity':
                addActivity(message);
                break;
            case 'approval_request':
                showApproval(message);
                break;
            case 'request_expired':
                if (pending.delete(message.id)) broadcast('approval-closed', { id: message.id, reason: 'expired' });
                break;
            case 'call':
                handleCall(message);
                break;
            case 'hello':
                pushPolicy();
                break;
            case 'log':
                console.log('[RemoteAgent]', message.message);
                break;
            default:
                break;
        }
    }

    function start() {
        if (proc) return { success: true };
        if (installing) return { success: true, pending: true };
        const py = resolvePython();
        if (!py && deps.ensurePython) {
            installing = true;
            setStatus({ state: 'starting', error_code: null, detail: null, url: null });
            Promise.resolve()
                .then(() => deps.ensurePython())
                .catch(() => null)
                .then((ready) => {
                    installing = false;
                    if (!config().enabled) return setStatus({ state: 'off', url: null });
                    if (ready && resolvePython()) return start();
                    setStatus({ state: 'error', error_code: 'setup_needed', url: null });
                });
            return { success: true, pending: true };
        }
        if (!py) {
            setStatus({ state: 'error', error_code: 'setup_needed', url: null });
            return { success: false, error: 'setup_needed' };
        }
        stopping = false;
        setStatus({ state: 'starting', error_code: null, detail: null, url: null });
        const env = { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUNBUFFERED: '1' };
        delete env.PYTHONPATH;
        delete env.PYTHONHOME;
        const args = ['-m', 'proxima_agent.mcp_server', '--connected'];
        if (process.env.PROXIMA_ACME_STAGING === '1') args.push('--staging');
        const child = launch(py, args, { cwd: agentDir() || process.cwd(), env, windowsHide: true });
        const startedAt = Date.now();
        proc = child;

        readline.createInterface({ input: child.stdout }).on('line', (line) => {
            let message;
            try { message = JSON.parse(line); } catch (e) { return; }
            if (message && typeof message === 'object') handleMessage(message);
        });
        let errTail = '';
        child.stderr.on('data', (d) => {
            const text = d.toString();
            errTail = (errTail + text).slice(-4000);
            console.error('[RemoteAgent]', text.trim().slice(0, 500));
        });
        child.on('error', (err) => {
            console.error('[RemoteAgent] spawn failed:', err.message);
            if (proc === child && child.exitCode === null && !child.pid) {
                proc = null;
                setStatus({ state: 'error', error_code: 'setup_needed', detail: err.message, url: null });
            }
        });
        child.on('exit', (code) => {
            if (proc === child) proc = null;
            closePendingApprovals('stopped');
            if (Date.now() - startedAt > STABLE_MS) restarts = 0;
            if (status.error_code === 'already_running') return;
            if (deleting) {
                deleting = false;
                removeLinkFiles();
            }
            if (stopping || status.state === 'deleted') {
                setStatus({ state: 'off', url: null });
                return;
            }
            if (config().enabled && restarts < MAX_RESTARTS) {
                restarts += 1;
                console.error(`[RemoteAgent] exited (${code}); restarting (${restarts}/${MAX_RESTARTS})`);
                setTimeout(() => { if (!proc && config().enabled) start(); }, 2000 * restarts);
                return;
            }
            setStatus({ state: 'error', error_code: 'crashed', detail: errTail.slice(-800), url: null });
        });
        return { success: true };
    }

    function stop() {
        if (!proc) {
            setStatus({ state: 'off', url: null });
            return;
        }
        stopping = true;
        const child = proc;
        send({ type: 'shutdown' });
        const timer = setTimeout(() => {
            try { if (!child.killed && child.exitCode === null) child.kill(); } catch (e) { }
        }, 6000);
        if (timer.unref) timer.unref();
    }

    function closePendingApprovals(reason) {
        for (const id of pending.keys()) broadcast('approval-closed', { id, reason });
        pending.clear();
    }

    function killSoon(child, ms) {
        const timer = setTimeout(() => {
            try { if (!child.killed && child.exitCode === null) child.kill(); } catch (e) { }
        }, ms);
        if (timer.unref) timer.unref();
    }

    function removeLinkFiles() {
        const dir = path.join(agentDataDir(), 'remote');
        for (const f of ['link.json', 'cert.pem', 'cert.key']) {
            try { fs.unlinkSync(path.join(dir, f)); } catch (e) { }
        }
    }

    function answerApproval(id, decision) {
        const request = pending.get(id);
        if (!request) return { success: false, error: 'This request is no longer waiting.' };
        pending.delete(id);
        if (decision === 'always') {
            const c = config();
            c.categories[request.category] = 'always';
            const risks = new Set(c.alwaysRisks);
            for (const r of request.risks || []) if (RISKS[r.type]) risks.add(r.type);
            saveConfig({ categories: c.categories, alwaysRisks: [...risks] });
            pushPolicy();
            broadcast('config', { config: publicConfig() });
        }
        send({ type: 'approval_response', id, decision: ['allow', 'always'].includes(decision) ? decision : 'deny' });
        broadcast('approval-closed', { id, reason: 'answered' });
        return { success: true };
    }

    function publicConfig() {
        const c = config();
        return {
            ...c,
            categoryList: CATEGORIES.map(({ id, label, hint }) => ({ id, label, hint, value: c.categories[id] })),
            riskList: Object.entries(RISKS).map(([id, label]) => ({ id, label, always: c.alwaysRisks.includes(id) })),
        };
    }

    return {
        getStatus() {
            return {
                success: true,
                running: !!proc,
                status,
                config: publicConfig(),
                pending: [...pending.values()],
                activity: activity.slice(0, 100),
            };
        },
        enable() {
            saveConfig({ enabled: true });
            restarts = 0;
            return start();
        },
        disable() {
            saveConfig({ enabled: false });
            stop();
            return { success: true };
        },
        autoStart() {
            if (config().enabled) start();
        },
        regenerate() {
            if (!send({ type: 'regenerate' })) return { success: false, error: 'Turn the agent on first.' };
            return { success: true };
        },
        retry() {
            if (!proc) return start();
            send({ type: 'retry' });
            return { success: true };
        },
        deleteLink() {
            saveConfig({ enabled: false });
            closePendingApprovals('deleted');
            if (proc) {
                stopping = true;
                deleting = true;
                setStatus({ state: 'deleted', url: null });
                if (!send({ type: 'delete' })) {
                    try { proc.kill(); } catch (e) { }
                } else {
                    killSoon(proc, 8000);
                }
            } else {
                removeLinkFiles();
                setStatus({ state: 'off', url: null });
            }
            return { success: true };
        },
        setPermission(category, value) {
            if (!CATEGORIES.some((c) => c.id === category) || !VALID.has(value)) {
                return { success: false, error: 'Invalid permission' };
            }
            const c = config();
            c.categories[category] = value;
            saveConfig({ categories: c.categories });
            pushPolicy();
            return { success: true, config: publicConfig() };
        },
        setRiskAllowed(risk, allowed) {
            if (!RISKS[risk]) return { success: false, error: 'Invalid risk' };
            const set = new Set(config().alwaysRisks);
            if (allowed) set.add(risk); else set.delete(risk);
            saveConfig({ alwaysRisks: [...set] });
            pushPolicy();
            return { success: true, config: publicConfig() };
        },
        answerApproval,
        clearActivity() {
            activity.length = 0;
            return { success: true };
        },
        shutdown() {
            stopping = true;
            if (proc) {
                send({ type: 'shutdown' });
                const child = proc;
                setTimeout(() => { try { child.kill(); } catch (e) { } }, 3000).unref();
            }
        },
    };
}

module.exports = { createRemoteAgent, CATEGORIES, RISKS };
