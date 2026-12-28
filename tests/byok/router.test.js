// Proxima — BYOK Dispatch Router Tests.
// Verifies routing to native/extended connectors, history forwarding, unknown provider rejections, and missing key/message validation.

import test from 'node:test';
import assert from 'node:assert';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const router = require('../../electron/api/byok/router.cjs');
const openai = require('../../electron/api/byok/providers/openai.cjs');
const anthropic = require('../../electron/api/byok/providers/anthropic.cjs');
const compatible = require('../../electron/api/byok/providers/openai-compatible.cjs');

// The router reads saved settings; point APPDATA/HOME at a temp folder.
const envVar = process.platform === 'win32' ? 'APPDATA' : 'HOME';
let savedEnv;
let tmpHome;
test.before(() => {
    savedEnv = process.env[envVar];
    tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), 'byok-router-'));
    process.env[envVar] = tmpHome;
});
test.after(() => {
    if (savedEnv === undefined) delete process.env[envVar];
    else process.env[envVar] = savedEnv;
    try { fs.rmSync(tmpHome, { recursive: true, force: true }); } catch { }
});

const originals = new Map();
function stub(mod, impl) {
    if (!originals.has(mod)) originals.set(mod, mod.call);
    mod.call = impl;
}
test.afterEach(() => {
    for (const [mod, orig] of originals) mod.call = orig;
    originals.clear();
});

test('callProvider: routes a core provider to its native connector with provider injected', async () => {
    let captured;
    stub(openai, async (key, msg, opts) => { captured = { key, msg, opts }; return { text: 'hi', toolCalls: null, model: 'chatgpt', responseTimeMs: 5 }; });
    const res = await router.callProvider('chatgpt', 'sk-key', 'hello');
    assert.equal(res.text, 'hi');
    assert.equal(captured.key, 'sk-key');
    assert.equal(captured.msg, 'hello');
    assert.equal(captured.opts.provider, 'chatgpt', 'provider name must be injected for the connector');
});

test('callProvider: routes claude to the anthropic connector', async () => {
    let hit = false;
    stub(anthropic, async () => { hit = true; return { text: 'x', toolCalls: null, model: 'm', responseTimeMs: 1 }; });
    await router.callProvider('claude', 'sk', 'hi');
    assert.ok(hit);
});

test('callProvider: routes custom provider with endpoint to compatible connector', async () => {
    let capturedOpts;
    stub(compatible, async (key, msg, opts) => { capturedOpts = opts; return { text: 'x', toolCalls: null, model: 'm', responseTimeMs: 1 }; });
    await router.callProvider('deepseek', 'sk', 'hi');
    assert.equal(capturedOpts.provider, 'deepseek');
});

test('callProvider: forwards message arrays intact to the connector', async () => {
    let captured;
    stub(openai, async (key, msg) => { captured = msg; return { text: 'x', toolCalls: null, model: 'm', responseTimeMs: 1 }; });
    const history = [{ role: 'user', content: 'a' }, { role: 'assistant', content: 'b' }];
    await router.callProvider('chatgpt', 'sk', history);
    assert.deepEqual(captured, history);
});

test('callProvider: throws a helpful error for an unknown provider with no custom endpoint', async () => {
    await assert.rejects(() => router.callProvider('nonexistent', 'sk', 'hi'), /Unknown provider: "nonexistent"/);
});

test('callProvider: throws when the API key is missing or not a string', async () => {
    await assert.rejects(() => router.callProvider('chatgpt', '', 'hi'), /No API key/);
    await assert.rejects(() => router.callProvider('chatgpt', null, 'hi'), /No API key/);
});

test('callProvider: throws when no message/history is provided', async () => {
    await assert.rejects(() => router.callProvider('chatgpt', 'sk', null), /No message or history/);
    await assert.rejects(() => router.callProvider('chatgpt', 'sk', 123), /No message or history/);
});

test('callProvider: retries other fallback models if the first model fails with 404/503', async () => {
    let attemptedModels = [];
    stub(compatible, async (key, msg, opts) => {
        attemptedModels.push(opts.modelId);
        if (opts.modelId === 'llama-3.3-70b-versatile') {
            const err = new Error('Model retired');
            err.statusCode = 404;
            throw err;
        }
        return { text: 'fallback-success', toolCalls: null, model: opts.modelId, responseTimeMs: 5 };
    });

    const res = await router.callProvider('groq', 'sk-key', 'hello', { modelId: 'auto' });
    assert.equal(res.text, 'fallback-success');
    assert.equal(res.model, 'llama-3.1-8b-instant');
    assert.deepEqual(attemptedModels, ['llama-3.3-70b-versatile', 'llama-3.1-8b-instant']);
});

test('callProvider: does NOT retry fallback models if auth fails (401)', async () => {
    let attemptedModels = [];
    stub(openai, async (key, msg, opts) => {
        attemptedModels.push(opts.modelId);
        const err = new Error('Invalid API key');
        err.statusCode = 401;
        throw err;
    });

    await assert.rejects(
        () => router.callProvider('chatgpt', 'sk-key', 'hello', { modelId: 'auto' }),
        /Invalid API key/
    );
    assert.deepEqual(attemptedModels, ['gpt-4o-mini']);
});

test('callProvider: a timeout is not resent on another model', async () => {
    const attempted = [];
    stub(openai, async (key, msg, opts) => { attempted.push(opts.modelId); throw new Error('Request timed out'); });
    await assert.rejects(() => router.callProvider('chatgpt', 'sk-key', 'hello', { modelId: 'auto' }), /timed out/);
    assert.deepEqual(attempted, ['gpt-4o-mini']);
});

test('callProvider: an overloaded model gets one short retry, then the next model', async () => {
    const attempted = [];
    stub(openai, async (key, msg, opts) => {
        attempted.push(opts.modelId);
        if (opts.modelId === 'gpt-4o-mini') { const e = new Error('Overloaded'); e.statusCode = 503; throw e; }
        return { text: 'ok', toolCalls: null, model: opts.modelId, responseTimeMs: 1 };
    });
    const res = await router.callProvider('chatgpt', 'sk-key', 'hello', { modelId: 'auto', engine: 'overload-test' });
    assert.equal(res.text, 'ok');
    assert.deepEqual(attempted, ['gpt-4o-mini', 'gpt-4o-mini', 'gpt-4o']);
});

test('callProvider: a chosen model is never swapped for another one', async () => {
    const attempted = [];
    stub(openai, async (key, msg, opts) => { attempted.push(opts.modelId); const e = new Error('model not found'); e.statusCode = 404; throw e; });
    await assert.rejects(() => router.callProvider('chatgpt', 'sk-key', 'hello', { modelId: 'gpt-4.1' }), /model not found/);
    assert.deepEqual(attempted, ['gpt-4.1']);
});

test('callProvider: a cancelled request stops before calling the provider', async () => {
    let called = false;
    stub(openai, async () => { called = true; return { text: 'x', toolCalls: null, model: 'm', responseTimeMs: 1 }; });
    const ac = new AbortController();
    ac.abort();
    await assert.rejects(() => router.callProvider('chatgpt', 'sk-key', 'hello', { signal: ac.signal }), /cancelled/);
    assert.equal(called, false);
});
