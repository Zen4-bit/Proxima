// Starts the real REST/WebSocket server on a free port with a fake app behind it.

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import net from 'node:net';
import path from 'node:path';
import http from 'node:http';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const WebSocket = require('ws');
const THIS_FILE = fileURLToPath(import.meta.url);

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'proxima-rest-live-'));
process.env.PROXIMA_DATA_DIR = dataDir;

function freePort() {
    return new Promise((resolve) => {
        const s = net.createServer();
        s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(port)); });
    });
}

const PORT = await freePort();
process.env.PROXIMA_REST_PORT = String(PORT);
const rest = require('../../electron/api/rest-api.cjs');

const state = { enabled: ['claude', 'gemini', 'perplexity'], fileReading: true };
const sent = [];
const cancels = [];
const hanging = new Map();

async function fakeApp(req) {
    const d = req.data || {};
    if (req.action === 'sendMessage') {
        sent.push({ provider: req.provider, message: d.message, gemini: d.gemini, requestId: d.requestId, streamed: typeof d.onChunk === 'function', thinking: d.thinking_level, conversationId: d.conversationId });
        if (d.message === 'HANG') return new Promise((resolve) => hanging.set(d.requestId, resolve));
        if (d.message === 'EMPTY') return { success: true, response: '' };
        if (typeof d.onChunk === 'function') { d.onChunk('Hel'); d.onChunk('lo'); return { success: true, response: 'Hello' }; }
        if (String(d.message).includes('Allowed tool names')) {
            return { success: true, response: '{"tool_calls":[{"function":{"name":"read_file","arguments":{"path":"a.txt"}}}]}' };
        }
        return { success: true, response: `echo:${req.provider}` };
    }
    if (req.action === 'cancel') {
        cancels.push(req);
        const id = d.requestId;
        if (id && hanging.has(id)) { hanging.get(id)({ success: false, error: 'Request cancelled by user' }); hanging.delete(id); }
        return { success: true };
    }
    if (req.action === 'getStatus') return { providers: {} };
    if (req.action === 'getProviderModels') return { success: true, models: [] };
    if (req.action === 'newConversation') return { success: true };
    return { success: false, error: 'unknown action' };
}

rest.initRestAPI({
    handleMCPRequest: fakeApp,
    getEnabledProviders: () => state.enabled,
    getFileReferenceEnabled: () => state.fileReading,
});
const server = rest.startRestAPI();
await new Promise((resolve) => (server.listening ? resolve() : server.once('listening', resolve)));

test.after(() => {
    rest.stopRestAPI();
    try { fs.rmSync(dataDir, { recursive: true, force: true }); } catch { }
});

function call(method, urlPath, body, headers = {}) {
    return new Promise((resolve, reject) => {
        const payload = body === undefined ? null : JSON.stringify(body);
        const req = http.request({
            host: '127.0.0.1', port: PORT, path: urlPath, method,
            headers: { 'Content-Type': 'application/json', ...(payload ? { 'Content-Length': Buffer.byteLength(payload) } : {}), ...headers },
        }, (res) => {
            let text = '';
            res.setEncoding('utf8');
            res.on('data', (c) => { text += c; });
            res.on('end', () => {
                let json = null;
                try { json = JSON.parse(text); } catch { }
                resolve({ status: res.statusCode, headers: res.headers, text, json });
            });
        });
        req.on('error', reject);
        if (payload) req.write(payload);
        req.end();
    });
}

const chat = (body, headers) => call('POST', '/v1/chat/completions', body, headers);
const lastSent = () => sent[sent.length - 1];

test('a plain chat goes to the best enabled provider and comes back OpenAI-shaped', async () => {
    const r = await chat({ message: 'hi there' });
    assert.equal(r.status, 200, r.text);
    assert.equal(r.json.object, 'chat.completion');
    assert.equal(r.json.choices[0].message.content, 'echo:claude');
    assert.ok(r.json.usage.prompt_tokens > 0, 'prompt tokens are estimated from the request');
});

test('array content and the first-turn system prompt reach a web chat; later turns send only the new message', async () => {
    await chat({ model: 'claude', messages: [
        { role: 'system', content: 'Answer like a pirate.' },
        { role: 'user', content: [{ type: 'text', text: 'Where is the treasure?' }] },
    ] });
    assert.match(lastSent().message, /\[Instructions\]\nAnswer like a pirate\.[\s\S]*\[Request\]\nWhere is the treasure\?/);

    await chat({ model: 'claude', messages: [
        { role: 'system', content: 'Answer like a pirate.' },
        { role: 'user', content: 'Where is the treasure?' },
        { role: 'assistant', content: 'Arr, buried.' },
        { role: 'user', content: 'Which island?' },
    ] });
    assert.equal(lastSent().message, 'Which island?');
});

