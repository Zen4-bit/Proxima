// Proxima — Site Permissions.

const AI_SITE_DOMAINS = [
    'chatgpt.com', 'openai.com',
    'claude.ai', 'anthropic.com',
    'gemini.google.com', 'accounts.google.com',
    'perplexity.ai',
];

// Safe for any page: they cannot reach devices, files or personal data.
const HARMLESS = new Set([
    'clipboard-sanitized-write',
    'fullscreen',
    'pointerLock',
    'keyboardLock',
    'storage-access',
    'top-level-storage-access',
]);

function _host(origin) {
    try {
        const u = new URL(origin);
        return u.protocol === 'https:' ? u.hostname.toLowerCase() : '';
    } catch (e) {
        return '';
    }
}

function isAiSite(origin) {
    const host = _host(origin);
    return !!host && AI_SITE_DOMAINS.some((d) => host === d || host.endsWith('.' + d));
}

function allowSitePermission(permission, origin, { appPage = false } = {}) {
    if (appPage) return true;
    if (HARMLESS.has(permission)) return true;
    return isAiSite(origin);
}

function _requestOrigin(webContents, details) {
    const url = (details && (details.requestingUrl || details.securityOrigin)) || '';
    if (url) return url;
    try { return webContents && !webContents.isDestroyed() ? webContents.getURL() : ''; } catch (e) { return ''; }
}

function _isAppPage(webContents, getAppContents) {
    try {
        const app = typeof getAppContents === 'function' ? getAppContents() : null;
        return !!(app && webContents && app === webContents);
    } catch (e) {
        return false;
    }
}

function guardSitePermissions(ses, getAppContents) {
    if (!ses || ses.__proximaPermissionGuard) return;
    ses.__proximaPermissionGuard = true;
    ses.setPermissionCheckHandler((webContents, permission, requestingOrigin) => {
        try {
            return allowSitePermission(permission, requestingOrigin || _requestOrigin(webContents), {
                appPage: _isAppPage(webContents, getAppContents),
            });
        } catch (e) {
            return false;
        }
    });
    ses.setPermissionRequestHandler((webContents, permission, callback, details) => {
        let allowed = false;
        try {
            allowed = allowSitePermission(permission, _requestOrigin(webContents, details), {
                appPage: _isAppPage(webContents, getAppContents),
            });
        } catch (e) {
            allowed = false;
        }
        callback(allowed);
    });
}

module.exports = { guardSitePermissions, allowSitePermission, isAiSite, AI_SITE_DOMAINS };
