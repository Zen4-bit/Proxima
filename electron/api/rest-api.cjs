// Proxima — REST API Gateway.
// OpenAI-compatible HTTP gateway for session and BYOK providers with key auth and CSRF protection.

const http = require('http');
const net = require('net');
const { URL } = require('url');
const crypto = require('crypto');
const _fs = require('fs');
const _path = require('path');
const { initWebSocket, closeWebSocket } = require('./ws-server.cjs');
const { scrapeUrl } = require('../../src/tools/web-scraper.cjs');
const { searchDDG, formatResultsMarkdown } = require('../../src/tools/ddg-search.cjs');
const userData = require('../../src/utils/user-data.cjs');
const { buildToolCallingPrompt, parseToolCallResponse, formatToolCallResponse } = require('./tool-calling.cjs');
const { contentToText } = require('./byok/providers/_content.cjs');

const byok = require('./byok/index.cjs');

const { getDocsPage } = require('./pages/docs.cjs');
const { getAPIKeyPage } = require('./pages/apikey.cjs');
const { getCLIDocsPage } = require('./pages/cli.cjs');
const { getWSDocsPage } = require('./pages/ws.cjs');

const REST_PORT = parseInt(process.env.PROXIMA_REST_PORT) || 3210;
const VERSION = (() => { try { return require('../../package.json').version; } catch { return '0.0.0'; } })();
const API_PREFIX = '/v1';

const MODEL_ALIASES = {
    'chatgpt': 'chatgpt', 'gpt': 'chatgpt', 'openai': 'chatgpt',
    'claude': 'claude', 'claude-latest': 'claude', 'anthropic': 'claude', 'sonnet': 'claude', 'opus': 'claude', 'haiku': 'claude',
    'google': 'gemini', 'bard': 'gemini',
    'perplexity': 'perplexity', 'pplx': 'perplexity', 'sonar': 'perplexity',
    'auto': 'auto', 'all': 'all'
};

let handleMCPRequest = null;
let getEnabledProvidersList = null;
let getFileReferenceEnabled = null;
let httpServer = null;
let ipv6Listener = null;

const FILE_READING_OFF = 'Reading files is turned off in Proxima (Settings → General → "Let coding tools read your files").';

function fileReadingAllowed() {
    if (typeof getFileReferenceEnabled !== 'function') return true;
    try { return getFileReferenceEnabled() !== false; } catch { return true; }
}

function getUserDataPath() {
    return userData.getAppUserDataDir();
}

function getApiKeyPath() {
    return _path.join(getUserDataPath(), 'api-key.json');
}

function getRestPortFilePath() {
    return _path.join(getUserDataPath(), 'rest-port.json');
}

let _apiKeyCache;

function loadApiKey() {
    if (_apiKeyCache !== undefined) return _apiKeyCache;
    try {
        const keyPath = getApiKeyPath();
        if (_fs.existsSync(keyPath)) { _apiKeyCache = JSON.parse(_fs.readFileSync(keyPath, 'utf8')); return _apiKeyCache; }
    } catch (e) { }
    _apiKeyCache = null;
    return null;
}

function saveApiKey(keyData) {
    _apiKeyCache = keyData;
    try { _fs.writeFileSync(getApiKeyPath(), JSON.stringify(keyData, null, 2)); }
    catch (e) { console.error('[API Key] Save failed:', e.message); }
}

function generateApiKey() {
    const key = `sk-${crypto.randomBytes(16).toString('hex')}-proxima`;
    const keyData = { key, createdAt: new Date().toISOString(), lastUsed: null, totalUses: 0 };
    saveApiKey(keyData);
    console.log('[API Key] New API key generated and saved.');
    return keyData;
}

function revokeApiKey() {
    try { const p = getApiKeyPath(); if (_fs.existsSync(p)) _fs.unlinkSync(p); _apiKeyCache = null; console.log('[API Key] Key revoked'); return true; }
    catch (e) { return false; }
}

function _sameSecret(given, expected) {
    const a = Buffer.from(String(given));
    const b = Buffer.from(String(expected));
    return a.length === b.length && crypto.timingSafeEqual(a, b);
}

