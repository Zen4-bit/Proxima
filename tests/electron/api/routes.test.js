// Proxima — REST Route Handler Tests.
// Verifies routing logic, session and BYOK models endpoints, function catalogs, stats, validation errors, and static HTML pages.

import test from 'node:test';
import assert from 'node:assert';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { createRouteHandler } = require('../../../electron/api/routes.cjs');

function makeHandler(over = {}) {
    const calls = { json: [], error: [] };
    const deps = {
        API_PREFIX: '/v1',
        VERSION: '5.5.0',
        MODEL_ALIASES: { gpt: 'chatgpt' },
        sendJSON: (res, code, obj) => calls.json.push({ code, obj }),
        sendError: (res, code, msg, type) => calls.error.push({ code, msg, type }),
        getEnabled: () => ['chatgpt', 'claude'],
        resolveModel: (m) => m,
        resolveModels: () => ({ mode: 'single', providers: ['chatgpt'] }),
        pickBestProvider: () => 'chatgpt',
        extractMessage: (body) => body.message || '',
        queryProvider: async () => ({ text: 'ok', responseTimeMs: 1 }),
        queryMultiple: async () => ({ results: {}, timings: {} }),
        formatChatResponse: (r, p) => ({ provider: p, text: r.text }),
        formatAllResponse: (m) => ({ all: m }),
        sendStreamResponse: () => {},
        sendStreamToolCallResponse: () => {},
        getFormattedStats: () => ({ totalRequests: 0 }),
        handleMCPRequest: () => async () => ({ providers: {} }),
        loadApiKey: () => null,
        getDocsPage: () => '<html>docs</html>',
        getAPIKeyPage: () => '<html>key</html>',
        getCLIDocsPage: () => '<html>cli</html>',
        getWSDocsPage: () => '<html>ws</html>',
        scrapeUrl: async () => ({ markdown: '# x', url: 'u', statusCode: 200, metadata: {} }),
        searchDDG: async () => ({ results: [], totalResults: 0, searchTimeMs: 1 }),
        formatResultsMarkdown: () => 'results',
        buildToolCallingPrompt: () => 'tp',
        parseToolCallResponse: () => ({ isToolCall: false }),
        formatToolCallResponse: () => ({}),
        byok: {
            keys: {
                isEnabled: () => false,
                getKey: () => null,
                getModels: () => [],
                getSelectedModel: () => null,
                getStatus: () => ({}),
                KNOWN_PROVIDERS: ['chatgpt', 'claude', 'gemini', 'perplexity'],
                saveKey: () => {},
                removeKey: () => {},
                setEnabled: () => {},
            },
            models: { DEFAULT_MODELS: {} },
            callProvider: async () => ({ text: 'hi', responseTimeMs: 1 }),
        },
        ...over,
    };
    if (over.byok) deps.byok = { ...deps.byok, ...over.byok };
    return { handle: createRouteHandler(deps), calls };
}

function mockRes() {
    return { headersSent: false, _ended: undefined, writeHead() { this.headersSent = true; }, write() {}, end(v) { this._ended = v; } };
}

test('unknown route returns 404', async () => {
    const { handle, calls } = makeHandler();
    await handle('GET', '/v1/nonexistent', {}, mockRes());
    assert.equal(calls.error[0].code, 404);
    assert.match(calls.error[0].msg, /Not found/);
});

test('GET /v1/models (session mode) lists enabled + disabled + auto', async () => {
    const { handle, calls } = makeHandler();
    await handle('GET', '/v1/models', {}, mockRes());
    const body = calls.json[0].obj;
    assert.equal(body.mode, 'session');
    const ids = body.data.map((m) => m.id);
    assert.ok(ids.includes('chatgpt'));
    assert.ok(ids.includes('auto'));
    // perplexity is not enabled → present but disabled
    const px = body.data.find((m) => m.id === 'perplexity');
    assert.equal(px.status, 'disabled');
});

test('GET /v1/models (BYOK mode) lists per-model entries and mode "api"', async () => {
    const { handle, calls } = makeHandler({
        byok: {
            keys: {
                isEnabled: () => true,
                getModels: (p) => (p === 'chatgpt' ? [{ id: 'chatgpt', enabled: true }] : []),
                getSelectedModel: () => null,
                getStatus: () => ({}),
                KNOWN_PROVIDERS: ['chatgpt', 'claude', 'gemini', 'perplexity'],
            },
            models: { DEFAULT_MODELS: { claude: 'claude' } },
        },
    });
    await handle('GET', '/v1/models', {}, mockRes());
    const body = calls.json[0].obj;
    assert.equal(body.mode, 'api');
    assert.ok(body.data.some((m) => m.id === 'chatgpt' && m.provider === 'chatgpt'));
});

