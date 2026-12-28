import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import path from 'node:path';
import vm from 'node:vm';
import { EventEmitter } from 'node:events';
import { createRequire } from 'node:module';
import { ReadableStream } from 'node:stream/web';

const require = createRequire(import.meta.url);
const delay = (ms) => new Promise((r) => setTimeout(r, ms));

// ── Site permissions ────────────────────────────────────────────────────────

test('site permissions: AI sites keep everything, other pages only harmless ones, no prompts', () => {
    const { allowSitePermission } = require('../../electron/site-permissions.cjs');
    assert.equal(allowSitePermission('media', 'https://chatgpt.com'), true);
    assert.equal(allowSitePermission('media', 'https://gemini.google.com'), true);
    assert.equal(allowSitePermission('notifications', 'https://claude.ai'), true);
    assert.equal(allowSitePermission('media', 'https://evil.example'), false);
    assert.equal(allowSitePermission('geolocation', 'https://ads.example'), false);
    assert.equal(allowSitePermission('media', 'http://chatgpt.com'), false, 'plain http is not the real site');
    assert.equal(allowSitePermission('media', 'https://chatgpt.com.evil.example'), false);
    assert.equal(allowSitePermission('clipboard-sanitized-write', 'https://any.example'), true);
    assert.equal(allowSitePermission('fullscreen', 'https://video.example'), true);
    assert.equal(allowSitePermission('media', 'file:///app/index.html', { appPage: true }), true);
});

test('sign-in popups: only real sign-in services, not any link with /login in it', () => {
    const { isSignInUrl } = require('../../electron/browser-manager.cjs');
    assert.equal(isSignInUrl('https://accounts.google.com/o/oauth2/auth?x=1', 'chatgpt.com'), true);
    assert.equal(isSignInUrl('https://auth.openai.com/authorize', 'chatgpt.com'), true);
    assert.equal(isSignInUrl('https://github.com/login/oauth/authorize', 'claude.ai'), true);
    assert.equal(isSignInUrl('https://chatgpt.com/auth/login', 'chatgpt.com'), true);
    assert.equal(isSignInUrl('https://github.com/user/repo', 'chatgpt.com'), false, 'a GitHub link is just a link');
    assert.equal(isSignInUrl('https://example.com/login', 'chatgpt.com'), false, 'another site\'s login page');
    assert.equal(isSignInUrl('http://accounts.google.com/', 'gemini.google.com'), false);
});

// ── Sender queue and cancel ─────────────────────────────────────────────────

const sender = require('../../electron/providers/sender.cjs');
let sendImpl;
let aborts = [];
sender.init({
    browserManager: { getWebContents: () => ({ id: 'wc' }) },
    providerAPI: { sendViaAPI: (...a) => sendImpl(...a), abortAPI: async (p) => { aborts.push(p); } },
});

test('cancel by provider stops the running send but the next one waits until it really ended', async () => {
    let release;
    let active = 0;
    let maxActive = 0;
    sendImpl = (provider, wc, message) => {
        active += 1;
        maxActive = Math.max(maxActive, active);
        if (message === 'first') {
            return new Promise((resolve, reject) => { release = () => { active -= 1; reject(new Error('aborted')); }; });
        }
        return delay(10).then(() => { active -= 1; return 'second answer'; });
    };
    aborts = [];
    const first = sender.sendMessageToProvider('claude', 'first');
    await delay(10);
    sender.cancelProvider('claude');
    assert.deepEqual(aborts, ['claude'], 'the page request is stopped');
    const second = sender.sendMessageToProvider('claude', 'second');
    await delay(30);
    assert.equal(maxActive, 1, 'the new send does not run beside the stopping one');
    release();
    await assert.rejects(first, /cancelled by user/);
    assert.deepEqual(await second, { response: 'second answer' });
});

test('cancel with no provider stops every provider and drops what is waiting', async () => {
    const releases = [];
    let calls = 0;
    sendImpl = () => { calls += 1; return new Promise((_, reject) => releases.push(() => reject(new Error('aborted')))); };
    aborts = [];
    const a = sender.sendMessageToProvider('chatgpt', 'a');
    const b = sender.sendMessageToProvider('gemini', 'b');
    const waiting = sender.sendMessageToProvider('chatgpt', 'c');
    await delay(10);
    sender.cancelProvider(null);
    releases.forEach((r) => r());
    await assert.rejects(a, /cancelled/);
    await assert.rejects(b, /cancelled/);
    await assert.rejects(waiting, /cancelled/);
    assert.equal(calls, 2, 'the waiting message never reached the page');
    assert.deepEqual(aborts.sort(), ['chatgpt', 'gemini']);
});