function validateToken(token) {
    const keyData = loadApiKey();
    if (!keyData) return true;
    if (!token) return false;
    if (_sameSecret(token, keyData.key)) {
        keyData.lastUsed = new Date().toISOString();
        keyData.totalUses = (keyData.totalUses || 0) + 1;
        if ((keyData.totalUses % 20) === 0) saveApiKey(keyData);
        return true;
    }
    return false;
}

function _requestToken(req) {
    const bearer = (req.headers['authorization'] || '').replace(/^Bearer\s+/i, '').trim();
    return bearer || String(req.headers['x-api-key'] || '').trim();
}

function validateApiKey(req) {
    return validateToken(_requestToken(req));
}

// Browsers cannot set WebSocket headers, so the key may also come as ?api_key=.
function isWsAuthorized(req, url) {
    const keyData = loadApiKey();
    if (!keyData) return true;
    let token = _requestToken(req);
    if (!token && url && url.searchParams) {
        token = (url.searchParams.get('api_key') || url.searchParams.get('key') || '').trim();
    }
    return validateToken(token);
}

function getApprovedOrigins() {
    const list = new Set();

    if (process.env.PROXIMA_ALLOWED_ORIGINS) {
        for (const item of process.env.PROXIMA_ALLOWED_ORIGINS.split(',')) {
            const trimmed = item.trim();
            if (!trimmed) continue;
            try {
                const u = new URL(trimmed);
                list.add(`${u.protocol}//${u.host}`);
            } catch {
                const p = parseInt(trimmed, 10);
                if (Number.isInteger(p) && p > 0 && p <= 65535) {
                    list.add(`http://localhost:${p}`);
                    list.add(`http://127.0.0.1:${p}`);
                    list.add(`http://[::1]:${p}`);
                }
            }
        }
    }
    return list;
}

// CSRF origin check
function isAllowedOrigin(req) {
    const origin = req.headers['origin'];
    if (!origin) return true;
    try {
        const u = new URL(origin);
        const host = u.hostname;
        const isLoopback = host === 'localhost' || host === '127.0.0.1' || host === '[::1]' || host === '::1';
        if (!isLoopback) return false;

        const serverPort = req.socket && req.socket.localPort;
        const originPort = u.port
            ? parseInt(u.port, 10)
            : (u.protocol === 'https:' ? 443 : 80);

        if (serverPort && originPort === serverPort) {
            return true;
        }

        const approved = getApprovedOrigins();
        const originNormalized = `${u.protocol}//${u.host}`;
        if (approved.has(originNormalized)) {
            return true;
        }

        return false;
    } catch {
        return false;
    }
}

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '::1', '[::1]']);

// DNS-rebinding guard: only loopback or configured Host names pass.
function isAllowedHost(req) {
    const raw = String(req.headers['host'] || '').trim().toLowerCase();
    if (!raw) return true;
    let host = raw.startsWith('[') ? raw.slice(0, raw.indexOf(']') + 1) : raw.split(':')[0];
    // Normalizes equivalent forms such as [0:0:0:0:0:0:0:1] and 127.1.
    try { host = new URL(`http://${host}`).hostname; } catch { }
    if (LOOPBACK_HOSTS.has(host)) return true;
    const extra = (process.env.PROXIMA_ALLOWED_HOSTS || '').split(',').map((h) => h.trim().toLowerCase()).filter(Boolean);
    return extra.includes(host);
}

function corsHeaders(req) {
    const origin = req.headers['origin'];
    const allowOrigin = (origin && isAllowedOrigin(req)) ? origin : 'http://localhost';
    return {
        'Access-Control-Allow-Origin': allowOrigin,
        'Vary': 'Origin',
        'Access-Control-Allow-Methods': 'GET, POST, DELETE, OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type, Authorization, x-api-key, x-provider-key',
    };
}

const stats = { totalRequests: 0, totalErrors: 0, startTime: null, providers: {} };

function initProviderStats(p) {
    if (!stats.providers[p]) stats.providers[p] = { totalCalls: 0, totalErrors: 0, totalTimeMs: 0, avgTimeMs: 0, minTimeMs: Infinity, maxTimeMs: 0, lastCallTime: null, last5: [] };
}