test('GET /v1/functions returns the function catalog', async () => {
    const { handle, calls } = makeHandler();
    await handle('GET', '/v1/functions', {}, mockRes());
    const body = calls.json[0].obj;
    assert.equal(body.object, 'list');
    assert.ok(Array.isArray(body.data));
    assert.ok(body.data.some((f) => f.function === 'scrape'));
});

test('GET /v1/stats returns formatted stats with a timestamp', async () => {
    const { handle, calls } = makeHandler();
    await handle('GET', '/v1/stats', {}, mockRes());
    assert.equal(calls.json[0].obj.totalRequests, 0);
    assert.ok(calls.json[0].obj.timestamp);
});

test('POST /v1/chat/completions with no message → 400', async () => {
    const { handle, calls } = makeHandler();
    await handle('POST', '/v1/chat/completions', {}, mockRes());
    assert.equal(calls.error[0].code, 400);
    assert.match(calls.error[0].msg, /No message provided/);
});

test('POST /v1/chat/completions with a nonexistent filePath → 400', async () => {
    const { handle, calls } = makeHandler();
    await handle('POST', '/v1/chat/completions', { message: 'hi', filePath: '/no/such/file-xyz.png' }, mockRes());
    assert.equal(calls.error[0].code, 400);
    assert.match(calls.error[0].msg, /File not found/);
});

test('function "scrape" without a url → 400', async () => {
    const { handle, calls } = makeHandler();
    await handle('POST', '/v1/chat/completions', { function: 'scrape' }, mockRes());
    assert.equal(calls.error[0].code, 400);
    assert.match(calls.error[0].msg, /url required/);
});

test('function "translate" without a target language → 400', async () => {
    const { handle, calls } = makeHandler();
    await handle('POST', '/v1/chat/completions', { function: 'translate', text: 'hello' }, mockRes());
    assert.equal(calls.error[0].code, 400);
    assert.match(calls.error[0].msg, /"to" field required/);
});

test('POST /v1/conversations/new requires a provider', async () => {
    const { handle, calls } = makeHandler();
    await handle('POST', '/v1/conversations/new', {}, mockRes());
    assert.equal(calls.error[0].code, 400);
    assert.match(calls.error[0].msg, /provider/i);
});

test('GET / serves the docs HTML page', async () => {
    const { handle } = makeHandler();
    const res = mockRes();
    await handle('GET', '/', {}, res);
    assert.equal(res._ended, '<html>docs</html>');
});

test('GET /cli, /ws, /api-key serve their pages', async () => {
    const { handle } = makeHandler();
    const cliRes = mockRes(); await handle('GET', '/cli', {}, cliRes);
    const wsRes = mockRes(); await handle('GET', '/ws', {}, wsRes);
    const keyRes = mockRes(); await handle('GET', '/api-key', {}, keyRes);
    assert.equal(cliRes._ended, '<html>cli</html>');
    assert.equal(wsRes._ended, '<html>ws</html>');
    assert.equal(keyRes._ended, '<html>key</html>');
});

test('POST /v1/byok/keys requires provider and key', async () => {
    const { handle, calls } = makeHandler();
    await handle('POST', '/v1/byok/keys', { provider: 'chatgpt' }, mockRes());
    assert.equal(calls.error[0].code, 400);
});

test('POST /v1/byok/keys saves a valid key', async () => {
    let saved = null;
    const { handle, calls } = makeHandler({
        byok: { keys: { isEnabled: () => false, saveKey: (p, k) => { saved = { p, k }; }, getStatus: () => ({}), KNOWN_PROVIDERS: [] } },
    });
    await handle('POST', '/v1/byok/keys', { provider: 'chatgpt', key: 'sk-x' }, mockRes());
    assert.deepEqual(saved, { p: 'chatgpt', k: 'sk-x' });
    assert.equal(calls.json[0].obj.success, true);
});

test('the removed /v1/brain routes answer 404', async () => {
    const { handle, calls } = makeHandler();
    await handle('GET', '/v1/brain/stats', {}, mockRes());
    await handle('POST', '/v1/brain/recall', { key: 'k', text: 't' }, mockRes());
    assert.deepEqual(calls.error.map((e) => e.code), [404, 404]);
});

test('function "search" with engine "duckduckgo" runs the direct search, not an AI provider', async () => {
    let asked = null;
    let providerCalled = false;
    const { handle, calls } = makeHandler({
        searchDDG: async (q) => { asked = q; return { engine: 'bing', results: [{ title: 't' }], totalResults: 1, searchTimeMs: 3 }; },
        queryProvider: async () => { providerCalled = true; return { text: 'x' }; },
    });
    await handle('POST', '/v1/chat/completions', { function: 'search', engine: 'duckduckgo', message: 'weather' }, mockRes());
    assert.equal(asked, 'weather');
    assert.equal(providerCalled, false);
    assert.equal(calls.json[0].obj.model, 'bing', 'the label names the engine that answered');
    assert.equal(calls.json[0].obj.proxima.engine, 'bing');
});

