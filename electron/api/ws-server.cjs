// Proxima — WebSocket Server.
// Bidirectional real-time gateway executing actions on logged-in providers.

const fs = require('fs');
const { WebSocketServer } = require('ws');

const VERSION = (() => { try { return require('../../package.json').version; } catch { return '0.0.0'; } })();
const NOT_READY = 'Proxima is still starting. Try again in a moment.';

let handleMCPRequest = null;
let getEnabledProviders = null;
let wss = null;
let security = null;
let api = {};
let pingInterval = null;
const clients = new Map();

const MAX_WS_CONNECTIONS = 64;
const WS_MAX_PAYLOAD_BYTES = 16 * 1024 * 1024;

const wsStats = {
    totalConnections: 0,
    activeConnections: 0,
    totalMessages: 0,
    totalErrors: 0,
    startTime: null
};

let currentHttpServer = null;
let currentUpgradeListener = null;

function _refuse(socket, status) {
    try { socket.write(`HTTP/1.1 ${status}\r\nConnection: close\r\n\r\n`); } catch {}
    try { socket.destroy(); } catch {}
}

// Upgrades not meant for /ws (e.g. Java HttpClient's "Upgrade: h2c") are served as plain HTTP.
function _serveAsHttp(server, request, socket, head) {
    const lines = [`${request.method} ${request.url} HTTP/${request.httpVersion}`];
    const raw = request.rawHeaders || [];
    for (let i = 0; i + 1 < raw.length; i += 2) {
        const name = raw[i];
        const value = raw[i + 1];
        const lower = name.toLowerCase();
        if (lower === 'upgrade' || lower === 'http2-settings') continue;
        if (lower === 'connection') {
            const kept = String(value).split(',').map((s) => s.trim())
                .filter((t) => t && !/^(upgrade|http2-settings)$/i.test(t));
            if (kept.length) lines.push(`${name}: ${kept.join(', ')}`);
            continue;
        }
        lines.push(`${name}: ${value}`);
    }
    const prefix = Buffer.from(lines.join('\r\n') + '\r\n\r\n', 'latin1');
    try {
        socket.unshift(head && head.length ? Buffer.concat([prefix, head]) : prefix);
        server.emit('connection', socket);
    } catch (e) {
        try { socket.destroy(); } catch {}
    }
}

