// Proxima — Electron Main Process.

const { app, BrowserWindow, ipcMain, shell, session, clipboard, safeStorage, globalShortcut } = require('electron');
const path = require('path');
const fs = require('fs');
const net = require('net');
const BrowserManager = require('./browser-manager.cjs');
const { initRestAPI, startRestAPI, stopRestAPI, isRestAPIRunning, generateApiKey, revokeApiKey, loadApiKey } = require('./api/rest-api.cjs');
const providerAPI = require('./providers/api.cjs');
const byok = require('./api/byok/index.cjs');

// ── Auto-Updater (electron-updater) ──────────────────────────────────
let autoUpdater = null;
try {
    autoUpdater = require('electron-updater').autoUpdater;
    autoUpdater.autoDownload = true;
    autoUpdater.autoInstallOnAppQuit = true;
    autoUpdater.logger = console;
} catch (e) {
    console.log('[AutoUpdater] electron-updater not available (dev mode or not installed):', e.message);
}

const providerSender = require('./providers/sender.cjs');
const { registerCoreHandlers } = require('./ipc/core.cjs');
const { registerSettingsHandlers } = require('./ipc/settings.cjs');
const { registerCLIHandlers } = require('./ipc/cli.cjs');
const { registerRemoteAgentHandlers } = require('./ipc/remote-agent.cjs');
const { registerWindowShortcutHandlers } = require('./ipc/window-shortcut.cjs');
const { createRemoteAgent } = require('./agent/remote-agent.cjs');
const { createWindowShortcut, createWindowToggle } = require('./window-shortcut.cjs');
const pythonEnv = require('./python-env.cjs');
const envCheck = require('./env-check.cjs');
const { guardSitePermissions } = require('./site-permissions.cjs');

process.on('unhandledRejection', (reason) => {
    console.error('[Main] Unhandled promise rejection:', reason && reason.stack ? reason.stack : reason);
});
process.on('uncaughtException', (err) => {
    console.error('[Main] Uncaught exception:', err && err.stack ? err.stack : err);
});

const CHROME_UA = require('./browser-identity.cjs').browserIdentity().chromeUserAgent;

app.commandLine.appendSwitch('user-agent', CHROME_UA);
app.commandLine.appendSwitch('disable-blink-features', 'AutomationControlled');
app.commandLine.appendSwitch('disable-features', 'ElectronSerialChooser,OutOfBlinkCors');

app.userAgentFallback = CHROME_UA;

app.on('ready', () => {
    if (!gotSingleInstanceLock) return;
    session.defaultSession.setUserAgent(CHROME_UA);
    const appContents = () => (mainWindow && !mainWindow.isDestroyed() ? mainWindow.webContents : null);
    for (const ses of [session.defaultSession, ...PROVIDER_PARTITIONS.map((p) => session.fromPartition(p))]) {
        try { guardSitePermissions(ses, appContents); } catch (e) { console.warn('[Permissions] Could not set site rules:', e.message); }
    }

    clearProviderCachesOnStartup().catch((e) =>
        console.warn('[CacheClean] failed:', e && e.message)
    );
});

const PROVIDER_PARTITIONS = [
    'persist:perplexity',
    'persist:chatgpt',
    'persist:claude',
    'persist:gemini',
];

async function clearProviderCachesOnStartup() {
    try {
        const s = loadSettings();
        if (s && s.clearCacheOnStartup === false) return;
    } catch {
    }

    for (const partition of PROVIDER_PARTITIONS) {
        try {
            const ses = session.fromPartition(partition);
            await ses.clearCache();
            await ses.clearStorageData({ storages: ['cachestorage', 'shadercache'] });
        } catch (e) {
            console.warn(`[CacheClean] Skipped ${partition}: ${e && e.message}`);
        }
    }
    console.log('[CacheClean] Provider caches cleared on startup (logins preserved).');
}
if (process.env.PROXIMA_DATA_DIR) {
    try {
        app.setPath('userData', path.resolve(process.env.PROXIMA_DATA_DIR));
    } catch (e) {
        console.warn('[Startup] Could not set custom userData path:', e.message);
    }
}
// A second instance would overwrite the IPC port and token files that connected clients use.
const gotSingleInstanceLock = app.requestSingleInstanceLock();
let appIsQuitting = false;
if (!gotSingleInstanceLock) {
    console.log('[Startup] Proxima is already running; showing that window instead.');
    app.quit();
} else {
    app.on('second-instance', () => {
        if (!mainWindow || mainWindow.isDestroyed()) return;
        if (mainWindow.isMinimized()) mainWindow.restore();
        mainWindow.show();
        mainWindow.focus();
    });
}

const userDataPath = app.getPath('userData');
const settingsPath = path.join(userDataPath, 'settings.json');
const enabledProvidersPath = path.join(userDataPath, 'enabled-providers.json');
const ipcPortFilePath = path.join(userDataPath, 'ipc-port.json');
const ipcTokenFilePath = path.join(userDataPath, 'ipc-token.json');
let ipcAuthToken = null;

function provisionIpcToken() {
    try {
        const crypto = require('crypto');
        const token = crypto.randomBytes(32).toString('hex');
        fs.writeFileSync(ipcTokenFilePath, JSON.stringify({ token, pid: process.pid, updatedAt: Date.now() }));
        ipcAuthToken = token;
        console.log('[IPC] Auth token provisioned (TCP channel is gated).');
    } catch (e) {
        ipcAuthToken = null;
        console.error('[IPC] Could not persist auth token — TCP channel falls back to loopback-only trust:', e.message);
    }
}