test('scrape and ddg_search work even when no AI provider is available', async () => {
    const { handle, calls } = makeHandler({
        resolveModels: () => ({ mode: 'error', providers: [], error: 'No providers available' }),
    });
    await handle('POST', '/v1/chat/completions', { function: 'scrape', url: 'https://example.com' }, mockRes());
    assert.equal(calls.error.length, 0, JSON.stringify(calls.error));
    assert.equal(calls.json[0].obj.model, 'scraper');
});

test('queryProvider is called with the options object (engine, thinking level, cancel handles)', async () => {
    let seen = null;
    const { handle } = makeHandler({
        resolveModels: () => ({ mode: 'single', providers: ['gemini'], items: [{ label: 'gemini:pro', provider: 'gemini', gemini: 'pro', chatgpt: null, byokModelId: null }] }),
        queryProvider: async (provider, input, opts) => { seen = { provider, input, opts }; return { text: 'ok', responseTimeMs: 1 }; },
    });
    await handle('POST', '/v1/chat/completions', { model: 'gemini:pro', message: 'hi', thinking_level: 'high', conversation_id: 'c-1' }, mockRes());
    assert.equal(seen.provider, 'gemini');
    assert.equal(seen.input, 'hi');
    assert.equal(seen.opts.gemini, 'pro');
    assert.equal(seen.opts.thinkingLevel, 'high');
    assert.equal(seen.opts.conversationId, 'c-1');
    assert.match(seen.opts.requestId, /^rest-/);
    assert.ok(seen.opts.signal && typeof seen.opts.signal.aborted === 'boolean');
});

test('a message history is passed through whole; queryProvider decides what a web chat gets', async () => {
    let input = null;
    const { handle } = makeHandler({
        extractMessage: (b) => (Array.isArray(b.messages) ? b.messages[b.messages.length - 1].content : b.message),
        queryProvider: async (p, i) => { input = i; return { text: 'ok' }; },
    });
    const messages = [{ role: 'system', content: 's' }, { role: 'user', content: 'u' }];
    await handle('POST', '/v1/chat/completions', { messages }, mockRes());
    assert.deepEqual(input, messages);
});

test('crew: every agent failing is an error, and a later failure keeps the last good answer', async () => {
    let n = 0;
    const failing = makeHandler({
        resolveModels: () => ({ mode: 'single', providers: ['claude'] }),
        queryProvider: async () => { throw new Error('offline'); },
    });
    await failing.handle('POST', '/v1/chat/completions', { function: 'crew', message: 'task' }, mockRes());
    assert.equal(failing.calls.error[0].code, 500);
    assert.match(failing.calls.error[0].msg, /Every crew agent failed/);

    const partial = makeHandler({
        resolveModels: () => ({ mode: 'single', providers: ['claude'] }),
        queryProvider: async () => { n += 1; if (n === 3) throw new Error('offline'); return { text: `draft ${n}`, responseTimeMs: 1 }; },
    });
    await partial.handle('POST', '/v1/chat/completions', { function: 'crew', message: 'task' }, mockRes());
    assert.equal(partial.calls.json[0].obj.choices[0].message.content, 'draft 2');
});

test('debate: "sides" is kept between 2 and 4', async () => {
    const asked = [];
    const { handle, calls } = makeHandler({
        resolveModels: () => ({ mode: 'all', providers: ['claude', 'chatgpt', 'gemini', 'perplexity', 'deepseek'] }),
        queryProvider: async (p) => { asked.push(p); return { text: p, responseTimeMs: 1 }; },
    });
    await handle('POST', '/v1/chat/completions', { function: 'debate', topic: 't', sides: 9 }, mockRes());
    assert.equal(asked.length, 4);
    assert.equal(Object.keys(calls.json[0].obj.perspectives).length, 4);
});

test('POST /v1/byok/keys passes on the plain-text storage warning', async () => {
    const { handle, calls } = makeHandler({
        byok: { keys: { isEnabled: () => false, saveKey: () => ({ encrypted: false, warning: 'stored without encryption' }), getStatus: () => ({}), KNOWN_PROVIDERS: [] } },
    });
    await handle('POST', '/v1/byok/keys', { provider: 'chatgpt', key: 'sk-x' }, mockRes());
    assert.equal(calls.json[0].obj.warning, 'stored without encryption');
});

test('a file path is refused when file reading is off', async () => {
    const { handle, calls } = makeHandler({ fileReadingAllowed: () => false, FILE_READING_OFF: 'Reading files is turned off.' });
    await handle('POST', '/v1/chat/completions', { message: 'hi', filePath: process.execPath }, mockRes());
    assert.equal(calls.error[0].code, 403);
    assert.match(calls.error[0].msg, /turned off/);
});