test('a stopped send that still returns its partial answer is reported as cancelled', async () => {
    let finish;
    sendImpl = () => new Promise((resolve) => { finish = resolve; });
    const p = sender.sendMessageToProvider('perplexity', 'hi', null, null, null, 'req-partial');
    await delay(10);
    assert.equal(sender.cancelRequest('req-partial'), true);
    finish('half an answ');
    await assert.rejects(p, /cancelled by user/);
});

test('an upload step runs inside the queue turn, and its failure means no send at all', async () => {
    const order = [];
    sendImpl = async (provider, wc, message, attachments) => { order.push(`send:${attachments && attachments.imageToken}`); return 'ok'; };
    const r = await sender.sendMessageToProvider('claude', 'with file', null, null, null, null,
        async () => { order.push('upload'); return { imageToken: 'file-1' }; });
    assert.deepEqual(r, { response: 'ok' });
    assert.deepEqual(order, ['upload', 'send:file-1']);
    order.length = 0;
    await assert.rejects(sender.sendMessageToProvider('claude', 'x', null, null, null, null,
        async () => { throw new Error('upload failed'); }), /upload failed/);
    assert.deepEqual(order, [], 'nothing was sent without the file');
});

// ── Page that reloads or hangs ──────────────────────────────────────────────

test('waiting for an answer ends when the page reloads, crashes or stops answering', async () => {
    const { _guardPage } = require('../../electron/providers/api.cjs');
    const wc = new EventEmitter();
    wc.isDestroyed = () => false;
    wc.executeJavaScript = async () => { };
    const reload = _guardPage(wc, new Promise(() => { }), 'gemini');
    wc.emit('did-start-navigation', { isSameDocument: false, isMainFrame: true });
    await assert.rejects(reload, /reloaded while the answer was being written/);

    const inPage = _guardPage(wc, delay(30).then(() => 'answer'), 'gemini');
    wc.emit('did-start-navigation', { isSameDocument: true, isMainFrame: true });
    assert.equal(await inPage, 'answer', 'a new chat getting its address is not a reload');

    const crash = _guardPage(wc, new Promise(() => { }), 'claude');
    wc.emit('render-process-gone', {}, { reason: 'crashed' });
    await assert.rejects(crash, /stopped \(crashed\)/);

    const hung = _guardPage(wc, new Promise(() => { }), 'claude', 50);
    await assert.rejects(hung, /timed out/);
    assert.equal(wc.listenerCount('render-process-gone'), 0, 'listeners are removed afterwards');
});

// ── Engines: cut-off answers and stop ───────────────────────────────────────

function sseStream(lines, { close = true } = {}) {
    const encoder = new TextEncoder();
    let i = 0;
    return new ReadableStream({
        pull(controller) {
            if (i < lines.length) controller.enqueue(encoder.encode(lines[i++] + '\n\n'));
            else if (close) controller.close();
        },
    });
}

function response(body, status = 200, headers = {}) {
    const isStream = body && typeof body.getReader === 'function';
    return {
        ok: status >= 200 && status < 300,
        status,
        headers: { get: (h) => headers[h.toLowerCase()] || (isStream ? 'text/event-stream' : 'application/json') },
        text: async () => (typeof body === 'string' ? body : ''),
        json: async () => (typeof body === 'string' ? JSON.parse(body) : {}),
        clone() { return this; },
        body: isStream ? body : sseStream([]),
    };
}

function loadEngine(file, globalName, fetchImpl) {
    const storage = {};
    const sandbox = {
        window: { crypto: globalThis.crypto },
        crypto: globalThis.crypto,
        AbortController, ReadableStream, TextEncoder, TextDecoder, URLSearchParams, Intl,
        document: { cookie: 'oai-did=device-1', documentElement: { innerHTML: '' } },
        navigator: { hardwareConcurrency: 8, userAgent: 'Test', language: 'en-US', languages: ['en-US'] },
        screen: { width: 1920, height: 1080 },
        performance: { now: () => Date.now() },
        localStorage: { getItem: (k) => storage[k] || null, setItem: (k, v) => { storage[k] = String(v); }, removeItem: (k) => { delete storage[k]; } },
        console: { log: () => { }, error: () => { }, warn: () => { } },
        setTimeout, clearTimeout, Date, Math, JSON, Array, Uint8Array, Int32Array, Object, Error, Promise,
        btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
        atob: (s) => Buffer.from(s, 'base64').toString('binary'),
        fetch: fetchImpl,
    };
    sandbox.window.localStorage = sandbox.localStorage;
    vm.createContext(sandbox);
    vm.runInContext(fs.readFileSync(path.join(process.cwd(), 'electron/providers/engines', file), 'utf8'), sandbox);
    return sandbox.window[globalName];
}