test('function defaults: search prefers Perplexity, and falls back to auto when it is off', async () => {
    let r = await chat({ function: 'search', message: 'news today' });
    assert.equal(r.status, 200, r.text);
    assert.equal(lastSent().provider, 'perplexity');

    r = await chat({ function: 'search', model: 'auto', message: 'news today' });
    assert.equal(lastSent().provider, 'perplexity', '"auto" lets Proxima pick the best provider for the task');

    state.enabled = ['claude', 'gemini'];
    try {
        r = await chat({ function: 'search', message: 'news today' });
        assert.equal(r.status, 200, r.text);
        assert.equal(lastSent().provider, 'claude');
    } finally {
        state.enabled = ['claude', 'gemini', 'perplexity'];
    }
});

test('code review accepts the code in "message"', async () => {
    const r = await chat({ function: 'code', action: 'review', message: 'function f(){ return 1 }' });
    assert.equal(r.status, 200, r.text);
    assert.match(lastSent().message, /Review this {2}code[\s\S]*function f\(\)/);
});

test('the built-in crew runs on whatever providers are on', async () => {
    state.enabled = ['gemini'];
    try {
        const r = await chat({ function: 'crew', message: 'plan a trip' });
        assert.equal(r.status, 200, r.text);
        assert.deepEqual(Object.keys(r.json.proxima.pipeline), ['Researcher', 'Writer', 'Reviewer']);
        assert.equal(r.json.choices[0].message.content, 'echo:gemini');
    } finally {
        state.enabled = ['claude', 'gemini', 'perplexity'];
    }
});

test('a debate between two Gemini engines keeps both answers', async () => {
    const r = await chat({ function: 'debate', topic: 'tabs vs spaces', model: ['gemini:pro', 'gemini:flash'] });
    assert.equal(r.status, 200, r.text);
    assert.deepEqual(Object.keys(r.json.perspectives).sort(), ['gemini:flash', 'gemini:pro']);
});

test('multi-model chat keeps one answer per model, even for two engines of one provider', async () => {
    const all = await chat({ model: 'all', message: 'compare' });
    assert.equal(all.status, 200, all.text);
    assert.deepEqual(all.json.choices.map((c) => c.model).sort(), ['claude', 'gemini', 'perplexity']);

    const before = sent.length;
    const pair = await chat({ model: ['gemini:pro', 'gemini:flash'], message: 'compare' });
    assert.equal(pair.status, 200, pair.text);
    assert.deepEqual(pair.json.choices.map((c) => c.model).sort(), ['gemini:flash', 'gemini:pro']);
    assert.deepEqual(sent.slice(before).map((s) => s.gemini).sort(), ['flash', 'pro']);
});

test('gemini streams real chunks as server-sent events', async () => {
    const r = await chat({ model: 'gemini', message: 'stream please', stream: true });
    assert.equal(r.status, 200);
    assert.match(r.headers['content-type'], /text\/event-stream/);
    const pieces = r.text.split('\n\n').filter((l) => l.startsWith('data: {')).map((l) => JSON.parse(l.slice(6)));
    assert.equal(pieces.map((p) => p.choices[0].delta.content || '').join(''), 'Hello');
    assert.ok(r.text.trim().endsWith('data: [DONE]'));
    assert.equal(lastSent().streamed, true);
});

test('an empty answer is an error, not a blank success', async () => {
    const r = await chat({ model: 'claude', message: 'EMPTY' });
    assert.equal(r.status, 500);
    assert.match(r.json.error.message, /empty response/);
});

test('session tool calling lists the real tool names and returns tool_calls', async () => {
    const r = await chat({
        model: 'claude',
        messages: [{ role: 'user', content: 'read a.txt' }],
        tools: [{ type: 'function', function: { name: 'read_file', parameters: { type: 'object' } } }],
    });
    assert.equal(r.status, 200, r.text);
    assert.equal(r.json.choices[0].finish_reason, 'tool_calls');
    assert.equal(r.json.choices[0].message.tool_calls[0].function.name, 'read_file');
    assert.match(lastSent().message, /Allowed tool names: "read_file"/);
    assert.doesNotMatch(lastSent().message, /The ONLY tool is "execute"/);
});

