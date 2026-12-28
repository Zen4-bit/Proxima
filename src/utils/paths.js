// Proxima — Filesystem Paths.
// Resolves OS-specific userdata and data directories, ensuring paths exist.

import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import userData from './user-data.cjs';

export function getUserDataDir() {
    return userData.getUserDataDir();
}


export function getDataDir() {
    return path.join(getUserDataDir(), 'data');
}


export function ensureDir(dir) {
    try {
        if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true });
        return true;
    } catch {
        return false;
    }
}


export function dataFile(filename) {
    const dir = getDataDir();
    ensureDir(dir);
    return path.join(dir, filename);
}

export function findBundledResource(relativePath) {
    const here = path.dirname(fileURLToPath(import.meta.url));
    const root = path.resolve(here, '..', '..');
    const candidate = path.join(root, relativePath);
    try {
        if (fs.existsSync(candidate)) return candidate;
    } catch { /* ignore */ }
    return null;
}