let mainWindow;
let browserManager;
let ipcServer;
let remoteAgent = null;
const windowToggle = createWindowToggle({ getWindow: () => mainWindow, app });
let windowShortcut = null;

const defaultSettings = {
    providers: {
        perplexity: { enabled: true, loggedIn: false },
        chatgpt: { enabled: true, loggedIn: false },
        claude: { enabled: true, loggedIn: false },
        gemini: { enabled: true, loggedIn: false }
    },
    ipcPort: 19222,
    theme: 'dark',
    headlessMode: false,
    startMinimized: false,
    toggleShortcut: null
};

function loadSettings() {
    try {
        if (fs.existsSync(settingsPath)) {
            const saved = JSON.parse(fs.readFileSync(settingsPath, 'utf8'));
            const merged = { ...defaultSettings, ...saved };
            merged.providers = { ...defaultSettings.providers };
            const savedProviders = (saved && typeof saved.providers === 'object' && saved.providers) || {};
            for (const name of new Set([...Object.keys(defaultSettings.providers), ...Object.keys(savedProviders)])) {
                merged.providers[name] = { ...(defaultSettings.providers[name] || {}), ...(savedProviders[name] || {}) };
            }
            return merged;
        }
    } catch (e) {
        console.error('Error loading settings:', e);
    }
    return defaultSettings;
}

function saveSettings(settings) {
    try {
        const tmp = settingsPath + '.tmp';
        fs.writeFileSync(tmp, JSON.stringify(settings, null, 2));
        fs.renameSync(tmp, settingsPath);
    } catch (e) {
        console.error('Error saving settings:', e);
    }
}

function saveEnabledProviders(settings) {
    try {
        const enabled = Object.entries(settings.providers)
            .filter(([_, config]) => config.enabled)
            .map(([name]) => name);

        fs.writeFileSync(enabledProvidersPath, JSON.stringify({ enabled }, null, 2));

        try {
            const isDev = !app.isPackaged;
            const resourcesPath = process.resourcesPath || path.join(__dirname, '..');
            const mcpConfigPath = isDev
                ? path.join(__dirname, '..', 'src', 'enabled-providers.json')
                : path.join(resourcesPath, 'app.asar.unpacked', 'src', 'enabled-providers.json');

            fs.writeFileSync(mcpConfigPath, JSON.stringify({ enabled }, null, 2));
        } catch (e2) {
            console.log('[Settings] Could not write to app directory (normal in installed mode)');
        }
    } catch (e) {
        console.error('Error saving enabled providers:', e);
    }
}

let windowCreated = false;

function createWindow() {
    if (windowCreated) {
        // IPC handlers and servers are bound to the first window, so a new one needs a relaunch.
        app.relaunch();
        app.quit();
        return;
    }
    windowCreated = true;
    const settings = loadSettings();
    const isHeadless = settings.headlessMode || process.argv.includes('--headless');
    const startMinimized = settings.startMinimized || process.argv.includes('--minimized');

    mainWindow = new BrowserWindow({
        width: 1200,
        height: 850,
        minWidth: 900,
        minHeight: 700,
        show: !isHeadless && !startMinimized,
        webPreferences: {
            nodeIntegration: false,
            contextIsolation: true,
            preload: path.join(__dirname, 'preload.cjs')
        },
        autoHideMenuBar: true,
        titleBarStyle: 'hidden',
        titleBarOverlay: {
            color: '#0f0f1a',
            symbolColor: '#ffffff',
            height: 38
        },
        backgroundColor: '#0f0f23',
        icon: path.join(__dirname, '../assets/proxima-icon.png')
    });
    mainWindow.setMaxListeners(50);

    browserManager = new BrowserManager(mainWindow);

    initModules();
    setupAutoUpdater();

    mainWindow.loadFile(path.join(__dirname, 'index-v2.html'));

    mainWindow.once('ready-to-show', async () => {
        if (!isHeadless && !startMinimized) {
            mainWindow.show();
        }
        console.log(`[Agent Hub] Running in ${isHeadless ? 'HEADLESS' : 'VISIBLE'} mode`);
        console.log('[Agent Hub] MCP server can connect on port', settings.ipcPort || 19222);

        const enabledProviders = Object.entries(settings.providers)
            .filter(([_, config]) => config.enabled)
            .map(([name]) => name);

        console.log('[Agent Hub] Auto-loading enabled providers:', enabledProviders);

        await sleep(1000);

        const bounds = { x: 0, y: 170, width: 1200, height: 680 };
        const offScreenBounds = { x: -10000, y: 0, width: 1200, height: 680 };

        for (let i = 0; i < enabledProviders.length; i++) {
            const provider = enabledProviders[i];
            try {
                console.log(`[Agent Hub] Initializing ${provider}...`);

                const view = browserManager.createView(provider);

                if (view) {
                    mainWindow.addBrowserView(view);

                    if (i === 0) {
                        view.setBounds(bounds);
                    } else {
                        view.setBounds(offScreenBounds);
                    }
                }

                await sleep(1500);

                const wc = browserManager.getWebContents(provider);
                if (wc) {
                    providerAPI.setupAutoInject(provider, wc);
                }
            } catch (err) {
                console.error(`[Agent Hub] Error initializing ${provider}:`, err.message);
            }
        }

        if (enabledProviders.length > 0) {
            browserManager.activeProvider = enabledProviders[0];
            console.log(`[Agent Hub] ${enabledProviders[0]} set as default (already visible)`);

            mainWindow.webContents.send('set-active-provider', enabledProviders[0]);
        }

        console.log('[Agent Hub] All providers initialized and ready!');
    });

    mainWindow.on('close', (event) => {
        if (process.platform === 'darwin' && !appIsQuitting) {
            event.preventDefault();
            mainWindow.hide();
        }
    });

    mainWindow.on('closed', () => {
        if (browserManager) {
            browserManager.destroy();
        }
        mainWindow = null;
    });

    saveEnabledProviders(loadSettings());

    startIPCServer();

    bootstrapPythonEnvironment();

    try {
        const currentSettings = loadSettings();
        initRestAPI({
            handleMCPRequest,
            getEnabledProviders: () => {
                const s = loadSettings();
                return Object.entries(s.providers)
                    .filter(([_, c]) => c.enabled).map(([n]) => n);
            },
            getFileReferenceEnabled: () => fileReferenceEnabled,
        });
        if (currentSettings.restApiEnabled) {
            startRestAPI();
        } else {
            console.log('[REST API] Disabled in settings. Enable via UI toggle.');
        }
    } catch (e) {
        console.error('[REST API] Failed to start:', e.message);
    }
}

