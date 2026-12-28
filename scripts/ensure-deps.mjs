#!/usr/bin/env node
// Proxima — Auto-installs Node dependencies if missing.

import { existsSync, readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const NM = join(ROOT, 'node_modules');

function depsLookInstalled() {
    if (!existsSync(NM)) return false;
    if (!existsSync(join(NM, 'electron'))) return false;
    // Spot-check dependencies.
    try {
        const pkg = JSON.parse(readFileSync(join(ROOT, 'package.json'), 'utf8'));
        const declared = Object.keys(pkg.dependencies || {});
        for (const name of declared) {
            if (!existsSync(join(NM, ...name.split('/')))) return false;
        }
    } catch { }
    return true;
}

// node_modules/electron can exist without its binary after an interrupted download.
function electronReady() {
    if (process.env.ELECTRON_OVERRIDE_DIST_PATH || process.env.ELECTRON_SKIP_BINARY_DOWNLOAD) return true;
    try {
        const exe = readFileSync(join(NM, 'electron', 'path.txt'), 'utf8').trim();
        return exe.length > 0 && existsSync(join(NM, 'electron', 'dist', exe));
    } catch {
        return false;
    }
}

function repairElectron() {
    if (electronReady()) return true;
    const installer = join(NM, 'electron', 'install.js');
    if (!existsSync(installer)) return false;
    console.log('[proxima] Electron app files are missing — downloading them (one-time)…');
    const r = spawnSync(process.execPath, [installer], { cwd: join(NM, 'electron'), stdio: 'inherit' });
    return r.status === 0 && electronReady();
}

function electronFailed() {
    console.error('[proxima] Electron could not be downloaded. Check your internet connection (or set ELECTRON_MIRROR to a download mirror), then run:  npm install');
    process.exit(1);
}

if (depsLookInstalled()) {
    if (!repairElectron()) electronFailed();
    process.exit(0);
}

console.log('[proxima] Node dependencies missing or incomplete — installing (one-time)…');

const npmExec = process.env.npm_execpath;
let cmd, args, opts = { cwd: ROOT, stdio: 'inherit' };
if (npmExec) {
    cmd = process.execPath;
    args = [npmExec, 'install'];
} else {
    cmd = process.platform === 'win32' ? 'npm.cmd' : 'npm';
    args = ['install'];
    opts.shell = true;
}

const r = spawnSync(cmd, args, opts);
if (r.status !== 0) {
    console.error('[proxima] Automatic "npm install" failed. Please run it manually:  npm install');
    process.exit(r.status || 1);
}
if (!repairElectron()) electronFailed();
console.log('[proxima] Dependencies ready. Starting…');
