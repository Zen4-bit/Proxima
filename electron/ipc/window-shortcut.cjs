// Proxima — Show/hide shortcut IPC handlers.

const { ipcMain } = require('electron');

function registerWindowShortcutHandlers({ windowShortcut }) {
    const safely = (handler) => (...args) => {
        try {
            return handler(...args);
        } catch (e) {
            console.error('[Shortcut] Settings request failed:', e && e.stack ? e.stack : e);
            return { success: false, code: 'failed', error: 'Proxima could not change the shortcut. Please try again.' };
        }
    };
    ipcMain.handle('window-shortcut-status', safely(() => windowShortcut.refresh()));
    ipcMain.handle('window-shortcut-set', safely((_e, keys) => windowShortcut.setFromKeys(keys)));
    ipcMain.handle('window-shortcut-clear', safely(() => windowShortcut.clear()));
    ipcMain.handle('window-shortcut-pause', safely(() => windowShortcut.pause()));
    ipcMain.handle('window-shortcut-resume', safely(() => windowShortcut.resume()));
}

module.exports = { registerWindowShortcutHandlers };