let _envReport = { python: { status: 'unknown' }, checks: null };

function bootstrapPythonEnvironment() {
    (async () => {
        try {
            const result = await pythonEnv.ensureEnvironmentAsync((line) => {
                if (mainWindow && !mainWindow.isDestroyed()) {
                    mainWindow.webContents.send('python-env-progress', line);
                }
            });
            _envReport.python = pythonEnv.getStatus();
            _envReport.checks = await envCheck.runChecks(_envReport.python);

            console.log('[Env] Python:', _envReport.python.status, '-', _envReport.python.message);
            for (const c of _envReport.checks.checks) {
                const mark = c.present ? 'OK' : (c.required ? 'MISSING (required)' : 'missing (optional)');
                console.log(`[Env] ${c.name}: ${mark}`);
            }

            if (mainWindow && !mainWindow.isDestroyed()) {
                mainWindow.webContents.send('env-status', _envReport);
            }

            if (remoteAgent) remoteAgent.autoStart();
        } catch (e) {
            console.error('[Env] Bootstrap error:', e.message);
            _envReport.python = { status: 'error', message: e.message };
        }
    })();
}

const providerQueues = {};
// Cancelled tasks are skipped in turn; the chain is never reset, so tasks never overlap.
const queuedTasks = new Set();

function enqueueForProvider(provider, task, ticket = null) {
    if (!provider) return task();
    const key = String(provider).split(':')[0];
    const entry = ticket || {};
    entry.provider = key;
    queuedTasks.add(entry);
    const run = () => {
        queuedTasks.delete(entry);
        if (entry.cancelled) {
            return typeof entry.onCancelled === 'function'
                ? entry.onCancelled()
                : { success: false, error: 'Request cancelled by user' };
        }
        return task();
    };
    const prev = providerQueues[key] || Promise.resolve();
    const next = prev.then(run, run);
    providerQueues[key] = next.catch(() => { });
    return next;
}

function clearProviderQueue(provider) {
    const key = provider ? String(provider).split(':')[0] : '';
    for (const entry of queuedTasks) {
        if (!key || entry.provider === key) entry.cancelled = true;
    }
    cancelProvider(key);
}