test('a client that hangs up cancels only its own request', async () => {
    const before = cancels.length;
    await new Promise((resolve) => {
        const payload = JSON.stringify({ model: 'perplexity', message: 'HANG' });
        const req = http.request({ host: '127.0.0.1', port: PORT, path: '/v1/chat/completions', method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) } });
        req.on('error', () => resolve());
        req.write(payload);
        req.end();
        const wait = setInterval(() => {
            if (hanging.size > 0) { clearInterval(wait); req.destroy(); setTimeout(resolve, 150); }
        }, 10);
    });
    const mine = sent.filter((s) => s.message === 'HANG').pop();
    const got = cancels.slice(before);
    assert.equal(got.length, 1, 'exactly one cancel');
    assert.equal(got[0].data.requestId, mine.requestId, 'the cancel names this request');
    assert.equal(got[0].provider, 'perplexity');
    assert.equal(hanging.size, 0);
});

test('a finished request sends no cancel', async () => {
    const before = cancels.length;
    await chat({ model: 'claude', message: 'quick' });
    await new Promise((r) => setTimeout(r, 50));
    assert.equal(cancels.length, before);
});

test('a file is refused when file reading is turned off', async () => {
    state.fileReading = false;
    try {
        const r = await chat({ model: 'gemini', message: 'describe', filePath: THIS_FILE });
        assert.equal(r.status, 403);
        assert.match(r.json.error.message, /Reading files is turned off/);
    } finally {
        state.fileReading = true;
    }
    const dir = await chat({ model: 'gemini', message: 'describe', filePath: path.dirname(THIS_FILE) });
    assert.equal(dir.status, 400);
    assert.match(dir.json.error.message, /Not a file/);
});

test('a request for another host name is refused (DNS rebinding guard)', async () => {
    const r = await call('GET', '/v1/models', undefined, { Host: 'evil.example' });
    assert.equal(r.status, 403);
    const ok = await call('GET', '/v1/models', undefined, { Host: `localhost:${PORT}` });
    assert.equal(ok.status, 200);
});

test('"localhost" clients that try IPv6 first (::1) are answered too', async (t) => {
    const r = await new Promise((resolve) => {
        const req = http.request({ host: '::1', family: 6, port: PORT, path: '/v1/stats', method: 'GET', headers: { Host: `localhost:${PORT}` } }, (res) => {
            res.resume();
            res.on('end', () => resolve({ status: res.statusCode }));
        });
        req.on('error', (e) => resolve({ error: e.code }));
        req.end();
    });
    if (r.error === 'EADDRNOTAVAIL' || r.error === 'EAFNOSUPPORT') return t.skip('no IPv6 on this machine');
    assert.equal(r.status, 200, JSON.stringify(r));
});

test('a malformed URL gets 400 instead of crashing the server', async () => {
    const text = await new Promise((resolve, reject) => {
        const sock = net.connect(PORT, '127.0.0.1', () => sock.write(`GET //% HTTP/1.1\r\nHost: localhost:${PORT}\r\nConnection: close\r\n\r\n`));
        let buf = '';
        sock.on('data', (c) => { buf += c; });
        sock.on('end', () => resolve(buf));
        sock.on('error', reject);
    });
    assert.match(text, /^HTTP\/1\.1 400/);
    const after = await call('GET', '/v1/stats');
    assert.equal(after.status, 200, 'server still answers');
});

test('legacy /api/ask/:model resolves engines and answers', async () => {
    const r = await call('POST', '/api/ask/gemini%3Apro', { message: 'hi' });
    assert.equal(r.status, 200, r.text);
    assert.equal(r.json.provider, 'gemini');
    assert.equal(lastSent().gemini, 'pro');
});

test('API key: Bearer and x-api-key both work, public pages stay open', async () => {
    const { key } = rest.generateApiKey();
    try {
        assert.equal((await chat({ message: 'hi' })).status, 401);
        assert.equal((await chat({ message: 'hi' }, { Authorization: 'Bearer sk-wrong' })).status, 401);
        assert.equal((await chat({ message: 'hi' }, { Authorization: `Bearer ${key}` })).status, 200);
        assert.equal((await chat({ message: 'hi' }, { 'x-api-key': key })).status, 200);
        assert.equal((await call('GET', '/v1/models')).status, 200);
        assert.equal((await call('GET', '/api/status')).status, 401);
    } finally {
        rest.revokeApiKey();
    }
});

