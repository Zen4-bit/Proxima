// Proxima SDK - JavaScript/Node.js client

class ProximaResponse {
    constructor(data) {
        this._data = data;
        const first = (data.choices || [])[0] || {};
        const msg = first.message || {};
        const proxima = data.proxima || {};

        this.text = msg.content || '';
        this.model = data.model || first.model || '';
        this.id = data.id || '';
        this.finishReason = first.finish_reason || '';
        this.responseTimeMs = proxima.responseTimeMs || 0;
        this.provider = proxima.provider || this.model;
        this.function = data.function || '';
    }

    toString() { return this.text; }
    toJSON() { return this._data; }
}

function _readAppFiles(name) {
    if (typeof process === 'undefined' || typeof require === 'undefined') return [];
    const _env = process.env || {};
    try {
        const fs = require('fs');
        const path = require('path');
        let dirs;
        if (_env.PROXIMA_DATA_DIR) {
            dirs = [_env.PROXIMA_DATA_DIR];
        } else {
            const home = _env.HOME || require('os').homedir();
            let base;
            if (process.platform === 'win32') base = _env.APPDATA || path.join(_env.USERPROFILE || home, 'AppData', 'Roaming');
            else if (process.platform === 'darwin') base = path.join(home, 'Library', 'Application Support');
            else base = _env.XDG_CONFIG_HOME || path.join(home, '.config');
            dirs = [path.join(base, 'Proxima'), path.join(base, 'proxima')];
        }
        const found = [];
        for (const dir of dirs) {
            const file = path.join(dir, name);
            try { found.push({ file, at: fs.statSync(file).mtimeMs }); } catch {}
        }
        found.sort((x, y) => y.at - x.at);
        const out = [];
        for (const { file } of found) {
            try { out.push(JSON.parse(fs.readFileSync(file, 'utf8'))); } catch {}
        }
        return out;
    } catch {
        return [];
    }
}

function _discoverRestPort() {
    const _env = (typeof process !== 'undefined' && process.env) ? process.env : {};
    if (_env.PROXIMA_REST_PORT || _env.PROXIMA_PORT) {
        const p = parseInt(_env.PROXIMA_REST_PORT || _env.PROXIMA_PORT, 10);
        if (Number.isInteger(p) && p > 0 && p <= 65535) return p;
    }
    for (const data of _readAppFiles('rest-port.json')) {
        const p = parseInt(data && data.port, 10);
        if (Number.isInteger(p) && p > 0 && p <= 65535) return p;
    }
    return 3210;
}

function _discoverApiKey() {
    const _env = (typeof process !== 'undefined' && process.env) ? process.env : {};
    const fromEnv = String(_env.PROXIMA_API_KEY || '').trim();
    if (fromEnv) return fromEnv;
    for (const data of _readAppFiles('api-key.json')) {
        if (data && typeof data.key === 'string' && data.key.trim()) return data.key.trim();
    }
    return null;
}

// Collects an OpenAI-style event stream into one chat.completion object.
async function _readEventStream(res, onChunk) {
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let text = '';
    let id = '';
    let model = '';
    let finish = 'stop';
    let toolCalls = null;
    const handle = (line) => {
        if (!line.startsWith('data:')) return;
        const payload = line.slice(5).trim();
        if (!payload || payload === '[DONE]') return;
        let event;
        try { event = JSON.parse(payload); } catch { return; }
        if (event.error) throw new Error(event.error.message || 'The answer stream failed');
        id = event.id || id;
        model = event.model || model;
        const choice = (event.choices || [])[0] || {};
        const delta = choice.delta || {};
        if (delta.content) {
            text += delta.content;
            if (onChunk) onChunk(delta.content);
        }
        if (Array.isArray(delta.tool_calls)) toolCalls = (toolCalls || []).concat(delta.tool_calls);
        if (choice.finish_reason) finish = choice.finish_reason;
    };
    for (;;) {
        const { value, done } = await reader.read();
        buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = done ? '' : lines.pop();
        for (const line of lines) handle(line.trim());
        if (done) break;
    }
    const message = { role: 'assistant', content: text };
    if (toolCalls) message.tool_calls = toolCalls;
    return { id, model, object: 'chat.completion', choices: [{ index: 0, message, finish_reason: finish }] };
}

class Proxima {