function startIPCServer() {
    const DEFAULT_IPC_PORT = 19222;

    provisionIpcToken();

    const MAX_IPC_CONNECTIONS = 32;
    const MAX_IPC_BUFFER_BYTES = 8 * 1024 * 1024;
    const IPC_SOCKET_IDLE_MS = 10 * 60 * 1000;
    const HEARTBEAT_MS = 60 * 1000;
    let _ipcConnCount = 0;
    let _ipcConnSeq = 0;

    ipcServer = net.createServer((socket) => {
        if (_ipcConnCount >= MAX_IPC_CONNECTIONS) {
            try { socket.destroy(); } catch (e) { }
            return;
        }
        _ipcConnCount++;
        const connId = ++_ipcConnSeq;
        const inFlight = new Map();
        const stopRequest = (entry) => {
            entry.ticket.cancelled = true;
            if (entry.started && entry.sendRequestId) cancelRequest(entry.sendRequestId);
        };
        socket.once('close', () => {
            _ipcConnCount = Math.max(0, _ipcConnCount - 1);
            for (const entry of inFlight.values()) stopRequest(entry);
        });

        try { socket.setKeepAlive(true, 60 * 1000); } catch (e) { }

        socket.setTimeout(IPC_SOCKET_IDLE_MS, () => {
            try { socket.destroy(); } catch (e) { }
        });

        let buffer = '';
        // setEncoding keeps multi-byte characters split across chunks intact.
        socket.setEncoding('utf8');

        socket.on('data', (data) => {
            buffer += data;

            if (buffer.length > MAX_IPC_BUFFER_BYTES) {
                console.error('[IPC] Receive buffer exceeded cap — dropping connection');
                try { socket.destroy(); } catch (e) { }
                buffer = '';
                return;
            }

            const lines = buffer.split('\n');
            buffer = lines.pop() || '';

            for (const line of lines) {
                if (!line.trim()) continue;

                let request;
                try {
                    request = JSON.parse(line);
                } catch (e) {
                    continue;
                }

                if (ipcAuthToken && request.action !== 'ping' && request.token !== ipcAuthToken) {
                    if (socket.writable && !socket.destroyed) {
                        socket.write(JSON.stringify({
                            success: false,
                            error: 'Unauthorized: invalid or missing IPC token',
                            requestId: request.requestId,
                        }) + '\n');
                    }
                    continue;
                }

                const provider = request.provider || null;
                const reply = (payload) => {
                    if (socket.writable && !socket.destroyed) {
                        try { socket.write(JSON.stringify({ ...payload, requestId: request.requestId }) + '\n'); } catch (e) { }
                    }
                };

                // A cancel must not wait behind the request it is meant to stop.
                if (request.action === 'cancel') {
                    const target = request.data && request.data.ipcRequestId;
                    if (target !== undefined && target !== null) {
                        const entry = inFlight.get(target);
                        if (entry) stopRequest(entry);
                        reply({ success: true, cancelled: !!entry, ipcRequestId: target });
                    } else {
                        handleMCPRequest(request).then(reply, (e) => reply({ success: false, error: e.message }));
                    }
                    continue;
                }

                if (request.action === 'sendMessage' && request.data && typeof request.data === 'object' && !request.data.requestId) {
                    request.data.requestId = `ipc-${connId}-${request.requestId}`;
                }
                const entry = {
                    ticket: { cancelled: false },
                    started: false,
                    sendRequestId: (request.data && request.data.requestId) || null,
                };
                const known = request.requestId !== undefined && request.requestId !== null;
                if (known) inFlight.set(request.requestId, entry);

                // Heartbeats start before queuing, so clients waiting in line do not time out.
                const hb = setInterval(() => reply({ type: 'heartbeat' }), HEARTBEAT_MS);
                if (hb.unref) hb.unref();
                const finished = () => {
                    clearInterval(hb);
                    if (known && inFlight.get(request.requestId) === entry) inFlight.delete(request.requestId);
                };
                entry.ticket.onCancelled = () => {
                    finished();
                    reply({ success: false, error: 'Request cancelled by user' });
                    return null;
                };

                const task = async () => {
                    if (socket.destroyed || entry.ticket.cancelled) {
                        finished();
                        return;
                    }
                    entry.started = true;
                    try {
                        const response = await handleMCPRequest(request);
                        response.requestId = request.requestId;
                        const responseStr = JSON.stringify(response) + '\n';

                        if (socket.writable && !socket.destroyed) {
                            socket.write(responseStr);
                        }
                    } catch (e) {
                        console.error('[IPC] Error:', e.message);
                        reply({ error: e.message });
                    } finally {
                        finished();
                    }
                };

                enqueueForProvider(provider, task, entry.ticket);
            }
        });

        socket.on('error', (err) => {
            if (err.code !== 'ECONNRESET') {
                console.error('[IPC] Socket error:', err);
            }
        });
    });

    function persistBoundPort(port) {
        try {
            const s = loadSettings();
            if (s.ipcPort !== port) {
                s.ipcPort = port;
                saveSettings(s);
            }
        } catch (e) {
            console.error('[IPC] Could not persist bound port to settings:', e.message);
        }
        try {
            fs.writeFileSync(
                ipcPortFilePath,
                JSON.stringify({ port, pid: process.pid, updatedAt: Date.now() })
            );
        } catch (e) {
            console.error('[IPC] Could not write ipc-port.json:', e.message);
        }
    }

    const MAX_PORT_ATTEMPTS = 20;

    function bindIPCPort(attempt) {
        const port = DEFAULT_IPC_PORT + attempt;

        const onListening = () => {
            console.log(`[IPC] Server listening on port ${port}`);
            console.log('[Agent Hub] MCP server can connect on port', port);
            persistBoundPort(port);
        };

        const onError = (err) => {
            if (err.code === 'EADDRINUSE' && attempt < MAX_PORT_ATTEMPTS - 1) {
                console.log(`[IPC] Port ${port} in use, trying ${port + 1}...`);
                ipcServer.removeListener('error', onError);
                // Clean up listening handler to prevent firing on later successful binds.
                ipcServer.removeListener('listening', onListening);
                try { ipcServer.close(); } catch (e) { }
                setTimeout(() => bindIPCPort(attempt + 1), 200);
            } else {
                console.error('[IPC] Server error:', err.message);
            }
        };

        ipcServer.once('listening', onListening);
        ipcServer.once('error', onError);
        ipcServer.listen(port, '127.0.0.1');
    }

    bindIPCPort(0);
}