function recordCall(provider, timeMs, isError = false) {
    initProviderStats(provider);
    const p = stats.providers[provider];
    p.totalCalls++; stats.totalRequests++;
    if (isError) { p.totalErrors++; stats.totalErrors++; return; }
    p.totalTimeMs += timeMs;
    p.avgTimeMs = Math.round(p.totalTimeMs / (p.totalCalls - p.totalErrors));
    if (timeMs < p.minTimeMs) p.minTimeMs = timeMs;
    if (timeMs > p.maxTimeMs) p.maxTimeMs = timeMs;
    p.lastCallTime = new Date().toISOString();
    p.last5.push(timeMs); if (p.last5.length > 5) p.last5.shift();
}

function getFormattedStats() {
    const formatted = {};
    for (const [name, d] of Object.entries(stats.providers)) {
        formatted[name] = {
            calls: d.totalCalls, errors: d.totalErrors,
            avgTime: d.avgTimeMs > 0 ? `${(d.avgTimeMs / 1000).toFixed(1)}s` : '-',
            minTime: d.minTimeMs < Infinity ? `${(d.minTimeMs / 1000).toFixed(1)}s` : '-',
            maxTime: d.maxTimeMs > 0 ? `${(d.maxTimeMs / 1000).toFixed(1)}s` : '-',
            last5: d.last5.map(t => `${(t / 1000).toFixed(1)}s`), lastCall: d.lastCallTime
        };
    }
    return { uptime: `${Math.floor(process.uptime())}s`, totalRequests: stats.totalRequests, totalErrors: stats.totalErrors, providers: formatted };
}

function initRestAPI(config) {
    handleMCPRequest = config.handleMCPRequest;
    getEnabledProvidersList = config.getEnabledProviders;
    getFileReferenceEnabled = config.getFileReferenceEnabled || null;
}

function parseBody(req) {
    return new Promise((resolve, reject) => {
        const chunks = [];
        let size = 0;
        const MAX = 10 * 1024 * 1024;
        req.on('data', chunk => {
            size += chunk.length;
            if (size > MAX) {
                req.destroy();
                const e = new Error('Request body too large');
                e.statusCode = 413;
                reject(e);
                return;
            }
            chunks.push(chunk);
        });
        req.on('end', () => {
            try {
                const body = Buffer.concat(chunks).toString('utf8');
                resolve(body ? JSON.parse(body) : {});
            } catch {
                const e = new Error('Invalid JSON body');
                e.statusCode = 400;
                reject(e);
            }
        });
        req.on('error', reject);
    });
}

function sendJSON(res, code, data) {
    const cors = res._proximaCors || { 'Access-Control-Allow-Origin': 'http://localhost', 'Vary': 'Origin' };
    res.writeHead(code, { 'Content-Type': 'application/json', ...cors, 'X-Powered-By': 'Proxima AI' });
    res.end(JSON.stringify(data, null, 2));
}

function sendError(res, code, msg, type = 'api_error') {
    sendJSON(res, code, { error: { message: msg, type, code }, timestamp: new Date().toISOString() });
}

function getEnabled() {
    if (byok.keys.isEnabled()) {
        return byok.keys.listConfigured();
    }
    return getEnabledProvidersList ? getEnabledProvidersList() : [];
}

