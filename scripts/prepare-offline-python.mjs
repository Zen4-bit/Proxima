#!/usr/bin/env node
// Proxima — Offline Python Bundle.

import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import os from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { spawnSync } from 'node:child_process';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const AGENT_DIR = join(ROOT, 'proxima-agent');
const RELEASES = 'https://api.github.com/repos/astral-sh/python-build-standalone/releases?per_page=8';
const PY_VERSION = (process.env.PROXIMA_OFFLINE_PYTHON || '3.13').trim();

const outArg = process.argv.indexOf('--out');
const OUT = resolve(outArg > 0 && process.argv[outArg + 1] ? process.argv[outArg + 1] : join(ROOT, 'build', 'offline'));
const PY_DIR = join(OUT, 'python');
const WHEEL_DIR = join(OUT, 'wheels');

const say = (m) => console.log(`[offline] ${m}`);

function fail(message) {
    console.error(`[offline] ${message}`);
    process.exit(1);
}

function targetTriple() {
    const arch = { x64: 'x86_64', arm64: 'aarch64' }[process.arch];
    if (!arch) fail(`There is no standalone Python for this processor (${process.arch}).`);
    if (process.platform === 'win32') return `${arch}-pc-windows-msvc`;
    if (process.platform === 'darwin') return `${arch}-apple-darwin`;
    if (process.platform === 'linux') return `${arch}-unknown-linux-gnu`;
    return fail(`There is no standalone Python for this system (${process.platform}).`);
}

// fetch() reports "fetch failed"; the network error is in err.cause.
const reason = (err) => (err && err.cause && (err.cause.code || err.cause.message)) || (err && err.message) || String(err);

class Refused extends Error {}

async function withRetries(what, fn, attempts = 3) {
    let last = null;
    for (let i = 1; i <= attempts; i++) {
        try {
            return await fn();
        } catch (err) {
            if (err instanceof Refused) throw err;
            last = err;
            if (i < attempts) {
                say(`${what} broke off (${reason(err)}); trying again…`);
                await new Promise((r) => setTimeout(r, 3000 * i));
            }
        }
    }
    throw new Error(`${what} failed after ${attempts} tries (${reason(last)}). Check the internet connection and try again.`);
}

function getJson(url) {
    const headers = { 'User-Agent': 'proxima-offline-setup', Accept: 'application/vnd.github+json' };
    if (process.env.GITHUB_TOKEN) headers.Authorization = `Bearer ${process.env.GITHUB_TOKEN}`;
    return withRetries('Asking GitHub for the Python releases', async () => {
        const res = await fetch(url, { headers, signal: AbortSignal.timeout(30000) });
        if (!res.ok) {
            const hint = res.status === 403 ? ' (GitHub\'s limit for requests without a login; set GITHUB_TOKEN and try again)' : '';
            throw new Refused(`GitHub answered ${res.status}${hint}.`);
        }
        return res.json();
    });
}

function download(url, file) {
    return withRetries(`Downloading ${url.split('/').pop()}`, async () => {
        const res = await fetch(url, { headers: { 'User-Agent': 'proxima-offline-setup' }, redirect: 'follow' });
        if (res.status === 404) throw new Refused(`Not found: ${url}`);
        if (!res.ok || !res.body) throw new Error(`the server answered ${res.status}`);
        await pipeline(Readable.fromWeb(res.body), createWriteStream(file));
    });
}

async function sha256(file) {
    const hash = createHash('sha256');
    await pipeline(createReadStream(file), hash);
    return hash.digest('hex');
}

// Newest patch build of PY_VERSION for `triple` (stripped preferred) and its SHA256SUMS.
function pickBuild(releases, triple) {
    const version = PY_VERSION.replace(/\./g, '\\.');
    const wanted = new RegExp(`^cpython-${version}\\.(\\d+)\\+\\d+-${triple}-install_only(_stripped)?\\.tar\\.gz$`);
    for (const release of releases) {
        const builds = (release.assets || [])
            .map((asset) => ({ asset, match: wanted.exec(asset.name) }))
            .filter((b) => b.match)
            .sort((a, b) => (Number(b.match[1]) - Number(a.match[1])) || (Number(!!b.match[2]) - Number(!!a.match[2])));
        const sums = (release.assets || []).find((a) => a.name === 'SHA256SUMS');
        if (builds.length > 0 && sums) return { asset: builds[0].asset, sums, release: release.tag_name };
    }
    return null;
}

function run(command, args, options = {}) {
    const r = spawnSync(command, args, { stdio: 'inherit', windowsHide: true, ...options });
    if (r.error) throw r.error;
    return r.status;
}