async function handleMCPRequest(request) {
    const { action, provider, data } = request;

    try {
        switch (action) {
            case 'ping':
                return { success: true, message: 'pong' };

            case 'getStatus':
                return {
                    success: true,
                    providers: browserManager.getInitializedProviders(),
                    activeProvider: browserManager.activeProvider,
                    apiMode: byok.keys.isEnabled(),
                    byokProviders: byok.keys.isEnabled() ? byok.keys.listConfigured() : [],
                };

            case 'initProvider':
                if (byok.keys.isEnabled() && byok.keys.hasKey(provider)) {
                    return { success: true, provider, mode: 'api' };
                }
                browserManager.createView(provider);
                return { success: true, provider };

            case 'isLoggedIn': {
                if (byok.keys.isEnabled() && byok.keys.hasKey(provider)) {
                    const model = byok.keys.getSelectedModel(provider) || byok.models.DEFAULT_MODELS[provider] || 'auto';
                    return { success: true, provider, loggedIn: true, mode: 'api', model };
                }
                const loggedIn = await browserManager.isLoggedIn(provider);
                return { success: true, provider, loggedIn };
            }

            case 'getProviderModels': {
                const baseProvider = (provider || (data && data.provider) || '').split(':')[0];
                const forceRefresh = !!(data && data.refresh);
                if (baseProvider === 'chatgpt') {
                    const wc = browserManager.getWebContents('chatgpt');
                    if (wc) {
                        const models = await providerAPI.getProviderModels('chatgpt', wc, forceRefresh);
                        return { success: true, provider: 'chatgpt', models: models || [] };
                    }
                    return { success: true, provider: 'chatgpt', models: [] };
                }
                if (baseProvider === 'gemini') {
                    const wc = browserManager.getWebContents('gemini');
                    if (wc) {
                        const models = await providerAPI.getProviderModels('gemini', wc, forceRefresh);
                        if (models && models.length > 0) {
                            return { success: true, provider: 'gemini', models: models };
                        }
                    }
                    return { success: true, provider: 'gemini', models: [] };
                }
                if (baseProvider === 'claude') {
                    return {
                        success: true,
                        provider: 'claude',
                        models: [{ id: 'claude', slug: 'default', name: 'Claude Session Model', description: 'Active Browser Session (Claude Latest)', tag: 'Session', status: 'enabled' }]
                    };
                }
                if (baseProvider === 'perplexity') {
                    return {
                        success: true,
                        provider: 'perplexity',
                        models: [{ id: 'perplexity', slug: 'default', name: 'Perplexity Live Search', description: 'Active Browser Session (Online Web Search)', tag: 'Search', status: 'enabled' }]
                    };
                }
                return { success: true, provider: baseProvider, models: [] };
            }

            case 'sendMessage': {
                const baseProviderName = provider.split(':')[0];
                let engineOverride = data.chatgpt || data.gemini || data.engine || data.model || (provider.includes(':') ? provider.split(':').slice(1).join(':') : null);
                const thinkingLevel = data.thinking_level || data.thinkingLevel || data.reasoning_effort || null;
                if (thinkingLevel && engineOverride && !engineOverride.includes(':')) {
                    engineOverride = `${engineOverride}:${thinkingLevel}`;
                } else if (thinkingLevel && !engineOverride) {
                    engineOverride = `auto:${thinkingLevel}`;
                }
                const targetProvider = engineOverride ? `${baseProviderName}:${engineOverride}` : baseProviderName;
                const conversationId = data.conversationId || data.conversation_id || data.sessionId || data.session_id || null;
                const sendRequestId = data.requestId || null;

                const byokKey = byok.keys.isEnabled() ? byok.keys.getKey(baseProviderName) : null;
                if (byokKey) {
                    try {
                        const startMs = Date.now();
                        const apiResult = await byok.callProvider(baseProviderName, byokKey, data.message, {
                            filePath: data.filePath || null,
                            engine: engineOverride,
                        });
                        if (!apiResult.text || apiResult.text.length === 0) {
                            return { success: false, provider: baseProviderName, error: `${baseProviderName} API returned empty response`, mode: 'api' };
                        }
                        return {
                            success: true,
                            provider: baseProviderName,
                            response: apiResult.text,
                            mode: 'api',
                            model: apiResult.model || null,
                            responseTimeMs: Date.now() - startMs,
                        };
                    } catch (apiErr) {
                        return { success: false, provider: baseProviderName, error: `API: ${apiErr.message}`, mode: 'api' };
                    }
                }

                if (data.filePath && fileReferenceEnabled) {
                    const sent = await sendWithFile(baseProviderName, targetProvider, data.message, data.filePath, data.onChunk, conversationId, sendRequestId);
                    const result = sent.result;
                    const extra = sent.fileError ? {} : { fileUploaded: sent.uploadResult };
                    if (!result.response && result.error) {
                        return { success: false, provider, error: result.error, ...extra };
                    }
                    if (!result.response || result.response.length === 0) {
                        return { success: false, provider, error: `${provider} returned empty response after all retries`, ...extra };
                    }
                    return { success: true, provider, response: result.response, ...extra };
                } else {
                    const result = await sendMessageToProvider(targetProvider, data.message, null, data.onChunk, conversationId, sendRequestId);
                    if (!result.response && result.error) {
                        return { success: false, provider, error: result.error };
                    }
                    if (!result.response || result.response.length === 0) {
                        return { success: false, provider, error: `${provider} returned empty response after all retries` };
                    }
                    return { success: true, provider, response: result.response };
                }
            }

            case 'cancel': {
                if (data && data.requestId) {
                    return { success: true, cancelled: cancelRequest(data.requestId), requestId: data.requestId };
                }
                const targetP = provider || (data && data.provider) || null;
                clearProviderQueue(targetP);
                return { success: true, cancelled: true, provider: targetP || 'all' };
            }

            case 'uploadFile':
                if (!fileReferenceEnabled) {
                    return { success: false, error: 'File reference is disabled. Enable it in Agent Hub settings.' };
                }
                try {
                    const uploadConversationId = data.conversationId || data.conversation_id || data.sessionId || data.session_id || null;
                    const uploadResult = await uploadFileToProvider(String(provider || '').split(':')[0], data.filePath, uploadConversationId);
                    return { success: true, provider, ...uploadResult };
                } catch (uploadErr) {
                    return { success: false, error: uploadErr.message };
                }

            case 'sendMessageWithFile':
                if (!fileReferenceEnabled) {
                    return { success: false, error: 'File reference is disabled. Enable it in Agent Hub settings.' };
                }
                try {
                    const baseWithFile = String(provider || '').split(':')[0];
                    const targetProviderWithFile = data.engine ? `${baseWithFile}:${data.engine}` : provider;
                    const conversationIdWithFile = data.conversationId || data.conversation_id || data.sessionId || data.session_id || null;
                    const sent = data.filePath
                        ? await sendWithFile(baseWithFile, targetProviderWithFile, data.message, data.filePath, null, conversationIdWithFile, data.requestId || null)
                        : { result: await sendMessageToProvider(targetProviderWithFile, data.message, null, null, conversationIdWithFile, data.requestId || null) };
                    if (sent.fileError) return { success: false, error: sent.fileError };
                    const msgResult = sent.result;
                    const finalResponse = (msgResult && msgResult.response) || '';
                    return {
                        success: true,
                        provider,
                        fileUploaded: sent.uploadResult || null,
                        messageSent: msgResult,
                        response: finalResponse
                    };
                } catch (err) {
                    return { success: false, error: err.message };
                }

            case 'executeScript':
                {
                    if (!loadSettings().allowScriptExecution) {
                        return { success: false, error: 'executeScript is disabled. Enable "allowScriptExecution" in settings to permit raw script injection.' };
                    }
                    const scriptResult = await browserManager.executeScript(provider, data.script);
                    return { success: true, provider, result: scriptResult };
                }

            case 'navigate':
                await browserManager.navigate(provider, data.url);
                return { success: true, provider };

            case 'newConversation':
                {
                    const wc = browserManager.getWebContents(provider);
                    try {
                        await providerAPI.resetConversation(provider, () => wc);
                    } catch (e) {
                        console.error(`[newConversation] reset failed for ${provider}:`, e.message);
                    }
                    return { success: true, provider };
                }

            case 'showWindow':
                windowToggle.show();
                return { success: true, visible: true };

            case 'hideWindow':
                windowToggle.hide();
                return { success: true, visible: false };

            case 'toggleWindow':
                return { success: true, visible: windowToggle.toggle() };

            case 'isWindowVisible':
                return { success: true, visible: mainWindow?.isVisible() || false };

            case 'getSettings':
                return { success: true, settings: loadSettings() };

            case 'setHeadlessMode':
                {
                    const settings = loadSettings();
                    settings.headlessMode = data.enabled;
                    saveSettings(settings);
                    if (data.enabled) {
                        windowToggle.hide();
                    } else {
                        windowToggle.show({ focus: false });
                    }
                    return { success: true, headlessMode: data.enabled };
                }

            case 'getByokStatus':
                return {
                    success: true,
                    enabled: byok.keys.isEnabled(),
                    providers: byok.keys.listConfigured().map(p => ({
                        name: p,
                        model: byok.keys.getSelectedModel(p) || byok.models.DEFAULT_MODELS[p] || 'auto',
                        hasKey: true,
                    })),
                };

            default:
                return { success: false, error: `Unknown action: ${action}` };
        }
    } catch (error) {
        return { success: false, error: error.message };
    }
}