function wsOpen(url, headers = {}) {
    return new Promise((resolve) => {
        const ws = new WebSocket(url, { headers });
        const inbox = [];
        ws.on('message', (raw) => inbox.push(JSON.parse(raw.toString())));
        ws.on('open', () => resolve({ ws, inbox, status: 101 }));
        ws.on('unexpected-response', (req, res) => resolve({ ws: null, inbox, status: res.statusCode }));
        ws.on('error', () => resolve({ ws: null, inbox, status: 0 }));
    });
}

async function waitFor(inbox, pred, ms = 3000) {
    const end = Date.now() + ms;
    while (Date.now() < end) {
        const hit = inbox.find(pred);
        if (hit) return hit;
        await new Promise((r) => setTimeout(r, 10));
    }
    throw new Error('timed out waiting for a WebSocket message');
}

test('WebSocket: shares the REST model rules and never picks a provider that is off', async () => {
    const { ws, inbox } = await wsOpen(`ws://127.0.0.1:${PORT}/ws`);
    try {
        const hello = await waitFor(inbox, (m) => m.type === 'connected');
        assert.equal(hello.version, require('../../package.json').version);

        ws.send(JSON.stringify({ action: 'ask', id: 'a1', model: 'flash', message: 'hi' }));
        const r1 = await waitFor(inbox, (m) => m.id === 'a1' && m.type !== 'status');
        assert.equal(r1.type, 'response', JSON.stringify(r1));
        assert.equal(lastSent().gemini, 'flash');

        state.enabled = ['claude'];
        ws.send(JSON.stringify({ action: 'ask', id: 'a2', model: 'gemini:pro', message: 'hi' }));
        const r2 = await waitFor(inbox, (m) => m.id === 'a2');
        assert.equal(r2.type, 'error');
        assert.match(r2.error, /not available/);
        state.enabled = ['claude', 'gemini', 'perplexity'];

        ws.send(JSON.stringify({ action: 'ask', id: 'a3', model: 'claude', message: 'EMPTY' }));
        const r3 = await waitFor(inbox, (m) => m.id === 'a3' && m.type !== 'status');
        assert.equal(r3.type, 'error', 'an empty answer is an error');

        ws.send(JSON.stringify({ action: 'ask', id: 'a4', model: 'claude', message: 'hi', thinking_level: 'extreme' }));
        const r4 = await waitFor(inbox, (m) => m.id === 'a4');
        assert.equal(r4.type, 'error');
        assert.match(r4.error, /thinking level/i);

        ws.send(JSON.stringify(['not', 'an', 'object']));
        await waitFor(inbox, (m) => m.type === 'error' && /JSON object/.test(m.error));
    } finally {
        state.enabled = ['claude', 'gemini', 'perplexity'];
        ws.close();
    }
});

test('WebSocket: a closed connection cancels its unfinished request', async () => {
    const { ws } = await wsOpen(`ws://127.0.0.1:${PORT}/ws`);
    const before = cancels.length;
    ws.send(JSON.stringify({ action: 'ask', id: 'h1', model: 'perplexity', message: 'HANG' }));
    const end = Date.now() + 3000;
    while (hanging.size === 0 && Date.now() < end) await new Promise((r) => setTimeout(r, 10));
    ws.terminate();
    const stop = Date.now() + 3000;
    while (cancels.length === before && Date.now() < stop) await new Promise((r) => setTimeout(r, 10));
    const mine = sent.filter((s) => s.message === 'HANG').pop();
    assert.equal(cancels.length - before, 1);
    assert.equal(cancels[cancels.length - 1].data.requestId, mine.requestId);
});

test('WebSocket: API key and Host are checked on upgrade', async () => {
    const { key } = rest.generateApiKey();
    try {
        assert.equal((await wsOpen(`ws://127.0.0.1:${PORT}/ws`)).status, 401);
        assert.equal((await wsOpen(`ws://127.0.0.1:${PORT}/ws`, { Origin: `http://localhost:${PORT}` })).status, 401, 'a same-origin page still needs the key');
        const ok = await wsOpen(`ws://127.0.0.1:${PORT}/ws?api_key=${encodeURIComponent(key)}`);
        assert.equal(ok.status, 101);
        ok.ws.close();
        const bearer = await wsOpen(`ws://127.0.0.1:${PORT}/ws`, { Authorization: `Bearer ${key}` });
        assert.equal(bearer.status, 101);
        bearer.ws.close();
    } finally {
        rest.revokeApiKey();
    }
    assert.equal((await wsOpen(`ws://127.0.0.1:${PORT}/ws`, { Host: 'evil.example' })).status, 403);
});