function resolveModel(m) {
    if (!m) return 'auto';
    const clean = String(m).trim();

    if (clean.includes('@')) {
        return clean.toLowerCase();
    }

    const lower = clean.toLowerCase();

    if (lower.startsWith('chatgpt:')) {
        const sub = lower.split(':')[1];
        if (sub === 'auto' || sub === 'default') return 'chatgpt:auto';
        if (sub === 'thinking' || sub === 'reasoning') return 'chatgpt:thinking';
        if (sub === 'instant') return 'chatgpt:instant';
        if (sub === 'mini') return 'chatgpt:mini';
        return 'chatgpt:' + sub;
    }

    if (lower.startsWith('chatgpt-') || lower.startsWith('gpt-')) {
        const suffix = lower.startsWith('chatgpt-') ? lower.replace('chatgpt-', '') : lower;
        if (suffix === 'latest') return 'chatgpt';
        if (suffix === 'auto' || suffix === 'default') return 'chatgpt:auto';
        if (suffix === 'thinking' || suffix === 'reasoning') return 'chatgpt:thinking';
        if (suffix === 'instant') return 'chatgpt:instant';
        if (suffix === 'mini') return 'chatgpt:mini';
        return 'chatgpt:' + suffix;
    }

    if (lower.startsWith('gemini:')) {
        return 'gemini:' + lower.slice('gemini:'.length);
    }

    if (['latest', 'flash', 'pro', 'argon'].includes(lower)) {
        return 'gemini:' + lower;
    }

    if (lower.startsWith('gemini-')) {
        return 'gemini:' + lower.slice('gemini-'.length);
    }

    if (lower === 'gemini') {
        return 'gemini:auto';
    }

    return MODEL_ALIASES[lower] || lower;
}

function _parseResolved(resolvedStr) {
    let baseProvider, gemini = null, chatgpt = null, byokModelId = null;

    if (resolvedStr.includes('@')) {
        const atIdx = resolvedStr.indexOf('@');
        baseProvider = resolvedStr.substring(0, atIdx);
        byokModelId = resolvedStr.substring(atIdx + 1);
    } else {
        const parts = resolvedStr.split(':');
        baseProvider = parts[0];
        if (baseProvider === 'gemini') gemini = parts.slice(1).join(':') || null;
        if (baseProvider === 'chatgpt') {
            chatgpt = parts.slice(1).join(':') || null;
            gemini = chatgpt; // .gemini is also read as the generic engine slot
        }
    }

    return { baseProvider, gemini, chatgpt, byokModelId };
}

function _item(resolvedStr) {
    const parsed = _parseResolved(resolvedStr);
    return { label: resolvedStr, provider: parsed.baseProvider, ...parsed };
}

function _shape(mode, items) {
    return {
        mode,
        items,
        providers: items.map((i) => i.provider),
        gemini: items[0] ? items[0].gemini : null,
        geminis: items.map((i) => i.gemini),
        chatgpt: items[0] ? items[0].chatgpt : null,
        chatgpts: items.map((i) => i.chatgpt),
        byokModelId: items[0] ? items[0].byokModelId : null,
        byokModelIds: items.map((i) => i.byokModelId),
    };
}

function resolveModels(modelField, byokKey = null) {
    const enabled = getEnabled();
    const usable = (provider) => enabled.includes(provider) || (byokKey && byok.keys.VALID_PROVIDERS.includes(provider));

    if (Array.isArray(modelField)) {
        const seen = new Set();
        const items = modelField
            .map((m) => _item(resolveModel(m)))
            .filter((i) => i.provider !== 'auto' && i.provider !== 'all' && usable(i.provider))
            .filter((i) => (seen.has(i.label) ? false : seen.add(i.label)));
        if (items.length === 0) return { mode: 'error', providers: [], items: [], error: `None of [${modelField.join(', ')}] available` };
        return _shape(items.length === 1 ? 'single' : 'multi', items);
    }
    const resolved = resolveModel(modelField);
    if (resolved === 'all') {
        return _shape('all', enabled.map((p) => ({ label: p, provider: p, baseProvider: p, gemini: null, chatgpt: null, byokModelId: null })));
    }
    if (resolved === 'auto') {
        const best = pickBestProvider();
        return best ? _shape('single', [_item(best)]) : { mode: 'error', providers: [], items: [], error: 'No providers available' };
    }
    const item = _item(resolved);
    if (usable(item.provider)) return _shape('single', [item]);
    return { mode: 'error', providers: [], items: [], error: `"${modelField}" not available. Enabled: ${enabled.join(', ')}` };
}

// Skip degraded providers
function _isDegraded(providerName) {
    const p = stats.providers[providerName];
    if (!p || p.totalCalls < 3) return false;
    const errorRate = p.totalErrors / p.totalCalls;
    return errorRate > 0.5;
}