function initModules() {
    fileReferenceEnabled = loadSettings().fileReferenceEnabled !== false;
    const deps = { browserManager, providerAPI };
    providerSender.init(deps);

    const handlerDeps = {
        mainWindow: () => mainWindow,
        browserManager,
        loadSettings, saveSettings, saveEnabledProviders,
        startRestAPI, stopRestAPI, isRestAPIRunning,
        generateApiKey, revokeApiKey, loadApiKey,
        getFileReferenceEnabled: () => fileReferenceEnabled,
        setFileReferenceEnabled: (v) => {
            fileReferenceEnabled = !!v;
            // Persisted because the MCP server process reads this setting.
            const s = loadSettings();
            s.fileReferenceEnabled = fileReferenceEnabled;
            saveSettings(s);
        },
    };
    registerCoreHandlers(handlerDeps);
    registerSettingsHandlers(handlerDeps);
    registerCLIHandlers(handlerDeps);

    if (!windowShortcut) {
        windowShortcut = createWindowShortcut({
            globalShortcut, loadSettings, saveSettings,
            onPress: () => windowToggle.toggle(),
        });
        registerWindowShortcutHandlers({ windowShortcut });
        windowShortcut.start();
    }

    if (!remoteAgent) {
        remoteAgent = createRemoteAgent({
            loadSettings, saveSettings,
            getWindow: () => mainWindow,
            resolvePython: () => pythonEnv.resolveInterpreter(),
            ensurePython: () => pythonEnv.ensureReadyInterpreter((line) => {
                if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('python-env-progress', line);
            }),
            agentDir: () => pythonEnv.getAgentSourceDir(),
            askAi: remoteAskAi,
            listAi: async () => connectedAiModels(),
            notify: (title, body) => {
                const { Notification } = require('electron');
                if (Notification.isSupported()) new Notification({ title, body: String(body || '').slice(0, 200) }).show();
            },
        });
        registerRemoteAgentHandlers({ remoteAgent });
    }
}

function connectedAiModels() {
    const s = loadSettings();
    const session = Object.entries(s.providers || {}).filter(([, c]) => c && c.enabled).map(([n]) => n);
    const keys = byok.keys.isEnabled() ? byok.keys.listConfigured() : [];
    return [...new Set([...session, ...keys])];
}

async function remoteAskAi({ model, message, new_chat: newChat }) {
    const name = String(model || '').trim().toLowerCase();
    const base = name.split(':')[0];
    const available = connectedAiModels();
    if (!message) return { ok: false, error: 'The message is empty.' };
    if (!available.includes(base)) {
        return { ok: false, error: `'${base || model}' is not connected in Proxima. Connected: ${available.join(', ') || 'none'}.` };
    }
    if (newChat) {
        await enqueueForProvider(base, () => handleMCPRequest({ action: 'newConversation', provider: base }));
    }
    const res = await enqueueForProvider(base, () => handleMCPRequest({
        action: 'sendMessage', provider: name, data: { message: String(message) },
    }));
    return res && res.success ? { ok: true, text: res.response } : { ok: false, error: (res && res.error) || 'No answer.' };
}