function initWebSocket(httpServer, mcpHandler, enabledProvidersFn, securityFns, shared) {
    handleMCPRequest = mcpHandler;
    getEnabledProviders = enabledProvidersFn || (() => []);
    security = securityFns || {};
    api = shared || {};
    wsStats.startTime = new Date();

    if (currentHttpServer && currentUpgradeListener) {
        try { currentHttpServer.removeListener('upgrade', currentUpgradeListener); } catch {}
        currentUpgradeListener = null;
        currentHttpServer = null;
    }
    if (wss) {
        try { wss.close(); } catch {}
        wss = null;
    }

    wss = new WebSocketServer({ noServer: true, maxPayload: WS_MAX_PAYLOAD_BYTES });

    currentUpgradeListener = (request, socket, head) => {
        let url;
        try {
            url = new URL(request.url, 'http://localhost');
        } catch {
            try { socket.destroy(); } catch {}
            return;
        }

        const wantsWebSocket = String(request.headers.upgrade || '').toLowerCase() === 'websocket';
        if (!wantsWebSocket || (url.pathname !== '/ws' && url.pathname !== '/websocket')) {
            return _serveAsHttp(httpServer, request, socket, head);
        }

        if (typeof security.isAllowedHost === 'function' && !security.isAllowedHost(request)) {
            console.warn('[WS] Rejected upgrade for host:', request.headers['host']);
            return _refuse(socket, '403 Forbidden');
        }

        // Drive-by / CSRF origin validation check.
        if (typeof security.isAllowedOrigin === 'function' && !security.isAllowedOrigin(request)) {
            console.warn('[WS] Rejected cross-origin upgrade from origin:', request.headers['origin']);
            return _refuse(socket, '403 Forbidden');
        }

        if (typeof security.isWsAuthorized === 'function' && !security.isWsAuthorized(request, url)) {
            console.warn('[WS] Rejected unauthorized upgrade (missing/invalid API key)');
            return _refuse(socket, '401 Unauthorized');
        }

        if (clients.size >= MAX_WS_CONNECTIONS) {
            console.warn(`[WS] Rejected upgrade — connection limit reached (${MAX_WS_CONNECTIONS}).`);
            return _refuse(socket, '503 Service Unavailable');
        }

        wss.handleUpgrade(request, socket, head, (ws) => {
            wss.emit('connection', ws, request);
        });
    };

    currentHttpServer = httpServer;
    httpServer.on('upgrade', currentUpgradeListener);

    wss.on('connection', (ws) => {
        const clientId = `ws_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;

        clients.set(clientId, {
            ws,
            connectedAt: new Date(),
            messageCount: 0,
            seq: 0,
            controller: new AbortController(),
            inFlight: new Map(),   // requestId -> provider
        });

        wsStats.totalConnections++;
        wsStats.activeConnections = clients.size;

        console.log(`[WS] Client connected: ${clientId} (${wsStats.activeConnections} active)`);

        sendJSON(ws, {
            type: 'connected',
            clientId,
            version: VERSION,
            message: 'Connected to Proxima WebSocket',
            timestamp: new Date().toISOString()
        });

        ws.on('message', async (raw) => {
            wsStats.totalMessages++;
            const client = clients.get(clientId);
            if (client) client.messageCount++;

            let msg;
            try {
                msg = JSON.parse(raw.toString());
            } catch {
                sendJSON(ws, { type: 'error', error: 'Invalid JSON', timestamp: new Date().toISOString() });
                return;
            }
            if (!msg || typeof msg !== 'object' || Array.isArray(msg)) {
                sendJSON(ws, { type: 'error', error: 'Send a JSON object with an "action" field', timestamp: new Date().toISOString() });
                return;
            }

            await handleWSMessage(ws, clientId, msg).catch((e) => {
                wsStats.totalErrors++;
                try { sendJSON(ws, { type: 'error', id: msg.id, error: e && e.message ? e.message : String(e), timestamp: new Date().toISOString() }); } catch { }
            });
        });

        ws.on('close', () => {
            _stopClientRequests(clientId);
            clients.delete(clientId);
            wsStats.activeConnections = clients.size;
            console.log(`[WS] Client disconnected: ${clientId} (${wsStats.activeConnections} active)`);
        });

        ws.on('error', (err) => {
            wsStats.totalErrors++;
            console.error(`[WS] Error for ${clientId}:`, err.message);
        });

        ws.isAlive = true;
        ws.on('pong', () => { ws.isAlive = true; });
    });

    if (pingInterval) { clearInterval(pingInterval); pingInterval = null; }
    pingInterval = setInterval(() => {
        if (!wss) { clearInterval(pingInterval); pingInterval = null; return; }
        wss.clients.forEach(ws => {
            if (ws.isAlive === false) return ws.terminate();
            ws.isAlive = false;
            ws.ping();
        });
    }, 30000);
    if (pingInterval.unref) pingInterval.unref();

    console.log('[WS] WebSocket server ready on /ws');
}

function _stopClientRequests(clientId) {
    const client = clients.get(clientId);
    if (!client) return;
    try { client.controller.abort(); } catch {}
    if (typeof handleMCPRequest !== 'function') return;
    for (const [requestId, provider] of client.inFlight) {
        Promise.resolve()
            .then(() => handleMCPRequest({ action: 'cancel', provider, data: { requestId } }))
            .catch(() => {});
    }
    client.inFlight.clear();
}

function closeWebSocket() {
    if (pingInterval) { clearInterval(pingInterval); pingInterval = null; }
    if (currentHttpServer && currentUpgradeListener) {
        try {
            currentHttpServer.removeListener('upgrade', currentUpgradeListener);
        } catch {}
    }
    currentHttpServer = null;
    currentUpgradeListener = null;
    for (const [clientId, { ws }] of clients.entries()) {
        _stopClientRequests(clientId);
        try { ws.terminate(); } catch {}
    }
    clients.clear();
    wsStats.activeConnections = 0;
    if (wss) {
        try { wss.close(); } catch {}
        wss = null;
    }
}

function _enabled() {
    try {
        const list = getEnabledProviders ? getEnabledProviders() : [];
        return Array.isArray(list) ? list : [];
    } catch {
        return [];
    }
}

function _pickOne(requested) {
    if (typeof api.resolveModels !== 'function') return { error: NOT_READY };
    const r = api.resolveModels(requested || 'auto');
    if (!r || r.mode === 'error') return { error: (r && r.error) || `Model "${requested}" not available.` };
    if (r.mode !== 'single' || !r.items || !r.items[0]) return { error: `Pick one model for this action (got "${requested}").` };
    return { item: r.items[0] };
}

function _geminiEngine(item, requested, filePath) {
    if (item.provider !== 'gemini' || item.byokModelId) return item.gemini || null;
    const named = typeof requested === 'string' ? requested.toLowerCase().trim() : '';
    if (!named || named === 'auto' || named === 'gemini') return filePath ? 'pro' : (item.gemini || 'auto');
    return item.gemini || null;
}

function _thinkingLevel(msg) {
    const raw = msg.thinking_level ?? msg.thinkingLevel ?? msg.reasoning_effort;
    if (raw === undefined || raw === null || raw === '') return { level: null };
    const v = String(raw).toLowerCase().trim();
    if (['none', 'auto', 'default'].includes(v)) return { level: 'default' };
    if (['low', 'medium', 'high'].includes(v)) return { level: v };
    return { error: `Unsupported thinking level "${raw}". Use default, low, medium or high.` };
}

async function _ask(clientId, item, prompt, opts = {}) {
    if (typeof api.queryProvider !== 'function') throw new Error(NOT_READY);
    const client = clients.get(clientId);
    const requestId = `${clientId}-${client ? ++client.seq : Date.now()}`;
    if (client) client.inFlight.set(requestId, item.provider);
    try {
        const result = await api.queryProvider(item.provider, prompt, {
            gemini: opts.gemini !== undefined ? opts.gemini : (item.gemini || null),
            chatgpt: item.chatgpt || null,
            byokModelId: item.byokModelId || null,
            filePath: opts.filePath || null,
            conversationId: opts.conversationId || null,
            thinkingLevel: opts.thinkingLevel || null,
            requestId,
            signal: client ? client.controller.signal : null,
        });
        return result.text;
    } finally {
        if (client) client.inFlight.delete(requestId);
    }
}

async function _simpleAction(ws, clientId, requestId, { action, status, requested, prompt, extra = {} }) {
    const picked = _pickOne(requested);
    if (picked.error) {
        sendJSON(ws, { type: 'error', id: requestId, error: picked.error, timestamp: new Date().toISOString() });
        return;
    }
    const provider = picked.item.provider;
    sendJSON(ws, { type: 'status', id: requestId, status, model: provider, timestamp: new Date().toISOString() });
    const startTime = Date.now();
    try {
        const content = await _ask(clientId, picked.item, prompt);
        sendJSON(ws, { type: 'response', id: requestId, action, ...extra, model: provider, content, responseTimeMs: Date.now() - startTime, timestamp: new Date().toISOString() });
    } catch (err) {
        sendJSON(ws, { type: 'error', id: requestId, model: provider, error: err.message, timestamp: new Date().toISOString() });
    }
}

async function handleWSMessage(ws, clientId, msg) {
    const { action, id } = msg;
    const requestId = id || `req_${Date.now()}`;

    if (!action) {
        sendJSON(ws, { type: 'error', id: requestId, error: 'Missing "action" field', timestamp: new Date().toISOString() });
        return;
    }

    switch (action) {
        case 'ask':
        case 'chat': {
            const model = msg.model || 'auto';
            const filePath = msg.filePath || null;
            const message = typeof api.extractMessage === 'function' ? api.extractMessage(msg) : (msg.message || null);
            if (!message) {
                sendJSON(ws, { type: 'error', id: requestId, error: 'Missing "message"', timestamp: new Date().toISOString() });
                return;
            }

            if (filePath) {
                let stat = null;
                try { stat = fs.statSync(filePath); } catch {}
                if (!stat || !stat.isFile()) {
                    sendJSON(ws, { type: 'error', id: requestId, error: `File not found at local path: ${filePath}`, timestamp: new Date().toISOString() });
                    return;
                }
                if (typeof api.fileReadingAllowed === 'function' && !api.fileReadingAllowed()) {
                    sendJSON(ws, { type: 'error', id: requestId, error: api.FILE_READING_OFF || 'Reading files is turned off in Proxima.', timestamp: new Date().toISOString() });
                    return;
                }
            }

            const thinking = _thinkingLevel(msg);
            if (thinking.error) {
                sendJSON(ws, { type: 'error', id: requestId, error: thinking.error, timestamp: new Date().toISOString() });
                return;
            }

            let requested = model;
            if (filePath && (requested === 'auto' || requested === 'all')) {
                requested = _enabled().includes('gemini') ? 'gemini' : 'auto';
            }
            const picked = _pickOne(requested);
            if (picked.error) {
                sendJSON(ws, { type: 'error', id: requestId, error: picked.error, timestamp: new Date().toISOString() });
                return;
            }
            const item = picked.item;

            sendJSON(ws, { type: 'status', id: requestId, status: 'processing', model, timestamp: new Date().toISOString() });

            const startTime = Date.now();
            try {
                const content = await _ask(clientId, item, message, {
                    gemini: _geminiEngine(item, requested, filePath),
                    filePath,
                    conversationId: msg.conversationId || msg.conversation_id || msg.sessionId || msg.session_id || null,
                    thinkingLevel: thinking.level,
                });
                sendJSON(ws, {
                    type: 'response',
                    id: requestId,
                    action: 'ask',
                    model,
                    provider: item.provider,
                    content,
                    responseTimeMs: Date.now() - startTime,
                    timestamp: new Date().toISOString()
                });
            } catch (err) {
                sendJSON(ws, { type: 'error', id: requestId, model, error: err.message, timestamp: new Date().toISOString() });
            }
            break;
        }

        case 'search': {
            const searchQuery = msg.query || msg.message;
            if (!searchQuery) {
                sendJSON(ws, { type: 'error', id: requestId, error: 'Missing "query" or "message"' });
                return;
            }
            const requested = msg.model || (_enabled().includes('perplexity') ? 'perplexity' : 'auto');
            await _simpleAction(ws, clientId, requestId, { action: 'search', status: 'searching', requested, prompt: searchQuery });
            break;
        }

        case 'code': {
            const { description, message, subaction = 'generate', language } = msg;
            const desc = description || message || msg.code;
            if (!desc) {
                sendJSON(ws, { type: 'error', id: requestId, error: 'Missing "description" or "message"' });
                return;
            }
            const prompts = {
                generate: `Generate ${language || ''} code for: ${desc}`,
                review: `Review this code for bugs, improvements, and best practices:\n\n${desc}`,
                explain: `Explain this code in detail:\n\n${desc}`,
                optimize: `Optimize this code for performance:\n\n${desc}`,
                debug: `Debug this code and find the issue:\n\n${desc}`
            };
            const prompt = prompts[subaction] || prompts.generate;
            await _simpleAction(ws, clientId, requestId, { action: 'code', status: 'coding', requested: msg.model, prompt, extra: { subaction } });
            break;
        }

        case 'translate': {
            const { text, message, to = 'English', from } = msg;
            const input = text || message;
            if (!input) {
                sendJSON(ws, { type: 'error', id: requestId, error: 'Missing "text" or "message"' });
                return;
            }
            const prompt = from
                ? `Translate the following from ${from} to ${to}:\n\n${input}`
                : `Translate the following to ${to}:\n\n${input}`;
            await _simpleAction(ws, clientId, requestId, { action: 'translate', status: 'translating', requested: msg.model, prompt, extra: { to, from } });
            break;
        }

        case 'brainstorm': {
            const subject = msg.topic || msg.message;
            if (!subject) {
                sendJSON(ws, { type: 'error', id: requestId, error: 'Missing "topic" or "message"' });
                return;
            }
            const prompt = `Brainstorm creative and innovative ideas about: ${subject}\n\nProvide at least 5-8 diverse ideas with brief explanations.`;
            await _simpleAction(ws, clientId, requestId, { action: 'brainstorm', status: 'brainstorming', requested: msg.model, prompt });
            break;
        }

        case 'debate': {
            const subject = msg.topic || msg.message;
            if (!subject) {
                sendJSON(ws, { type: 'error', id: requestId, error: 'Missing "topic" or "message"' });
                return;
            }
            if (typeof api.resolveModels !== 'function') {
                sendJSON(ws, { type: 'error', id: requestId, error: NOT_READY });
                return;
            }
            const r = api.resolveModels(msg.model || 'all');
            const debaters = r && r.mode !== 'error' ? (r.items || []) : [];
            if (debaters.length === 0) {
                sendJSON(ws, { type: 'error', id: requestId, error: (r && r.error) || 'No providers available for debate', timestamp: new Date().toISOString() });
                return;
            }

            sendJSON(ws, { type: 'status', id: requestId, status: 'debating', providers: debaters.map((d) => d.label), timestamp: new Date().toISOString() });

            const startTime = Date.now();
            const results = {};
            for (const item of debaters) {
                try {
                    sendJSON(ws, { type: 'status', id: requestId, status: `asking ${item.label}...`, timestamp: new Date().toISOString() });
                    results[item.label] = await _ask(clientId, item, `Give your perspective on this topic. Be direct and opinionated:\n\n${subject}`);
                } catch (err) {
                    results[item.label] = `Error: ${err.message}`;
                }
                if (!clients.has(clientId)) return;
            }

            sendJSON(ws, {
                type: 'response',
                id: requestId,
                action: 'debate',
                topic: subject,
                results,
                providers: Object.keys(results),
                responseTimeMs: Date.now() - startTime,
                timestamp: new Date().toISOString()
            });
            break;
        }

        case 'audit':
        case 'security_audit': {
            const codeInput = msg.code || msg.message;
            if (!codeInput) {
                sendJSON(ws, { type: 'error', id: requestId, error: 'Missing "code" or "message"' });
                return;
            }
            const prompt = `Perform a security audit on this code. Identify vulnerabilities (SQL injection, XSS, CSRF, etc.), rate severity, and suggest fixes:\n\n${codeInput}`;
            await _simpleAction(ws, clientId, requestId, { action: 'security_audit', status: 'auditing', requested: msg.model, prompt });
            break;
        }

        case 'ping': {
            sendJSON(ws, { type: 'pong', id: requestId, timestamp: new Date().toISOString() });
            break;
        }

        case 'stats': {
            sendJSON(ws, {
                type: 'stats',
                id: requestId,
                data: {
                    ...wsStats,
                    uptime: wsStats.startTime ? Math.floor((Date.now() - wsStats.startTime) / 1000) + 's' : '0s',
                    enabledProviders: _enabled(),
                    clients: Array.from(clients.entries()).map(([cid, c]) => ({
                        id: cid,
                        connectedAt: c.connectedAt.toISOString(),
                        messages: c.messageCount
                    }))
                },
                timestamp: new Date().toISOString()
            });
            break;
        }

        case 'new_conversation':
        case 'new':
        case 'reset': {
            const requested = msg.model || null;
            if (!requested) {
                sendJSON(ws, { type: 'error', id: requestId, error: 'A "model" (provider) is required to reset: chatgpt, claude, gemini, or perplexity.', timestamp: new Date().toISOString() });
                break;
            }
            const picked = _pickOne(requested);
            if (picked.error) {
                sendJSON(ws, { type: 'error', id: requestId, error: `Unknown or disabled provider: ${requested}`, timestamp: new Date().toISOString() });
                break;
            }
            const target = picked.item.provider;
            if (typeof handleMCPRequest !== 'function') {
                sendJSON(ws, { type: 'error', id: requestId, error: NOT_READY, timestamp: new Date().toISOString() });
                break;
            }
            try {
                await handleMCPRequest({ action: 'newConversation', provider: target, data: {} });
                sendJSON(ws, { type: 'response', id: requestId, action: 'new_conversation', provider: target, message: `${target} conversation reset`, timestamp: new Date().toISOString() });
            } catch (err) {
                sendJSON(ws, { type: 'error', id: requestId, error: err.message });
            }
            break;
        }

        default:
            sendJSON(ws, {
                type: 'error',
                id: requestId,
                error: `Unknown action: "${action}"`,
                availableActions: ['ask', 'search', 'code', 'translate', 'brainstorm', 'debate', 'audit', 'new_conversation', 'ping', 'stats'],
                timestamp: new Date().toISOString()
            });
    }
}

function sendJSON(ws, data) {
    if (ws.readyState === 1) {
        ws.send(JSON.stringify(data));
    }
}

module.exports = { initWebSocket, closeWebSocket };