function pickBestProvider(preferred) {
    const enabled = getEnabled();
    if (preferred && preferred !== 'auto') {
        let base = String(preferred).toLowerCase().trim();
        if (base.includes('@')) base = base.slice(0, base.indexOf('@'));
        else if (base.includes(':')) base = base.slice(0, base.indexOf(':'));
        if (['latest', 'flash', 'pro', 'argon'].includes(base) || base.startsWith('gemini')) {
            base = 'gemini';
        } else if (base.startsWith('gpt-') || base.startsWith('chatgpt')) {
            base = 'chatgpt';
        } else if (MODEL_ALIASES[base] && MODEL_ALIASES[base] !== 'auto' && MODEL_ALIASES[base] !== 'all') {
            base = MODEL_ALIASES[base];
        }
        return enabled.includes(base) ? base : null;
    }

    const priorityList = ['claude', 'chatgpt', 'gemini', 'perplexity', 'deepseek', 'groq', 'xai', 'openrouter', 'together', 'fireworks', 'mistral', 'nvidia'];
    const priority = priorityList.filter(p => enabled.includes(p));
    if (priority.length === 0) {
        return enabled.length > 0 ? enabled[0] : null;
    }
    const healthy = priority.find(p => !_isDegraded(p));
    return healthy || priority[0];
}

function extractMessage(body) {
    if (body.messages && Array.isArray(body.messages)) {
        const userMsgs = body.messages.filter(m => m && m.role === 'user');
        if (userMsgs.length > 0) {
            const text = contentToText(userMsgs[userMsgs.length - 1].content).trim();
            return text || null;
        }
    }
    const direct = body.message || body.query || body.prompt || body.content || body.text || body.question || null;
    if (direct == null) return null;
    return contentToText(direct).trim() || null;
}

// Web chats keep their own history, so system text is sent only on the first turn.
function buildSessionPrompt(body, message) {
    const msgs = Array.isArray(body && body.messages) ? body.messages : [];
    if (msgs.some((m) => m && m.role === 'assistant')) return message;
    const system = msgs.filter((m) => m && (m.role === 'system' || m.role === 'developer')).map((m) => contentToText(m.content).trim()).filter(Boolean);
    if (system.length === 0) return message;
    return `[Instructions]\n${system.join('\n\n')}\n\n[Request]\n${message}`;
}

async function queryProvider(provider, messageOrMessages, opts = {}) {
    const {
        filePath = null, gemini = null, chatgpt = null, onChunk = null, conversationId = null,
        byokKey = null, tools = null, byokModelId = null, thinkingLevel = null, requestId = null, signal = null,
    } = opts;
    if (signal && signal.aborted) throw new Error('Request cancelled by user');
    const effectiveKey = byokKey || (byok.keys.isEnabled() ? byok.keys.getKey(provider) : null);
    if (effectiveKey) {
        initProviderStats(provider);
        const start = Date.now();
        try {
            const history = Array.isArray(messageOrMessages)
                ? messageOrMessages.map(m => ({ ...m }))
                : [{ role: 'user', content: messageOrMessages }];

            const result = await byok.callProvider(provider, effectiveKey, history, {
                filePath, engine: gemini, onChunk, tools, modelId: byokModelId || null, signal,
            });

            const elapsed = Date.now() - start;

            if (!result.text && (!result.toolCalls || result.toolCalls.length === 0)) {
                throw new Error(`${provider} returned empty response (no text, no tool calls) after ${(elapsed/1000).toFixed(1)}s`);
            }

            recordCall(provider, elapsed);
            return {
                text: result.text,
                toolCalls: result.toolCalls || null,
                model: result.model || provider,
                responseTimeMs: elapsed
            };
        } catch (e) {
            recordCall(provider, 0, true);
            throw e;
        }
    }

    if (typeof handleMCPRequest !== 'function') throw new Error('Proxima is still starting. Try again in a moment.');
    initProviderStats(provider); const start = Date.now();
    try {
        const text = Array.isArray(messageOrMessages)
            ? buildSessionPrompt({ messages: messageOrMessages }, extractMessage({ messages: messageOrMessages }) || '')
            : messageOrMessages;
        const sendResult = await handleMCPRequest({
            action: 'sendMessage',
            provider,
            data: { message: text, filePath, gemini, chatgpt, onChunk, conversationId, thinking_level: thinkingLevel, requestId },
        });
        if (!sendResult.success) throw new Error(sendResult.error || `Failed to send to ${provider}`);

        const responseText = (sendResult.response && sendResult.response.length > 0) ? sendResult.response : '';
        if (!responseText) {
            const elapsed = Date.now() - start;
            throw new Error(`${provider} returned empty response after all retry attempts (${(elapsed/1000).toFixed(1)}s)`);
        }

        const elapsed = Date.now() - start; recordCall(provider, elapsed);
        return { text: responseText, model: provider, responseTimeMs: elapsed };
    } catch (e) { recordCall(provider, 0, true); throw e; }
}