const { sendMessageToProvider, cancelProvider, cancelRequest } = providerSender;

function sleep(ms) { return new Promise(resolve => setTimeout(resolve, ms)); }

// ── Auto-Updater Setup ──────────────────────────────────────────────
function setupAutoUpdater() {
    if (!autoUpdater) return;

    // Only check for updates in packaged (installed) builds
    if (!app.isPackaged) {
        console.log('[AutoUpdater] Skipping update check in dev mode.');
        return;
    }

    autoUpdater.on('checking-for-update', () => {
        console.log('[AutoUpdater] Checking for updates...');
        if (mainWindow) mainWindow.webContents.send('updater-status', { status: 'checking' });
    });

    autoUpdater.on('update-available', (info) => {
        console.log('[AutoUpdater] Update available:', info.version);
        if (mainWindow) mainWindow.webContents.send('updater-status', { status: 'available', version: info.version });
    });

    autoUpdater.on('update-not-available', (info) => {
        console.log('[AutoUpdater] Already on latest version:', info.version);
        if (mainWindow) mainWindow.webContents.send('updater-status', { status: 'up-to-date', version: info.version });
    });

    autoUpdater.on('download-progress', (progress) => {
        console.log(`[AutoUpdater] Downloading: ${Math.round(progress.percent)}%`);
        if (mainWindow) mainWindow.webContents.send('updater-status', { status: 'downloading', percent: Math.round(progress.percent) });
    });

    autoUpdater.on('update-downloaded', (info) => {
        console.log('[AutoUpdater] Update downloaded:', info.version, '— will install on quit.');
        if (mainWindow) mainWindow.webContents.send('updater-status', { status: 'ready', version: info.version });
    });

    autoUpdater.on('error', (err) => {
        console.error('[AutoUpdater] Error:', err.message);
        if (mainWindow) mainWindow.webContents.send('updater-status', { status: 'error', message: err.message });
    });

    // IPC: Manual check for updates from renderer
    ipcMain.handle('updater-check', async () => {
        try {
            const result = await autoUpdater.checkForUpdates();
            return { success: true, version: result?.updateInfo?.version };
        } catch (e) {
            return { success: false, error: e.message };
        }
    });

    // IPC: Quit and install downloaded update immediately
    ipcMain.handle('updater-install', () => {
        appIsQuitting = true;
        autoUpdater.quitAndInstall(false, true);
    });
    if (process.platform === 'darwin') {
        try {
            require('electron').autoUpdater.on('before-quit-for-update', () => { appIsQuitting = true; });
        } catch (e) { }
    }

    // Auto-check on startup (delay 5s to let the app fully load)
    setTimeout(() => {
        autoUpdater.checkForUpdates().catch(e => {
            console.warn('[AutoUpdater] Startup check failed:', e.message);
        });
    }, 5000);

    console.log('[AutoUpdater] Initialized. Will check for updates from GitHub Releases.');
}

let fileReferenceEnabled = true;

// Upload and send share one queue turn, so no other request runs in between.
async function sendWithFile(baseProvider, targetProvider, message, filePath, onChunk, conversationId, requestId) {
    let uploadResult = null;
    const prepare = async () => {
        try {
            uploadResult = await uploadFileToProvider(baseProvider, filePath, conversationId);
            await sleep(1000);
        } catch (e) {
            console.error('[MCP] File upload failed:', e.message);
            const name = path.basename(String(filePath || '')) || 'the file';
            const reason = String((e && e.message) || 'upload failed').replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 200);
            const err = new Error(`Could not attach ${name} (${reason}), so the message was not sent. Try again, or send the message without the file.`);
            err.fileError = true;
            throw err;
        }
        return uploadResult && uploadResult.imageToken ? {
            imageToken: uploadResult.imageToken,
            mimeType: uploadResult.mimeType,
            filename: uploadResult.fileName,
            fileSize: uploadResult.fileSize
        } : null;
    };
    try {
        const result = await sendMessageToProvider(targetProvider, message, null, onChunk, conversationId, requestId, prepare);
        return { result, uploadResult, fileError: null };
    } catch (e) {
        if (e && e.fileError) return { result: { response: null, error: e.message }, uploadResult: null, fileError: e.message };
        throw e;
    }
}