function claudeFetch(completionBody) {
    return async (url, opts) => {
        if (url === '/api/organizations') return response(JSON.stringify([{ uuid: 'org-1' }]));
        if (url.endsWith('/chat_conversations')) return response(JSON.stringify({ uuid: 'conv-1' }));
        if (url.endsWith('/completion')) return typeof completionBody === 'function' ? completionBody(opts) : response(completionBody);
        return response('not found', 404);
    };
}

test('Claude: an answer counts only when Claude says it is complete', async () => {
    const delta = (t) => 'data: ' + JSON.stringify({ type: 'content_block_delta', delta: { type: 'text_delta', text: t } });
    const done = await loadEngine('claude-engine.js', '__proximaClaude',
        claudeFetch(sseStream([delta('Hello '), delta('there'), 'data: ' + JSON.stringify({ type: 'message_stop' })]))).send('hi');
    assert.equal(done, 'Hello there');

    const cut = loadEngine('claude-engine.js', '__proximaClaude', claudeFetch(sseStream([delta('Half an')])));
    await assert.rejects(cut.send('hi'), /stopped before finishing/);

    const failed = loadEngine('claude-engine.js', '__proximaClaude', claudeFetch(sseStream([
        delta('Partial'), 'data: ' + JSON.stringify({ type: 'error', error: { type: 'overloaded_error', message: 'Overloaded' } }),
    ])));
    await assert.rejects(failed.send('hi'), /busy|Overloaded/);
});

test('Claude and Perplexity can be stopped while answering', async () => {
    const hanging = (opts) => new Promise((resolve, reject) => {
        opts.signal.addEventListener('abort', () => { const e = new Error('aborted'); e.name = 'AbortError'; reject(e); });
    });
    const claude = loadEngine('claude-engine.js', '__proximaClaude', claudeFetch(hanging));
    const p = claude.send('hi');
    await delay(20);
    assert.equal(claude.abort(), true);
    await assert.rejects(p, /cancelled by user/);

    const pplx = loadEngine('perplexity-engine.js', '__proximaPerplexity', async (url, opts) => hanging(opts));
    const q = pplx.send('hi');
    await delay(20);
    assert.equal(pplx.abort(), true);
    await assert.rejects(q, /cancelled by user/);
});

function chatgptFetch(conversation) {
    const calls = [];
    const f = async (url, opts) => {
        calls.push(url);
        if (url === '/api/auth/session') return response(JSON.stringify({ accessToken: 'tok' }));
        if (url.includes('chat-requirements')) return response(JSON.stringify({ token: 'req', proofofwork: { required: false } }));
        if (url === '/backend-api/models') return response(JSON.stringify({ models: [{ slug: 'gpt-6' }, { slug: 'gpt-6-mini' }], categories: [] }));
        if (url === '/backend-api/conversation/init') return response(JSON.stringify({ default_model_slug: 'gpt-6' }));
        if (url === '/backend-api/f/conversation') return conversation(opts);
        return response('not found', 404);
    };
    f.calls = calls;
    return f;
}

test('ChatGPT: a request lost in transit is not sent again to the other address', async () => {
    const f = chatgptFetch(async () => { throw new TypeError('Failed to fetch'); });
    const engine = loadEngine('chatgpt-engine.js', '__proximaChatGPT', f);
    await assert.rejects(engine.send('hello', 'auto', null, 'default'), /Failed to fetch/);
    assert.equal(f.calls.filter((u) => u === '/backend-api/conversation').length, 0, 'no second copy of the message');
});

test('ChatGPT: a stream that stops before the end is an error, a finished one is the answer', async () => {
    const msg = (status, endTurn) => 'data: ' + JSON.stringify({ message: { id: 'm1', author: { role: 'assistant' }, content: { parts: ['Answer text'] }, status, end_turn: endTurn } });
    const cut = loadEngine('chatgpt-engine.js', '__proximaChatGPT', chatgptFetch(async () => response(sseStream([msg('in_progress', null)]))));
    await assert.rejects(cut.send('hello', 'auto', null, 'default'), /stopped before finishing/);
    const ok = loadEngine('chatgpt-engine.js', '__proximaChatGPT', chatgptFetch(async () => response(sseStream([msg('finished_successfully', true), 'data: [DONE]']))));
    assert.equal(await ok.send('hello', 'auto', null, 'default'), 'Answer text');
});