/** Results are keyed by label, so "gemini:pro" and "gemini:flash" stay separate. */
async function queryMultiple(items, message, opts = {}) {
    const results = {}, timings = {}, labels = [];
    const entries = items.map((it) => (typeof it === 'string' ? { label: it, provider: it } : it));
    await Promise.all(entries.map(async (it) => {
        labels.push(it.label);
        try {
            const r = await queryProvider(it.provider, message, {
                filePath: opts.filePath || null,
                gemini: it.gemini || null,
                chatgpt: it.chatgpt || null,
                byokKey: opts.byokKey || null,
                byokModelId: it.byokModelId || null,
                thinkingLevel: opts.thinkingLevel || null,
                requestId: opts.requestIdFor ? opts.requestIdFor(it.provider) : null,
                signal: opts.signal || null,
            });
            results[it.label] = r.text;
            timings[it.label] = r.responseTimeMs;
        } catch (e) {
            results[it.label] = null;
            timings[it.label] = { error: e.message };
        }
    }));
    return { results, timings, models: entries.map((e) => e.label) };
}

function estimateTokens(t) { return t ? Math.ceil(String(t).length / 4) : 0; }

function formatChatResponse(result, model, promptText = '') {
    const ct = estimateTokens(result.text);
    const pt = estimateTokens(promptText);
    return {
        id: `chatcmpl-${Date.now()}`, object: 'chat.completion', created: Math.floor(Date.now() / 1000), model: result.model || model,
        choices: [{ index: 0, message: { role: 'assistant', content: result.text }, finish_reason: 'stop' }],
        usage: { prompt_tokens: pt, completion_tokens: ct, total_tokens: pt + ct },
        proxima: { provider: result.model, responseTimeMs: result.responseTimeMs }
    };
}

function sendStreamResponse(res, text, model) {
    text = text == null ? '' : String(text);
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', 'Connection': 'keep-alive', ...(res._proximaCors || {}) });
    const id = `chatcmpl-${Date.now()}`, created = Math.floor(Date.now() / 1000);
    for (let i = 0; i < text.length;) {
        if (res.destroyed || res.writableEnded) return;
        // Do not split a UTF-16 surrogate pair across chunks.
        let end = Math.min(i + 20, text.length);
        const last = text.charCodeAt(end - 1);
        if (end < text.length && last >= 0xD800 && last <= 0xDBFF) end += 1;
        res.write(`data: ${JSON.stringify({ id, object: 'chat.completion.chunk', created, model, choices: [{ index: 0, delta: { content: text.slice(i, end) }, finish_reason: null }] })}\n\n`);
        i = end;
    }
    if (res.destroyed || res.writableEnded) return;
    res.write(`data: ${JSON.stringify({ id, object: 'chat.completion.chunk', created, model, choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] })}\n\n`);
    res.write('data: [DONE]\n\n'); res.end();
}

function sendStreamToolCallResponse(res, toolCalls, model) {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', 'Connection': 'keep-alive', ...(res._proximaCors || {}) });
    const id = `chatcmpl-${Date.now()}`, created = Math.floor(Date.now() / 1000);
    const deltas = toolCalls.map((tc, i) => ({ index: i, id: tc.id, type: 'function', function: { name: tc.function.name, arguments: tc.function.arguments } }));
    res.write(`data: ${JSON.stringify({ id, object: 'chat.completion.chunk', created, model, choices: [{ index: 0, delta: { role: 'assistant', content: null, tool_calls: deltas }, finish_reason: null }] })}\n\n`);
    res.write(`data: ${JSON.stringify({ id, object: 'chat.completion.chunk', created, model, choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] })}\n\n`);
    res.write('data: [DONE]\n\n'); res.end();
}