    // The default timeout matches Proxima's 6-minute answer limit.
    constructor({ baseUrl = null, apiKey = null, model = 'auto', timeout = 360000, maxRetries = 3 } = {}) {
        const port = _discoverRestPort();
        this.baseUrl = (baseUrl || `http://127.0.0.1:${port}`).replace(/\/$/, '');
        this.defaultModel = model;
        this.timeout = timeout;
        this.maxRetries = maxRetries;
        this.headers = { 'Content-Type': 'application/json' };
        const key = apiKey || _discoverApiKey();
        if (key) this.headers['Authorization'] = `Bearer ${key}`;
    }


    async chat(message = '', options = {}) {
        const { model, thinking_level, thinkingLevel, reasoning_effort, onChunk, ...rest } = options;
        const body = {
            model: model || this.defaultModel,
            ...rest
        };
        const resolvedThinking = thinking_level || thinkingLevel;
        if (resolvedThinking) body.thinking_level = resolvedThinking;
        if (reasoning_effort) body.reasoning_effort = reasoning_effort;
        if (message) body.message = message;

        return this._post('/v1/chat/completions', body, onChunk || null);
    }


    async getModels() {
        const data = await this._get('/v1/models');
        return data.data || [];
    }


    async getFunctions() {
        return this._get('/v1/functions');
    }


    async getStats() {
        return this._get('/v1/stats');
    }


    async newConversation(provider) {
        return this._postRaw('/v1/conversations/new', { provider });
    }



    async _fetchWithRetry(url, options, timeoutMs) {
        let lastError = null;

        for (let attempt = 0; attempt < this.maxRetries; attempt++) {
            try {
                const controller = new AbortController();
                const timer = setTimeout(() => controller.abort(), timeoutMs);

                try {
                    return await fetch(url, { ...options, signal: controller.signal });
                } finally {
                    clearTimeout(timer);
                }
            } catch (err) {
                if (err.name === 'AbortError') {
                    // Not retried: the request may still be running, so a retry could send it twice.
                    throw new Error(`Request to ${url} timed out after ${timeoutMs}ms`);
                }
                // Only ECONNREFUSED is retried: the request never reached the server.
                if (err.code === 'ECONNREFUSED' || err.cause?.code === 'ECONNREFUSED') {
                    lastError = new Error(
                        `Cannot connect to Proxima at ${this.baseUrl}. ` +
                        `Is the Proxima app running? (attempt ${attempt + 1}/${this.maxRetries})`
                    );
                } else {
                    throw err;
                }


                if (attempt < this.maxRetries - 1) {
                    await new Promise(r => setTimeout(r, 1000 * (attempt + 1)));
                }
            }
        }

        throw lastError;
    }

    _endpointUrl(endpoint) {
        const base = this.baseUrl.replace(/\/+$/, '');
        const ep = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
        if (base.endsWith('/v1') && ep.startsWith('/v1/')) {
            return `${base}${ep.slice(3)}`;
        }
        return `${base}${ep}`;
    }

    async _post(endpoint, body, onChunk = null) {
        const res = await this._fetchWithRetry(this._endpointUrl(endpoint), {
            method: 'POST',
            headers: this.headers,
            body: JSON.stringify(body)
        }, this.timeout);

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.error?.message || `API error: ${res.status}`);
        }
        const type = (res.headers && typeof res.headers.get === 'function' && res.headers.get('content-type')) || '';
        if (type.includes('text/event-stream')) return new ProximaResponse(await _readEventStream(res, onChunk));
        return new ProximaResponse(await res.json());
    }

    async _postRaw(endpoint, body) {
        const res = await this._fetchWithRetry(this._endpointUrl(endpoint), {
            method: 'POST',
            headers: this.headers,
            body: JSON.stringify(body)
        }, 30000);
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error?.message || `API error: ${res.status}`);
        return data;
    }

    async _get(endpoint) {
        const res = await this._fetchWithRetry(this._endpointUrl(endpoint), {
            headers: this.headers
        }, 30000);
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.error?.message || `API error: ${res.status}`);
        }
        return res.json();
    }
}

Proxima.Proxima = Proxima;
Proxima.ProximaResponse = ProximaResponse;
Proxima.default = Proxima;

if (typeof module !== 'undefined' && module.exports) {
    module.exports = Proxima;
    module.exports.Proxima = Proxima;
    module.exports.ProximaResponse = ProximaResponse;
    module.exports.default = Proxima;
}

if (typeof globalThis !== 'undefined') {
    globalThis.Proxima = Proxima;
    globalThis.ProximaResponse = ProximaResponse;
}
