import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import vm from 'node:vm';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const { browserIdentity, applyClientHints, chromeBrands, firefoxVersion, brandHeader } = require('../../electron/browser-identity.cjs');
const BrowserManager = require('../../electron/browser-manager.cjs');

// ── Browser identity ────────────────────────────────────────────────────────

test('Windows: the browser details are exactly the ones the app always sent', () => {
    const id = browserIdentity({ platform: 'win32', arch: 'x64', chromeVersion: '130.0.6723.191', now: Date.UTC(2025, 1, 4) });
    assert.equal(id.chromeUserAgent, 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.191 Safari/537.36');
    assert.equal(id.firefoxUserAgent, 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0');
    assert.deepEqual(id.headers.set, {
        'sec-ch-ua': '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-platform': '"Windows"',
        'sec-ch-ua-platform-version': '"15.0.0"',
        'sec-ch-ua-full-version-list': '"Chromium";v="130.0.6723.191", "Google Chrome";v="130.0.6723.191", "Not?A_Brand";v="99.0.0.0"',
        'sec-ch-ua-arch': '"x86"',
        'sec-ch-ua-bitness': '"64"',
        'sec-ch-ua-wow64': '?0',
        'sec-ch-ua-model': '""',
    });
    assert.equal(id.navigatorPlatform, 'Win32');
    assert.deepEqual(id.highEntropy, { platformVersion: '15.0.0', architecture: 'x86', bitness: '64', model: '', wow64: false });
});

test('macOS: every detail names a Mac, none says Windows (#71)', () => {
    const id = browserIdentity({ platform: 'darwin', arch: 'arm64', chromeVersion: '130.0.6723.191' });
    assert.equal(id.chromeUserAgent, 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.191 Safari/537.36');
    assert.match(id.firefoxUserAgent, /^Mozilla\/5\.0 \(Macintosh; Intel Mac OS X 10\.15; rv:\d+\.0\) Gecko\/20100101 Firefox\/\d+\.0$/);
    assert.equal(id.platform, 'macOS');
    assert.equal(id.navigatorPlatform, null, 'the engine already reports MacIntel');
    assert.equal(id.highEntropy, null, 'the engine reports the real macOS version and chip');
    assert.equal(id.headers.set['sec-ch-ua-platform'], '"macOS"');
    assert.equal(id.headers.set['sec-ch-ua-platform-version'], undefined);
    assert.doesNotMatch(JSON.stringify(id), /Windows|Win32|Win64|Direct3D/);
});

test('Linux: every detail names Linux', () => {
    const id = browserIdentity({ platform: 'linux', arch: 'x64', chromeVersion: '130.0.6723.191' });
    assert.equal(id.chromeUserAgent, 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.191 Safari/537.36');
    assert.match(id.firefoxUserAgent, /\(X11; Linux x86_64; rv:\d+\.0\)/);
    assert.equal(id.headers.set['sec-ch-ua-platform'], '"Linux"');
    assert.doesNotMatch(JSON.stringify(id), /Windows|Win32|Win64|Direct3D/);
    assert.match(browserIdentity({ platform: 'linux', arch: 'arm64' }).firefoxUserAgent, /\(X11; Linux aarch64; rv:/);
});

test('macOS requests keep the engine\'s true system details and get the Chrome brand', () => {
    const id = browserIdentity({ platform: 'darwin', arch: 'arm64', chromeVersion: '130.0.6723.191' });
    const asked = applyClientHints({
        Accept: '*/*',
        'sec-ch-ua': '"Chromium";v="130", "Not?A_Brand";v="99"',
        'sec-ch-ua-platform': '"macOS"',
        'sec-ch-ua-platform-version': '"26.4.0"',
        'sec-ch-ua-arch': '"arm"',
        'sec-ch-ua-full-version-list': '"Chromium";v="130.0.6723.191", "Not?A_Brand";v="99.0.0.0"',
    }, id);
    assert.equal(asked['sec-ch-ua'], '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"');
    assert.equal(asked['sec-ch-ua-platform'], '"macOS"');
    assert.equal(asked['sec-ch-ua-platform-version'], '"26.4.0"');
    assert.equal(asked['sec-ch-ua-arch'], '"arm"');
    assert.equal(asked['sec-ch-ua-full-version-list'], '"Chromium";v="130.0.6723.191", "Google Chrome";v="130.0.6723.191", "Not?A_Brand";v="99.0.0.0"');

    const plain = applyClientHints({ Accept: '*/*', 'Sec-CH-UA': '"Chromium";v="130"' }, id);
    assert.equal(plain['sec-ch-ua-full-version-list'], undefined, 'not added when the site did not ask for it');
    assert.equal(plain['sec-ch-ua-platform-version'], undefined);
    assert.equal(plain['Sec-CH-UA'], undefined, 'no second copy in other letter case');
    assert.match(plain['sec-ch-ua'], /Google Chrome/);
});

test('the Chrome brand list matches what real Chrome sends for each version', () => {
    assert.equal(brandHeader(chromeBrands('120.0.6099.109').brands), '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"');
    assert.equal(brandHeader(chromeBrands('122.0.6261.94').brands), '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"');
    assert.equal(brandHeader(chromeBrands('124.0.6367.60').brands), '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"');
    assert.equal(brandHeader(chromeBrands('130.0.6723.191').brands), '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"');
    assert.equal(brandHeader(chromeBrands('131.0.6778.86').brands), '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"');
});

test('the Firefox version keeps up with time, so Claude never calls it out of date (#93)', () => {
    assert.equal(firefoxVersion(Date.UTC(2025, 1, 4)), 135);
    assert.equal(firefoxVersion(Date.UTC(2026, 11, 28)), 159);
    assert.equal(firefoxVersion(Date.UTC(2020, 0, 1)), 135, 'a wrong, early clock still gives a working version');
    assert.ok(firefoxVersion() >= 135);
    // Claude asks for Firefox 125 or later.
    assert.ok(Number(/Firefox\/(\d+)/.exec(browserIdentity().firefoxUserAgent)[1]) >= 125);
});

function runStealth(identity, nativeUad) {
    const script = BrowserManager.prototype.getStealthScript.call({ identity });
    const navigator = { hardwareConcurrency: 8, platform: 'MacIntel', userAgentData: nativeUad };
    const sandbox = { navigator, screen: {}, performance: { now: () => 0 }, console: { log() {} }, Promise, Object, Date };
    sandbox.window = sandbox;
    vm.runInNewContext(script, sandbox);
    return navigator;
}

test('the page script names Windows on Windows and keeps the real Mac details on a Mac', async () => {
    const win = runStealth(browserIdentity({ platform: 'win32', chromeVersion: '130.0.6723.191' }), undefined);
    assert.equal(win.platform, 'Win32');
    assert.equal(win.userAgentData.platform, 'Windows');
    const winValues = await win.userAgentData.getHighEntropyValues(['platformVersion']);
    assert.equal(winValues.platformVersion, '15.0.0');
    assert.equal(winValues.architecture, 'x86');

    const nativeUad = {
        platform: 'macOS',
        getHighEntropyValues: async () => ({ platform: 'macOS', platformVersion: '26.4.0', architecture: 'arm', bitness: '64', model: '', brands: [] }),
    };
    const mac = runStealth(browserIdentity({ platform: 'darwin', arch: 'arm64', chromeVersion: '130.0.6723.191' }), nativeUad);
    assert.equal(mac.platform, 'MacIntel', 'the true platform is left alone');
    assert.equal(mac.userAgentData.platform, 'macOS');
    assert.ok(mac.userAgentData.brands.some((b) => b.brand === 'Google Chrome'));
    const macValues = await mac.userAgentData.getHighEntropyValues(['platformVersion', 'architecture']);
    assert.equal(macValues.platformVersion, '26.4.0');
    assert.equal(macValues.architecture, 'arm');
    assert.ok(macValues.brands.some((b) => b.brand === 'Google Chrome'));
    assert.ok(macValues.fullVersionList.some((b) => b.brand === 'Google Chrome' && b.version === '130.0.6723.191'));
});

// ── Perplexity sign-in check ────────────────────────────────────────────────

async function perplexitySignedIn({ session, type = 'application/json', unreachable = false, buttons = [], input = true }) {
    const document = {
        querySelectorAll: () => buttons.map((text) => ({ innerText: text })),
        querySelector: (sel) => (input && (sel === 'textarea' || sel.includes('contenteditable')) ? {} : null),
    };
    const fetch = async () => {
        if (unreachable) throw new TypeError('Failed to fetch');
        return { ok: true, headers: { get: () => type }, json: async () => session };
    };
    const sandbox = { document, fetch, AbortController, setTimeout, clearTimeout, String, Array };
    return vm.runInNewContext(BrowserManager.PERPLEXITY_LOGIN_CHECK, sandbox);
}

test('Perplexity: signed out shows as signed out, whatever the button says', async () => {
    assert.equal(await perplexitySignedIn({ session: {}, buttons: ['Sign In'] }), false);
    assert.equal(await perplexitySignedIn({ session: {}, buttons: [] }), false, 'the site says nobody is signed in');
    assert.equal(await perplexitySignedIn({ session: null }), false);
    assert.equal(await perplexitySignedIn({ unreachable: true, buttons: ['sign in'] }), false);
    assert.equal(await perplexitySignedIn({ unreachable: true, buttons: ['  Log In  '] }), false);
    assert.equal(await perplexitySignedIn({ session: '<html>', type: 'text/html', buttons: ['Sign up'] }), false);
});

test('Perplexity: signed in shows as signed in', async () => {
    assert.equal(await perplexitySignedIn({ session: { user: { name: 'A', email: 'a@example.com' }, expires: '2027-01-01' } }), true);
    assert.equal(await perplexitySignedIn({ unreachable: true, buttons: ['New Thread', 'Sign in to Spaces'] }), true, 'other text that mentions signing in');
    assert.equal(await perplexitySignedIn({ unreachable: true, input: false }), false, 'a page that has not loaded yet');
});

// ── Address bar ─────────────────────────────────────────────────────────────

test('the open tab reports its own page address', () => {
    const fake = {
        providers: { gemini: { url: 'https://gemini.google.com/app' } },
        getWebContents: () => ({ getURL: () => 'https://gemini.google.com/app/abc123' }),
    };
    const currentUrl = (f) => BrowserManager.prototype.getCurrentUrl.call(f, 'gemini');
    assert.equal(currentUrl(fake), 'https://gemini.google.com/app/abc123');
    assert.equal(currentUrl({ ...fake, getWebContents: () => ({ getURL: () => '' }) }), 'https://gemini.google.com/app', 'home page while the first load starts');
    assert.equal(currentUrl({ ...fake, getWebContents: () => null }), 'https://gemini.google.com/app');
    assert.equal(currentUrl({ ...fake, getWebContents: () => { throw new Error('page closed'); } }), 'https://gemini.google.com/app');

    const page = fs.readFileSync(path.join(ROOT, 'electron', 'index-v2.html'), 'utf8');
    const switchTab = page.slice(page.indexOf('async function switchTab('), page.indexOf('async function updateProviderStatus('));
    assert.match(switchTab, /const shown = await agentHub\.showProvider\(tabName\);[\s\S]*showBrowserUrl\(shown && shown\.url\)/);
    const core = fs.readFileSync(path.join(ROOT, 'electron', 'ipc', 'core.cjs'), 'utf8');
    assert.match(core, /return \{ success: true, provider, url: currentUrl\(\) \}/);
});

test('no leftover debug code writes files from page messages', () => {
    const source = fs.readFileSync(path.join(ROOT, 'electron', 'browser-manager.cjs'), 'utf8');
    assert.doesNotMatch(source, /scratch_payload|writeFileSync/);
});

// ── CLI --model after a provider name ───────────────────────────────────────

test('CLI: a bare --model after a provider name asks that provider\'s model', () => {
    const { modelFor } = require('../../cli/proxima-cli.cjs');
    assert.equal(modelFor('chatgpt', 'thinking'), 'chatgpt:thinking');
    assert.equal(modelFor('gemini', 'pro'), 'gemini:pro');
    assert.equal(modelFor('openai', 'thinking'), 'chatgpt:thinking', 'other names for a provider work too');
    assert.equal(modelFor('chatgpt:thinking', 'instant'), 'chatgpt:instant');
    assert.equal(modelFor('chatgpt', 'claude'), 'claude', 'a provider name still switches provider');
    assert.equal(modelFor('chatgpt', 'chatgpt:instant'), 'chatgpt:instant');
    assert.equal(modelFor('chatgpt', 'all'), 'all');
    assert.equal(modelFor('auto', 'thinking'), 'thinking');
    assert.equal(modelFor('claude', null), 'claude');
    assert.equal(modelFor(undefined, undefined), 'auto');
    // With API keys the gateway names models "provider@model"; Gemini's engines keep ":".
    assert.equal(modelFor('deepseek', 'deepseek-reasoner', 'api'), 'deepseek@deepseek-reasoner');
    assert.equal(modelFor('chatgpt', 'gpt-4o', 'api'), 'chatgpt@gpt-4o');
    assert.equal(modelFor('gemini', 'pro', 'api'), 'gemini:pro');
    assert.equal(modelFor('gemini', 'gemini-2.5-pro', 'api'), 'gemini@gemini-2.5-pro');
});

function runCli(args, port) {
    return new Promise((resolve) => {
        const env = { ...process.env, PROXIMA_REST_PORT: String(port), PROXIMA_API_KEY: 'sk-test-only' };
        delete env.PROXIMA_PORT;
        const child = spawn(process.execPath, [path.join(ROOT, 'cli', 'proxima-cli.cjs'), ...args], { env, stdio: ['ignore', 'pipe', 'pipe'] });
        let out = '';
        child.stdout.on('data', (c) => { out += c; });
        child.stderr.on('data', () => {});
        const timer = setTimeout(() => child.kill(), 20000);
        child.on('close', (code) => { clearTimeout(timer); resolve({ code, out }); });
    });
}

test('CLI end to end: "ask chatgpt ... --model thinking" sends chatgpt:thinking', async () => {
    let keyMode = false;
    const asked = [];
    const server = http.createServer((req, res) => {
        let body = '';
        req.on('data', (c) => { body += c; });
        req.on('end', () => {
            res.setHeader('Content-Type', 'application/json');
            if (req.url === '/v1/byok/enabled') return res.end(JSON.stringify({ enabled: keyMode }));
            if (req.url === '/v1/chat/completions') {
                asked.push(JSON.parse(body).model);
                return res.end(JSON.stringify({ model: 'chatgpt', choices: [{ message: { role: 'assistant', content: 'ok' } }] }));
            }
            res.statusCode = 404;
            res.end('{}');
        });
    });
    await new Promise((r) => server.listen(0, '127.0.0.1', r));
    const { port } = server.address();
    try {
        const first = await runCli(['ask', 'chatgpt', 'hello there', '--model', 'thinking', '--json'], port);
        assert.equal(first.code, 0, first.out);
        keyMode = true;
        await runCli(['ask', 'deepseek', 'hello', '-m', 'deepseek-reasoner', '--json'], port);
        await runCli(['ask', 'claude', 'hello', '--json'], port);
        assert.deepEqual(asked, ['chatgpt:thinking', 'deepseek@deepseek-reasoner', 'claude']);
    } finally {
        await new Promise((r) => server.close(r));
    }
});