function formatAllResponse(allResults) {
    const choices = []; let i = 0;
    for (const [label, text] of Object.entries(allResults.results)) {
        if (text) choices.push({ index: i++, message: { role: 'assistant', content: text }, finish_reason: 'stop', model: label, responseTimeMs: allResults.timings[label] });
    }
    return { id: `proxima-${Date.now()}`, object: 'chat.completion', created: Math.floor(Date.now() / 1000), model: 'all', choices, proxima: { providers: allResults.models, timings: allResults.timings } };
}

const { createRouteHandler } = require('./routes.cjs');
const getBoundPort = () => (httpServer && httpServer.address() && typeof httpServer.address().port === 'number' ? httpServer.address().port : null);

const handleRoute = createRouteHandler({
    API_PREFIX, VERSION, MODEL_ALIASES,
    sendJSON, sendError, getEnabled, resolveModels, pickBestProvider, extractMessage,
    queryProvider, queryMultiple, formatChatResponse, formatAllResponse, sendStreamResponse, sendStreamToolCallResponse,
    getFormattedStats, handleMCPRequest: () => handleMCPRequest, loadApiKey,
    getDocsPage, getAPIKeyPage, getCLIDocsPage, getWSDocsPage,
    scrapeUrl, searchDDG, formatResultsMarkdown,
    buildToolCallingPrompt, parseToolCallResponse, formatToolCallResponse,
    byok,
    getBoundPort,
    fileReadingAllowed, FILE_READING_OFF,
});

const PUBLIC_PATHS = new Set(['/', '/docs', '/cli', '/ws', '/websocket', '/openapi.json', '/v1/openapi.json', '/api-key', '/v1/byok/models', '/v1/models', '/v1/stats', '/v1/functions']);

async function _handleHttp(req, res) {
    res._proximaCors = corsHeaders(req);

    if (!isAllowedHost(req)) {
        return sendError(res, 403, 'Requests must be sent to localhost', 'forbidden');
    }

    if (req.method === 'OPTIONS') {
        if (!isAllowedOrigin(req)) {
            return sendError(res, 403, 'Cross-origin requests are not allowed', 'forbidden');
        }
        res.writeHead(204, { ...res._proximaCors, 'Access-Control-Max-Age': '86400' });
        return res.end();
    }

    if (!isAllowedOrigin(req)) {
        return sendError(res, 403, 'Cross-origin requests are not allowed', 'forbidden');
    }

    let url;
    try {
        url = new URL(req.url, `http://localhost:${REST_PORT}`);
    } catch {
        return sendError(res, 400, 'Malformed request URL', 'invalid_request_error');
    }

    if (!PUBLIC_PATHS.has(url.pathname) && !validateApiKey(req)) {
        return sendError(res, 401, 'Invalid or missing API key', 'authentication_error');
    }
    const body = req.method === 'POST' ? await parseBody(req) : {};
    const providerKey = (req.headers['x-provider-key'] || '').trim();
    if (providerKey) body._byokKey = providerKey;
    await handleRoute(req.method, url.pathname, body, res, req);
}

// "localhost" often resolves to ::1 first, and some clients do not fall back to 127.0.0.1.
function _listenOnIPv6Loopback(port) {
    const forward = net.createServer((socket) => {
        if (httpServer) httpServer.emit('connection', socket);
        else socket.destroy();
    });
    forward.on('error', (err) => {
        if (!['EADDRINUSE', 'EADDRNOTAVAIL', 'EAFNOSUPPORT', 'EINVAL'].includes(err.code)) {
            console.error('[API] IPv6 loopback listener failed:', err.message);
        }
        try { forward.close(); } catch { }
        if (ipv6Listener === forward) ipv6Listener = null;
    });
    forward.listen({ port, host: '::1', ipv6Only: true });
    ipv6Listener = forward;
}