function clearFolder(dir) {
    mkdirSync(dir, { recursive: true });
    for (const name of readdirSync(dir)) {
        if (name !== '.gitkeep') rmSync(join(dir, name), { recursive: true, force: true });
    }
}

function venvPython(dir) {
    return process.platform === 'win32' ? join(dir, 'Scripts', 'python.exe') : join(dir, 'bin', 'python');
}

async function main() {
    if (!existsSync(join(AGENT_DIR, 'pyproject.toml'))) fail(`The agent source was not found in ${AGENT_DIR}.`);
    if (!/^3\.\d+$/.test(PY_VERSION) || Number(PY_VERSION.split('.')[1]) < 11) {
        fail(`PROXIMA_OFFLINE_PYTHON must be 3.11 or newer, like 3.13 (got "${PY_VERSION}").`);
    }
    const triple = targetTriple();

    say(`Looking for Python ${PY_VERSION} for ${triple}…`);
    const build = pickBuild(await getJson(RELEASES), triple);
    if (!build) fail(`The recent python-build-standalone releases have no Python ${PY_VERSION} for ${triple}.`);

    const tmp = mkdtempSync(join(os.tmpdir(), 'proxima-offline-'));
    try {
        const archive = join(tmp, build.asset.name);
        const sumsFile = join(tmp, 'SHA256SUMS');
        say(`Downloading ${build.asset.name} (${(build.asset.size / 1024 / 1024).toFixed(1)} MB, release ${build.release})…`);
        await download(build.asset.browser_download_url, archive);
        await download(build.sums.browser_download_url, sumsFile);
        const sums = readFileSync(sumsFile, 'utf8');
        const line = sums.split(/\r?\n/).find((l) => l.trim().endsWith(` ${build.asset.name}`) || l.trim().endsWith(`*${build.asset.name}`));
        const expected = line && line.trim().split(/\s+/)[0].toLowerCase();
        if (!expected) fail('The release does not list a checksum for this Python, so it was not used.');
        if ((await sha256(archive)) !== expected) fail('The downloaded Python does not match its published checksum, so it was not used. Try again.');

        say(`Unpacking into ${PY_DIR}…`);
        clearFolder(PY_DIR);
        if (run('tar', ['-xzf', archive, '-C', PY_DIR]) !== 0) fail('The Python archive could not be unpacked (the "tar" command failed).');
        const python = process.platform === 'win32' ? join(PY_DIR, 'python', 'python.exe') : join(PY_DIR, 'python', 'bin', 'python3');
        if (!existsSync(python)) fail(`The unpacked Python was not where it should be: ${python}`);
        if (run(python, ['-c', 'import sys, ssl, sqlite3; print("Python", sys.version.split()[0], "is ready")']) !== 0) {
            fail('The downloaded Python does not start on this computer.');
        }

        say(`Building the agent's packages as wheels into ${WHEEL_DIR}…`);
        clearFolder(WHEEL_DIR);
        const pip = ['-m', 'pip', '--disable-pip-version-check'];
        if (run(python, [...pip, 'wheel', '--wheel-dir', WHEEL_DIR, AGENT_DIR, 'setuptools>=61', 'wheel']) !== 0) {
            fail('The packages could not be built. Check the internet connection and try again.');
        }
        // The agent wheel ships separately in build/wheels; keep only its dependencies here.
        for (const name of readdirSync(WHEEL_DIR)) {
            if (/^proxima_agent-.*\.whl$/i.test(name)) rmSync(join(WHEEL_DIR, name), { force: true });
        }

        say('Checking that the agent installs from these files alone, with no internet…');
        const venv = join(tmp, 'venv');
        if (run(python, ['-m', 'venv', venv]) !== 0) fail('A test environment could not be created with the downloaded Python.');
        const vpy = venvPython(venv);
        if (run(vpy, [...pip, 'install', '--no-index', '--find-links', WHEEL_DIR, AGENT_DIR]) !== 0) {
            fail('Some packages are missing from the bundle, so an offline install would fail.');
        }
        if (run(vpy, ['-c', 'from proxima_agent.mcp_server.app import build_server; print("Agent loads offline")'], { cwd: tmp }) !== 0) {
            fail('The agent did not load in the offline test environment.');
        }
        const wheels = readdirSync(WHEEL_DIR).filter((n) => n.endsWith('.whl')).length;
        say(`Done: Python ${PY_VERSION} in ${PY_DIR} and ${wheels} wheels in ${WHEEL_DIR}.`);
        say('Build the app on this same system now (npm run build:win / build:mac / build:linux).');
    } finally {
        rmSync(tmp, { recursive: true, force: true });
    }
}

export { pickBuild, targetTriple };

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
    main().catch((err) => fail(reason(err)));
}
