// Proxima Provider Sender — API-only message dispatch.
// Chains and queues message requests to provider engines and handles transient retries.

let browserManager, providerAPI;
function init(d) { browserManager = d.browserManager; providerAPI = d.providerAPI; }
function sleep(ms) { return new Promise(resolve => setTimeout(resolve, ms)); }

// One send at a time per provider; the chain is never reset, so sends never overlap.
const _sendQueues = {};
const _activeCancels = new Map();  // baseProvider -> Set of cancel functions
const _running = new Map();        // requestId -> { baseProvider, cancel }
const _waiting = new Set();
// A cancel may arrive before its request; it is held until the request arrives.
const _cancelledEarly = new Map(); // requestId -> time the cancel arrived
const EARLY_CANCEL_TTL_MS = 10 * 60 * 1000;

const CANCELLED = 'Request cancelled by user';

function _abortInPage(baseProvider) {
    if (!browserManager || !providerAPI || !baseProvider) return;
    const wc = browserManager.getWebContents(baseProvider);
    if (wc) Promise.resolve(providerAPI.abortAPI(baseProvider, wc)).catch(() => {});
}

function cancelProvider(provider) {
    const baseProvider = (provider || '').split(':')[0];
    for (const entry of _waiting) {
        if (!baseProvider || entry.baseProvider === baseProvider) entry.cancelled = true;
    }
    // Always abort a named provider's page: it may be answering a request not started here.
    const targets = baseProvider
        ? [baseProvider]
        : [..._activeCancels.entries()].filter(([, set]) => set.size > 0).map(([p]) => p);
    for (const p of targets) {
        _abortInPage(p);
        for (const cancelFn of _activeCancels.get(p) || []) {
            try { cancelFn(); } catch (e) { }
        }
    }
    console.log(`[Sender] Cancelled requests for provider: ${baseProvider || 'all'}`);
}

/** Returns true only when the request was already running. */
function cancelRequest(requestId) {
    if (!requestId) return false;
    const live = _running.get(requestId);
    if (live) {
        live.cancel();
        _abortInPage(live.baseProvider);
        return true;
    }
    for (const entry of _waiting) {
        if (entry.requestId === requestId) {
            entry.cancelled = true;
            return false;
        }
    }
    const now = Date.now();
    for (const [id, at] of _cancelledEarly) {
        if (now - at > EARLY_CANCEL_TTL_MS) _cancelledEarly.delete(id);
    }
    _cancelledEarly.set(requestId, now);
    return false;
}

function _takeEarlyCancel(requestId) {
    return requestId ? _cancelledEarly.delete(requestId) : false;
}

/** `prepare` runs in the same queue turn, before the send, and returns the attachments. */
function sendMessageToProvider(provider, message, attachments = null, onChunk = null, conversationId = null, requestId = null, prepare = null) {
    const baseProvider = (provider || '').split(':')[0];
    if (_takeEarlyCancel(requestId)) return Promise.reject(new Error(CANCELLED));
    const entry = { baseProvider, requestId, cancelled: false };
    _waiting.add(entry);
    const run = () => {
        _waiting.delete(entry);
        if (entry.cancelled || _takeEarlyCancel(requestId)) return Promise.reject(new Error(CANCELLED));
        return _sendMessageToProviderImpl(provider, message, attachments, onChunk, conversationId, requestId, prepare);
    };
    const prior = _sendQueues[baseProvider] || Promise.resolve();
    const next = prior.then(run, run);
    _sendQueues[baseProvider] = next.then(() => { }, () => { });
    return next;
}

// Retry only a lost page; after a timeout or abort the message may already be posted.
const _isPageLost = (m) => /navigat|context (was )?destroyed|cannot find context|execution context|render(er)? (gone|crash)|frame was disposed/i.test(m || '');
const _mayAlreadyBeSent = (m) => /timeout|timed out|\babort/i.test(m || '');

async function _sendMessageToProviderImpl(provider, message, attachments = null, onChunk = null, conversationId = null, requestId = null, prepare = null) {
    const baseProvider = provider.split(':')[0];
    let isCancelled = false;
    const cancelFn = () => { isCancelled = true; };

    if (!_activeCancels.has(baseProvider)) _activeCancels.set(baseProvider, new Set());
    _activeCancels.get(baseProvider).add(cancelFn);
    if (requestId) _running.set(requestId, { baseProvider, cancel: cancelFn });

    try {
        let webContents = browserManager.getWebContents(baseProvider);
        if (!webContents) {
            const _deadline = Date.now() + 30000;
            while (!webContents && Date.now() < _deadline && !isCancelled) {
                await sleep(500);
                webContents = browserManager.getWebContents(baseProvider);
            }
            if (isCancelled) throw new Error(CANCELLED);
            if (!webContents) throw new Error(`Provider ${baseProvider} not initialized`);
            console.log(`[${baseProvider}] Provider ready after waiting for initialization.`);
        }

        if (typeof prepare === 'function') {
            attachments = await prepare();
            if (isCancelled) throw new Error(CANCELLED);
        }

        const MAX_TRANSIENT_RETRIES = 2;
        const RETRY_DELAY_MS = 2000;
        let lastError = null;

        for (let attempt = 1; attempt <= MAX_TRANSIENT_RETRIES; attempt++) {
            if (isCancelled) {
                throw new Error(CANCELLED);
            }

            try {
                console.log(`[${provider}] API attempt ${attempt}/${MAX_TRANSIENT_RETRIES}...`);
                const apiResponse = await providerAPI.sendViaAPI(provider, webContents, message, attachments, onChunk, conversationId);
                // A cancelled send can still return a partial answer.
                if (isCancelled) throw new Error(CANCELLED);

                if (apiResponse && apiResponse.length > 0) {
                    console.log(`[${provider}] [OK] API response captured (${apiResponse.length} chars) on attempt ${attempt}`);
                    return { response: apiResponse };
                }

                console.log(`[${provider}] API returned empty (deterministic — engine already retried). Not looping.`);
                throw new Error(`${provider} returned an empty response`);

            } catch (apiErr) {
                lastError = apiErr.message;
                if (isCancelled || apiErr.message.includes('cancelled')) {
                    throw new Error(CANCELLED);
                }

                const retry = _isPageLost(apiErr.message) && !_mayAlreadyBeSent(apiErr.message);
                console.log(`[${provider}] API attempt ${attempt} failed (${retry ? 'page reloaded' : 'final'}): ${apiErr.message}`);
                if (!retry || attempt >= MAX_TRANSIENT_RETRIES) break;

                console.log(`[${provider}] Page reloaded — retrying in ${RETRY_DELAY_MS}ms...`);
                await sleep(RETRY_DELAY_MS);
            }
        }

        throw new Error(`API failed: ${lastError}`);
    } finally {
        _activeCancels.get(baseProvider)?.delete(cancelFn);
        if (requestId && _running.get(requestId)?.cancel === cancelFn) _running.delete(requestId);
    }
}

module.exports = { init, sendMessageToProvider, cancelProvider, cancelRequest };