test('New conversation resets only the caller\'s chat', async () => {
    const engine = loadEngine('claude-engine.js', '__proximaClaude', claudeFetch(sseStream([
        'data: ' + JSON.stringify({ type: 'content_block_delta', delta: { type: 'text_delta', text: 'x' } }),
        'data: ' + JSON.stringify({ type: 'message_stop' }),
    ])));
    await engine.send('hi', 'auto', null, 'caller-A');
    engine.newConversation('caller-B');
    let created = 0;
    const engine2 = loadEngine('claude-engine.js', '__proximaClaude', async (url, opts) => {
        if (url.endsWith('/chat_conversations')) created += 1;
        return claudeFetch(sseStream([
            'data: ' + JSON.stringify({ type: 'content_block_delta', delta: { type: 'text_delta', text: 'y' } }),
            'data: ' + JSON.stringify({ type: 'message_stop' }),
        ]))(url, opts);
    });
    await engine2.send('one', 'auto', null, 'A');
    engine2.newConversation('B');
    await engine2.send('two', 'auto', null, 'A');
    assert.equal(created, 1, 'A kept its conversation after B started over');
});

// ── Tool calls from web chats ───────────────────────────────────────────────

test('tool calls: only the reply itself, and only tools the client declared', () => {
    const { parseToolCallResponse } = require('../../electron/api/tool-calling.cjs');
    const call = '{"tool_calls":[{"function":{"name":"read_file","arguments":{"path":"a.txt"}}}]}';
    assert.equal(parseToolCallResponse(call, ['read_file']).isToolCall, true);
    assert.equal(parseToolCallResponse('Sure:\n```json\n' + call + '\n```', ['read_file']).isToolCall, true);
    assert.equal(parseToolCallResponse(call, ['write_file']).isToolCall, false, 'an undeclared tool is not called');
    const explanation = 'To use the API you send a JSON object. '.repeat(8) + `For example ${call} would read a file. ` + 'The answer comes back as text. '.repeat(8);
    const r = parseToolCallResponse(explanation, ['read_file']);
    assert.equal(r.isToolCall, false, 'an example inside an explanation is not a call');
    assert.equal(r.text, explanation);
});

// ── Secrets ────────────────────────────────────────────────────────────────

test('secrets: config styles the old rules missed are hidden; code stays readable', async () => {
    const { redactSecrets } = await import('../../src/utils/secrets.js');
    for (const input of ['POSTGRES_PASSWORD: x', 'db_password=hunter2', 'DB_PASS=s3cr3t!', 'MYSQL_PWD=abc123',
        '{"dbPassword": "x"}', 'Server=.;User Id=sa;Password=Secr3t!;', 'api_key=sk-short123',
        'see https://x.io/v1?api_key=abcdef&q=1']) {
        assert.equal(redactSecrets(input).count, 1, input);
    }
    for (const code of ['DB_PASSWORD = os.environ["DB_PASSWORD"]', 'db_password = get_password()',
        'password = config.db.password', '  password: ${DB_PASSWORD}', 'MAX_TOKENS=4096', 'const tokenCount = estimateTokens(text);']) {
        assert.equal(redactSecrets(code).count, 0, code);
    }
});

// ── HTTP details ────────────────────────────────────────────────────────────

test('a request offering another protocol (Upgrade: h2c) gets a normal HTTP answer', async () => {
    const { initWebSocket, closeWebSocket } = require('../../electron/api/ws-server.cjs');
    const server = http.createServer((req, res) => {
        let body = '';
        req.on('data', (d) => { body += d; });
        req.on('end', () => res.end(`${req.method} ${req.url} ${body}`));
    });
    initWebSocket(server, async () => ({}), () => [], {}, {});
    await new Promise((r) => server.listen(0, '127.0.0.1', r));
    const port = server.address().port;
    const raw = await new Promise((resolve) => {
        const s = net.connect(port, '127.0.0.1', () => s.write('POST /v1/x HTTP/1.1\r\nHost: localhost\r\nConnection: Upgrade, HTTP2-Settings\r\nUpgrade: h2c\r\nHTTP2-Settings: AAMAAABk\r\nContent-Length: 5\r\n\r\nhello'));
        let out = '';
        s.on('data', (d) => { out += d; if (out.includes('hello')) { s.destroy(); resolve(out); } });
        setTimeout(() => { s.destroy(); resolve(out); }, 3000);
    });
    try { closeWebSocket(); } catch { }
    server.close();
    assert.match(raw, /^HTTP\/1\.1 200/);
    assert.match(raw, /POST \/v1\/x hello/);
});