async function uploadFileToProvider(provider, filePath, conversationId = null) {
    const webContents = browserManager.getWebContents(provider);
    if (!webContents) {
        throw new Error(`${provider} is not open in Proxima yet`);
    }

    if (!fs.existsSync(filePath)) {
        throw new Error(`File not found: ${filePath}`);
    }

    const fileStats = fs.statSync(filePath);
    const MAX_FILE_SIZE = 25 * 1024 * 1024;
    if (fileStats.size > MAX_FILE_SIZE) {
        throw new Error(`File too large: ${(fileStats.size / 1024 / 1024).toFixed(1)}MB. Maximum is 25MB.`);
    }

    const fileName = path.basename(filePath);
    const fileBuffer = fs.readFileSync(filePath);
    const fileBase64 = fileBuffer.toString('base64');
    const fileMimeType = getMimeType(filePath);

    if (provider === 'gemini') {
        console.log(`[Gemini API] Direct upload of ${fileName} via Scotty API...`);
        try {
            await providerAPI.ensureAPI(provider, webContents);
            const token = await webContents.executeJavaScript(
                `window.__proximaGemini.uploadFileToGoogle(${JSON.stringify(fileBase64)}, ${JSON.stringify(fileName)}, ${JSON.stringify(fileMimeType)})`
            );
            return {
                success: true,
                fileName,
                mimeType: fileMimeType,
                imageToken: token,
                fileAttached: true,
                method: 'scotty-api'
            };
        } catch (apiUploadErr) {
            console.error(`[Gemini API] Direct Scotty upload failed:`, apiUploadErr.message);
            throw apiUploadErr;
        }
    }

    if (provider.startsWith('chatgpt')) {
        console.log(`[ChatGPT API] Direct upload of ${fileName} via Web API...`);
        try {
            await providerAPI.ensureAPI(provider, webContents);
            const token = await webContents.executeJavaScript(
                `window.__proximaChatGPT.uploadFileToChatGPT(${JSON.stringify(fileBase64)}, ${JSON.stringify(fileName)}, ${JSON.stringify(fileMimeType)})`
            );
            return {
                success: true,
                fileName,
                mimeType: fileMimeType,
                imageToken: token,
                fileAttached: true,
                fileSize: fileStats.size,
                method: 'chatgpt-api'
            };
        } catch (apiUploadErr) {
            console.error(`[ChatGPT API] Direct upload failed:`, apiUploadErr.message);
            throw apiUploadErr;
        }
    }

    if (provider === 'perplexity') {
        console.log(`[Perplexity API] Direct upload of ${fileName} via Web API...`);
        try {
            await providerAPI.ensureAPI(provider, webContents);
            const token = await webContents.executeJavaScript(
                `window.__proximaPerplexity.uploadFileToPerplexity(${JSON.stringify(fileBase64)}, ${JSON.stringify(fileName)}, ${JSON.stringify(fileMimeType)})`
            );
            return {
                success: true,
                fileName,
                mimeType: fileMimeType,
                imageToken: token,
                fileAttached: true,
                fileSize: fileStats.size,
                method: 'perplexity-api'
            };
        } catch (apiUploadErr) {
            console.error(`[Perplexity API] Direct upload failed:`, apiUploadErr.message);
            throw apiUploadErr;
        }
    }

    if (provider.startsWith('claude')) {
        console.log(`[Claude API] Direct upload of ${fileName} via Web API...`);
        try {
            await providerAPI.ensureAPI(provider, webContents);
            const token = await webContents.executeJavaScript(
                `window.__proximaClaude.uploadFileToClaude(${JSON.stringify(fileBase64)}, ${JSON.stringify(fileName)}, ${JSON.stringify(fileMimeType)}, ${JSON.stringify(conversationId)})`
            );
            return {
                success: true,
                fileName,
                mimeType: fileMimeType,
                imageToken: token,
                fileAttached: true,
                fileSize: fileStats.size,
                method: 'claude-api'
            };
        } catch (apiUploadErr) {
            console.error(`[Claude API] Direct upload failed:`, apiUploadErr.message);
            throw apiUploadErr;
        }
    }

    throw new Error(`File upload is not supported for ${provider} (API mode). Only Gemini, ChatGPT, Perplexity, and Claude support file attachments.`);
}

function getMimeType(filePath) {
    const ext = path.extname(filePath).toLowerCase();
    const mimeTypes = {
        '.txt': 'text/plain',
        '.js': 'text/javascript',
        '.ts': 'text/typescript',
        '.jsx': 'text/javascript',
        '.tsx': 'text/typescript',
        '.py': 'text/x-python',
        '.html': 'text/html',
        '.css': 'text/css',
        '.json': 'application/json',
        '.md': 'text/markdown',
        '.xml': 'text/xml',
        '.yaml': 'text/yaml',
        '.yml': 'text/yaml',
        '.png': 'image/png',
        '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg',
        '.gif': 'image/gif',
        '.webp': 'image/webp',
        '.svg': 'image/svg+xml',
        '.pdf': 'application/pdf',
        '.doc': 'application/msword',
        '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        '.xls': 'application/vnd.ms-excel',
        '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        '.csv': 'text/csv',
        '.zip': 'application/zip'
    };
    return mimeTypes[ext] || 'application/octet-stream';
}

if (gotSingleInstanceLock) app.whenReady().then(createWindow);

app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') {
        app.quit();
    }
});

let _childrenCleanedUp = false;
function cleanupSpawnedChildren() {
    if (_childrenCleanedUp) return;
    _childrenCleanedUp = true;
    try { if (remoteAgent) remoteAgent.shutdown(); } catch (e) { }
    try { stopRestAPI(); } catch (e) { }
    if (ipcServer) { try { ipcServer.close(); } catch { } }
}

app.on('before-quit', () => {
    appIsQuitting = true;
    cleanupSpawnedChildren();
});

app.on('will-quit', () => {
    try { if (windowShortcut) windowShortcut.stop(); } catch (e) { }
    if (!gotSingleInstanceLock) return;
    try { globalShortcut.unregisterAll(); } catch (e) { }
});

for (const sig of ['SIGINT', 'SIGTERM', 'SIGHUP']) {
    process.on(sig, () => {
        cleanupSpawnedChildren();
        try { app.quit(); } catch { }
    });
}

app.on('activate', () => {
    if (!gotSingleInstanceLock) return;
    if (mainWindow && !mainWindow.isDestroyed()) {
        if (mainWindow.isMinimized()) mainWindow.restore();
        mainWindow.show();
        mainWindow.focus();
    } else {
        createWindow();
    }
});

// No 'certificate-error' handler on purpose: Electron then rejects invalid certificates.
