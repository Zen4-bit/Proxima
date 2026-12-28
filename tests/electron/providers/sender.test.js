// Proxima — Provider Send Dispatcher Tests.

import test from 'node:test';
import assert from 'node:assert';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const sender = require('../../../electron/providers/sender.cjs');

const delay = (ms) => new Promise((r) => setTimeout(r, ms));


let sendImpl;
let aborts = 0;
const providerAPI = { sendViaAPI: (...args) => sendImpl(...args), abortAPI: async () => { aborts += 1; } };
const browserManager = { getWebContents: () => ({ id: 'wc' }) };
sender.init({ browserManager, providerAPI });

test('sendMessageToProvider: resolves { response } on a non-empty API response', async () => {
    sendImpl = async () => 'hello world';
    const r = await sender.sendMessageToProvider('claude', 'hi');
    assert.deepEqual(r, { response: 'hello world' });
});

test('sendMessageToProvider: empty response is deterministic — thrown once, NOT retried', async () => {
    let calls = 0;
    sendImpl = async () => { calls += 1; return ''; };
    await assert.rejects(() => sender.sendMessageToProvider('claude', 'hi'), /empty response/i);
    assert.equal(calls, 1, 'empty must not trigger the retry loop');
});

test('sendMessageToProvider: a page that reloaded mid-send is retried up to the bound then fails', async () => {
    let calls = 0;
    sendImpl = async () => { calls += 1; throw new Error('Execution context was destroyed.'); };
    await assert.rejects(() => sender.sendMessageToProvider('claude', 'hi'), /API failed/);
    assert.equal(calls, 2, 'page-reload errors retry exactly MAX_TRANSIENT_RETRIES times');
});

test('sendMessageToProvider: a timeout is NOT resent (the message may already be in the chat)', async () => {
    let calls = 0;
    sendImpl = async () => { calls += 1; throw new Error('network timeout'); };
    await assert.rejects(() => sender.sendMessageToProvider('claude', 'hi'), /API failed: network timeout/);
    assert.equal(calls, 1);
});

test('sendMessageToProvider: a terminal error is NOT retried', async () => {
    let calls = 0;
    sendImpl = async () => { calls += 1; throw new Error('Not logged in to Claude'); };
    await assert.rejects(() => sender.sendMessageToProvider('claude', 'hi'), /Not logged in/);
    assert.equal(calls, 1, 'a deterministic/terminal error must fail fast');
});

test('sendMessageToProvider: an AbortError (360s cap) is NOT resent', async () => {
    let calls = 0;
    sendImpl = async () => { calls += 1; throw new Error('The operation was aborted'); };
    await assert.rejects(() => sender.sendMessageToProvider('claude', 'hi'));
    assert.equal(calls, 1, 'an aborted send may have reached the chat, so it must not be sent again');
});

test('cancelRequest: stops the running request it names and aborts the page call', async () => {
    let release;
    sendImpl = () => new Promise((resolve, reject) => { release = reject; });
    aborts = 0;
    const p = sender.sendMessageToProvider('chatgpt', 'hi', null, null, null, 'req-running');
    await delay(10);
    assert.equal(sender.cancelRequest('req-running'), true);
    assert.equal(aborts, 1, 'the in-page request must be aborted');
    release(new Error('The operation was aborted'));
    await assert.rejects(p, /cancelled by user/);
});

test('cancelRequest: a queued request is skipped and the one ahead of it keeps running', async () => {
    let finishFirst;
    let calls = 0;
    sendImpl = (provider, wc, message) => {
        calls += 1;
        if (message === 'first') return new Promise((resolve) => { finishFirst = resolve; });
        return Promise.resolve('second answer');
    };
    const first = sender.sendMessageToProvider('perplexity', 'first', null, null, null, 'req-a');
    const second = sender.sendMessageToProvider('perplexity', 'second', null, null, null, 'req-b');
    await delay(10);
    assert.equal(sender.cancelRequest('req-b'), false, 'req-b has not started yet');
    finishFirst('first answer');
    assert.deepEqual(await first, { response: 'first answer' });
    await assert.rejects(second, /cancelled by user/);
    assert.equal(calls, 1, 'the cancelled request must never reach the page');
});

test('cancelRequest: a cancel that arrives before the send is honored', async () => {
    let calls = 0;
    sendImpl = async () => { calls += 1; return 'late'; };
    sender.cancelRequest('req-early');
    await assert.rejects(() => sender.sendMessageToProvider('claude', 'hi', null, null, null, 'req-early'), /cancelled by user/);
    assert.equal(calls, 0);
});

test('sendMessageToProvider: sends to the SAME base provider run strictly one-at-a-time', async () => {
    let active = 0;
    let maxActive = 0;
    sendImpl = async () => {
        active += 1;
        maxActive = Math.max(maxActive, active);
        await delay(40);
        active -= 1;
        return 'ok';
    };

    await Promise.all([
        sender.sendMessageToProvider('gemini', 'a'),
        sender.sendMessageToProvider('gemini:flash', 'b'),
    ]);
    assert.equal(maxActive, 1, 'same-tab requests must be serialized to avoid collision');
});

test('sendMessageToProvider: sends to DIFFERENT providers run in parallel', async () => {
    let active = 0;
    let maxActive = 0;
    sendImpl = async () => {
        active += 1;
        maxActive = Math.max(maxActive, active);
        await delay(40);
        active -= 1;
        return 'ok';
    };
    await Promise.all([
        sender.sendMessageToProvider('claude', 'a'),
        sender.sendMessageToProvider('perplexity', 'b'),
    ]);
    assert.equal(maxActive, 2, 'independent providers must not block each other');
});

test('sendMessageToProvider: a failing send does not wedge the queue for the next send', async () => {
    sendImpl = async () => { throw new Error('Not logged in'); };
    await assert.rejects(() => sender.sendMessageToProvider('gemini', 'a'));
    sendImpl = async () => 'recovered';
    const r = await sender.sendMessageToProvider('gemini', 'b');
    assert.deepEqual(r, { response: 'recovered' });
});