function startRestAPI() {
    if (!handleMCPRequest) { console.error('[API] Not initialized'); return; }
    if (httpServer) return httpServer;

    httpServer = http.createServer((req, res) => {
        _handleHttp(req, res).catch((err) => {
            console.error('[API] Error:', err && err.message);
            if (!res.headersSent) {
                try { sendError(res, (err && err.statusCode) || 500, (err && err.message) || 'Internal error'); } catch { }
            } else {
                try { res.end(); } catch { }
            }
        });
    });

    const server = httpServer;
    const onListening = () => {
        stats.startTime = new Date();
        const boundPort = (server.address() && server.address().port) || REST_PORT;
        console.log(`[API] Proxima API v${VERSION} at http://localhost:${boundPort}`);
        _listenOnIPv6Loopback(boundPort);
        try {
            const portFile = getRestPortFilePath();
            const portDir = _path.dirname(portFile);
            if (!_fs.existsSync(portDir)) _fs.mkdirSync(portDir, { recursive: true });
            _fs.writeFileSync(portFile, JSON.stringify({ port: boundPort, pid: process.pid, updatedAt: Date.now() }));
        } catch (e) {
            console.error('[API] Could not write rest-port.json:', e.message);
        }
        try {
            initWebSocket(server, handleMCPRequest, getEnabled,
                { isAllowedOrigin, isWsAuthorized, isAllowedHost },
                { queryProvider, resolveModels, extractMessage, fileReadingAllowed, FILE_READING_OFF });
            console.log(`[API] WebSocket at ws://localhost:${boundPort}/ws`);
        }
        catch (err) { console.error('[API] WebSocket init failed:', err.message); }
    };

    const MAX_PORT_ATTEMPTS = 20;
    let _portAttempt = 0;

    server.once('listening', onListening);
    server.listen(REST_PORT, '127.0.0.1');

    server.on('error', (err) => {
        if (err.code === 'EADDRINUSE') {
            if (_portAttempt < MAX_PORT_ATTEMPTS) {
                const busyPort = REST_PORT + _portAttempt;
                _portAttempt++;
                const nextPort = REST_PORT + _portAttempt;
                console.error(`[API] Port ${busyPort} in use, trying ${nextPort}`);
                server.listen(nextPort, '127.0.0.1');
            } else {
                console.error(`[API] Could not bind any port in range ${REST_PORT}-${REST_PORT + MAX_PORT_ATTEMPTS}. Giving up.`);
                if (httpServer === server) httpServer = null;
            }
        } else {
            console.error('[API] Error:', err.message);
        }
    });
    return server;
}

function stopRestAPI() {
    try { closeWebSocket(); } catch (err) { console.error('[API] WS close failed:', err.message); }
    if (ipv6Listener) {
        try { ipv6Listener.close(); } catch { }
        ipv6Listener = null;
    }
    try {
        const portFile = getRestPortFilePath();
        if (_fs.existsSync(portFile)) {
            try {
                const data = JSON.parse(_fs.readFileSync(portFile, 'utf8'));
                if (data && data.pid === process.pid) {
                    _fs.unlinkSync(portFile);
                }
            } catch {
                _fs.unlinkSync(portFile);
            }
        }
    } catch (e) {}
    if (httpServer) {
        const server = httpServer;
        httpServer = null;
        server.close(() => console.log('[API] Stopped'));
        if (typeof server.closeAllConnections === 'function') server.closeAllConnections();
    }
}
function isRestAPIRunning() { return httpServer !== null && httpServer.listening; }

module.exports = {
    initRestAPI,
    startRestAPI,
    stopRestAPI,
    isRestAPIRunning,
    generateApiKey,
    revokeApiKey,
    loadApiKey,
    byok,
    getRestPortFilePath,
    getUserDataPath,
    isAllowedOrigin,
    isAllowedHost,
    isWsAuthorized,
    validateApiKey,
    getApprovedOrigins,
    getBoundPort,
    resolveModel,
    resolveModels,
    pickBestProvider,
    extractMessage,
    buildSessionPrompt,
    queryMultiple,
    sendStreamResponse,
};
