// Proxima — Remote Agent IPC Handlers.

const { ipcMain } = require('electron');

function registerRemoteAgentHandlers({ remoteAgent }) {
    ipcMain.handle('remote-agent-status', () => remoteAgent.getStatus());
    ipcMain.handle('remote-agent-enable', () => remoteAgent.enable());
    ipcMain.handle('remote-agent-disable', () => remoteAgent.disable());
    ipcMain.handle('remote-agent-regenerate', () => remoteAgent.regenerate());
    ipcMain.handle('remote-agent-retry', () => remoteAgent.retry());
    ipcMain.handle('remote-agent-delete', () => remoteAgent.deleteLink());
    ipcMain.handle('remote-agent-set-permission', (_e, category, value) =>
        remoteAgent.setPermission(String(category || ''), String(value || '')));
    ipcMain.handle('remote-agent-set-risk', (_e, risk, allowed) =>
        remoteAgent.setRiskAllowed(String(risk || ''), !!allowed));
    ipcMain.handle('remote-agent-answer', (_e, id, decision) =>
        remoteAgent.answerApproval(String(id || ''), String(decision || 'deny')));
    ipcMain.handle('remote-agent-clear-activity', () => remoteAgent.clearActivity());
}

module.exports = { registerRemoteAgentHandlers };
