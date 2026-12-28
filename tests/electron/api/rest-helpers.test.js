import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'proxima-rest-helpers-'));
process.env.PROXIMA_DATA_DIR = dataDir;
const rest = require('../../../electron/api/rest-api.cjs');

test.after(() => {
    try { fs.rmSync(dataDir, { recursive: true, force: true }); } catch { }
});

test('extractMessage: newest user message, flattening content parts', () => {
    assert.equal(rest.extractMessage({ messages: [
        { role: 'user', content: 'old' },
        { role: 'assistant', content: 'reply' },
        { role: 'user', content: [{ type: 'text', text: 'new' }, { type: 'image_url', image_url: { url: 'x' } }] },
    ] }), 'new\n[image]');
    assert.equal(rest.extractMessage({ prompt: '  spaced  ' }), 'spaced');
    assert.equal(rest.extractMessage({ messages: [{ role: 'system', content: 'only system' }] }), null);
    assert.equal(rest.extractMessage({}), null);
});

test('buildSessionPrompt: instructions go with the first turn only', () => {
    const first = rest.buildSessionPrompt({ messages: [
        { role: 'system', content: 'Be brief.' },
        { role: 'developer', content: [{ type: 'text', text: 'Use English.' }] },
        { role: 'user', content: 'hi' },
    ] }, 'hi');
    assert.equal(first, '[Instructions]\nBe brief.\n\nUse English.\n\n[Request]\nhi');

    const later = rest.buildSessionPrompt({ messages: [
        { role: 'system', content: 'Be brief.' },
        { role: 'user', content: 'hi' },
        { role: 'assistant', content: 'hello' },
        { role: 'user', content: 'more' },
    ] }, 'more');
    assert.equal(later, 'more');
    assert.equal(rest.buildSessionPrompt({ message: 'plain' }, 'plain'), 'plain');
});

test('isAllowedHost: loopback names pass, other names need PROXIMA_ALLOWED_HOSTS', () => {
    const req = (host) => ({ headers: host === undefined ? {} : { host } });
    for (const h of ['localhost:3210', '127.0.0.1:3210', '[::1]:3210', 'LOCALHOST', undefined]) {
        assert.equal(rest.isAllowedHost(req(h)), true, String(h));
    }
    assert.equal(rest.isAllowedHost(req('evil.example:3210')), false);
    assert.equal(rest.isAllowedHost(req('localhost.evil.example')), false);
    const prev = process.env.PROXIMA_ALLOWED_HOSTS;
    process.env.PROXIMA_ALLOWED_HOSTS = 'mybox.lan, other.lan';
    try {
        assert.equal(rest.isAllowedHost(req('mybox.lan:3210')), true);
    } finally {
        if (prev === undefined) delete process.env.PROXIMA_ALLOWED_HOSTS; else process.env.PROXIMA_ALLOWED_HOSTS = prev;
    }
});

test('isWsAuthorized: needs the key once one exists, from header or ?api_key=, never from Origin', () => {
    const url = (q = '') => new URL(`http://localhost:3210/ws${q}`);
    assert.equal(rest.isWsAuthorized({ headers: {} }, url()), true, 'open while no key is set');
    const { key } = rest.generateApiKey();
    try {
        assert.equal(rest.isWsAuthorized({ headers: { origin: 'http://localhost:3210' } }, url()), false);
        assert.equal(rest.isWsAuthorized({ headers: {} }, url(`?api_key=${key}`)), true);
        assert.equal(rest.isWsAuthorized({ headers: { authorization: `Bearer ${key}` } }, url()), true);
        assert.equal(rest.isWsAuthorized({ headers: { 'x-api-key': key } }, url()), true);
        assert.equal(rest.isWsAuthorized({ headers: {} }, url('?api_key=wrong')), false);
    } finally {
        rest.revokeApiKey();
    }
});
