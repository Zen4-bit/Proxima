// Proxima — User Data Folder.

'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');

function _home() {
    return process.env.HOME || os.homedir();
}

function configBaseDir() {
    if (process.platform === 'win32') {
        return process.env.APPDATA || path.join(process.env.USERPROFILE || _home(), 'AppData', 'Roaming');
    }
    if (process.platform === 'darwin') {
        return path.join(_home(), 'Library', 'Application Support');
    }
    return process.env.XDG_CONFIG_HOME || path.join(_home(), '.config');
}

function _candidates(base) {
    return { packaged: path.join(base, 'Proxima'), dev: path.join(base, 'proxima') };
}

/** Proxima's settings folder; when both spellings exist the more recently used one wins. */
function getUserDataDir() {
    if (process.env.PROXIMA_DATA_DIR) return process.env.PROXIMA_DATA_DIR;
    const base = configBaseDir();
    const { packaged, dev } = _candidates(base);
    try {
        if (!fs.existsSync(base)) return dev;
        const entries = fs.readdirSync(base);
        const hasPackaged = entries.includes('Proxima');
        const hasDev = entries.includes('proxima');
        if (hasPackaged && !hasDev) return packaged;
        if (hasDev && !hasPackaged) return dev;
        if (hasPackaged && hasDev) {
            return fs.statSync(packaged).mtimeMs > fs.statSync(dev).mtimeMs ? packaged : dev;
        }
    } catch { /* fall through */ }
    return dev;
}

/** Path of a settings file, preferring the folder that contains it. */
function getUserDataFile(filename) {
    if (process.env.PROXIMA_DATA_DIR) return path.join(process.env.PROXIMA_DATA_DIR, filename);
    const base = configBaseDir();
    const { packaged, dev } = _candidates(base);
    try {
        if (fs.existsSync(base)) {
            const entries = fs.readdirSync(base);
            const hasPackaged = entries.includes('Proxima');
            const hasDev = entries.includes('proxima');
            if (hasPackaged && !hasDev) return path.join(packaged, filename);
            if (hasDev && !hasPackaged) return path.join(dev, filename);
            if (hasPackaged && hasDev) {
                const fileP = path.join(packaged, filename);
                const fileD = path.join(dev, filename);
                const exP = fs.existsSync(fileP);
                const exD = fs.existsSync(fileD);
                if (exP && !exD) return fileP;
                if (exD && !exP) return fileD;
                if (exP && exD) {
                    return fs.statSync(fileP).mtimeMs > fs.statSync(fileD).mtimeMs ? fileP : fileD;
                }
                return fs.statSync(packaged).mtimeMs > fs.statSync(dev).mtimeMs ? fileP : fileD;
            }
        }
    } catch { /* fall through */ }
    return path.join(dev, filename);
}

function getAppUserDataDir() {
    if (process.env.PROXIMA_DATA_DIR) return process.env.PROXIMA_DATA_DIR;
    try {
        const { app } = require('electron');
        if (app && typeof app.getPath === 'function') return app.getPath('userData');
    } catch { /* not inside Electron */ }
    return getUserDataDir();
}

function readJsonFile(file) {
    try {
        return JSON.parse(fs.readFileSync(file, 'utf8'));
    } catch {
        return null;
    }
}

function readSavedApiKey() {
    const data = readJsonFile(getUserDataFile('api-key.json'));
    return data && typeof data.key === 'string' && data.key ? data.key : null;
}

module.exports = {
    configBaseDir,
    getUserDataDir,
    getUserDataFile,
    getAppUserDataDir,
    readJsonFile,
    readSavedApiKey,
};