test('streamed answers never split an emoji in two', () => {
    const { sendStreamResponse } = require('../../electron/api/rest-api.cjs');
    const chunks = [];
    const res = { writeHead() { }, write(s) { chunks.push(s); }, end() { }, destroyed: false, writableEnded: false };
    const text = 'a'.repeat(19) + '😀' + 'b'.repeat(25) + '🎉';
    sendStreamResponse(res, text, 'claude');
    const pieces = chunks.filter((c) => c.includes('"content"')).map((c) => JSON.parse(c.slice(6)).choices[0].delta.content);
    assert.equal(pieces.join(''), text);
    for (const p of pieces) assert.equal(p, Buffer.from(p, 'utf8').toString('utf8'), 'each piece is valid text');
    assert.ok(pieces.every((p) => !/[\uD800-\uDBFF]$/.test(p)));
});

test('Gemini (API key): results of several tool calls go back in one turn', () => {
    const { _convertMessagesToGemini } = require('../../electron/api/byok/providers/google.cjs');
    const contents = _convertMessagesToGemini([
        { role: 'user', content: 'weather in A and B?' },
        { role: 'assistant', tool_calls: [{ id: 'c1', function: { name: 'weather', arguments: '{"city":"A"}' } }, { id: 'c2', function: { name: 'weather', arguments: '{"city":"B"}' } }] },
        { role: 'tool', tool_call_id: 'c1', content: 'sunny' },
        { role: 'tool', tool_call_id: 'c2', content: 'rain' },
    ]);
    assert.equal(contents.length, 3);
    assert.equal(contents[2].parts.length, 2);
    assert.deepEqual(contents[2].parts.map((p) => p.functionResponse.response.output), ['sunny', 'rain']);
    assert.equal(JSON.stringify(contents).includes('_toolResults'), false);
});

// ── Agent loops ─────────────────────────────────────────────────────────────

test('review approval: "NOT APPROVED" does not count as approved', async () => {
    const { isApprovedReview } = await import('../../src/agentic/run-loop.js');
    assert.equal(isApprovedReview('SCORE: 10/10\nAPPROVED'), true);
    assert.equal(isApprovedReview('**Approved**'), true);
    assert.equal(isApprovedReview('SCORE: 4/10\nNOT APPROVED: missing tests'), false);
    assert.equal(isApprovedReview('This cannot be approved yet.'), false);
    assert.equal(isApprovedReview('Status: unapproved'), false);
    assert.equal(isApprovedReview('SCORE: 6/10\nISSUES:\n- slow'), false);
});

test('a workflow cut short by its limit says it stopped, not completed', async () => {
    const { WorkflowEngine, WORKFLOW_STATUS } = await import('../../src/agentic/workflow-engine.js');
    const engine = new WorkflowEngine({});
    const big = 'x'.repeat(500000);
    const result = await engine.execute({
        name: 't', input: 'go',
        steps: [{ task: 'one' }, { task: 'two' }, { task: 'three' }],
        chatFn: async () => big,
        enabledProviders: new Set(['claude']),
    });
    assert.equal(WORKFLOW_STATUS.STOPPED, 'stopped');
    assert.equal(result.status, 'stopped', JSON.stringify(result).slice(0, 300));
});

// ── MCP client ─────────────────────────────────────────────────────────────

test('MCP bridge: a timed-out request is cancelled in the app', async () => {
    const prev = process.env.AGENT_HUB_IDLE_TIMEOUT_MS;
    process.env.AGENT_HUB_IDLE_TIMEOUT_MS = '60';
    const { AgentHubClient } = await import('../../src/mcp/ipc-bridge.js').then((m) => ({ AgentHubClient: m.AgentHubClient || m.IPCClient || Object.values(m).find((v) => typeof v === 'function' && /class/.test(String(v)) && v.prototype && v.prototype.send) }));
    const written = [];
    const client = new AgentHubClient();
    client.connected = true;
    client.socket = { destroyed: false, write: (s) => { written.push(JSON.parse(s)); return true; }, destroy() { } };
    try {
        await assert.rejects(client.send('sendMessage', 'claude', { message: 'hi' }), /timed out/);
    } finally {
        if (prev === undefined) delete process.env.AGENT_HUB_IDLE_TIMEOUT_MS; else process.env.AGENT_HUB_IDLE_TIMEOUT_MS = prev;
    }
    const cancel = written.find((m) => m.action === 'cancel');
    assert.ok(cancel, 'a cancel was sent');
    assert.equal(cancel.data.ipcRequestId, written[0].requestId);
});
