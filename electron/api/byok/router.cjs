// Proxima — BYOK Provider Router.

'use strict';

const openai     = require('./providers/openai.cjs');
const anthropic  = require('./providers/anthropic.cjs');
const google     = require('./providers/google.cjs');
const perplexity = require('./providers/perplexity.cjs');
const compatible = require('./providers/openai-compatible.cjs');

const models = require('./models.cjs');

const CALLERS = Object.freeze({
    chatgpt:    openai,
    claude:     anthropic,
    gemini:     google,
    perplexity: perplexity,
    deepseek:   compatible,
    groq:       compatible,
    xai:        compatible,
    openrouter: compatible,
    together:   compatible,
    fireworks:  compatible,
    mistral:    compatible,
    nvidia:     compatible,
});

const OVERLOADED = new Set([502, 503, 504, 529]);
const LIVE_LIST_TTL_MS = 6 * 60 * 60 * 1000;
const _lastGoodModel = new Map();
const _liveListCache = new Map();

function _status(err) {
    return (err && (err.statusCode || err.status)) || null;
}

function _isAuthError(err) {
    const s = _status(err);
    return s === 401 || s === 403 || /unauthorized|invalid api key|incorrect api key/i.test(err && err.message);
}

function _isModelUnavailable(err) {
    const s = _status(err);
    if (s === 404) return true;
    return s === 400 && /model/i.test(err && err.message);
}

function _sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
}

async function _liveModels(provider, apiKey, engine) {
    const cacheKey = `${provider}:${engine || ''}`;
    const cached = _liveListCache.get(cacheKey);
    if (cached && Date.now() - cached.at < LIVE_LIST_TTL_MS) return cached.ids;
    let ids = [];
    try {
        const { fetchModels } = require('./model-fetcher.cjs');
        const result = await fetchModels(provider, apiKey);
        if (result && result.success) ids = models.pickAutoModels(provider, result.models, engine);
    } catch { /* keep empty */ }
    _liveListCache.set(cacheKey, { ids, at: Date.now() });
    return ids;
}

function _plan(provider, options) {
    if (!models.isAutoModel(provider, options.modelId) && models.isModelEnabled(provider, options.modelId)) {
        return { candidates: [options.modelId], auto: false };
    }
    try {
        const keys = require('./keys.cjs');
        const selected = keys.getSelectedModel(provider);
        if (!models.isAutoModel(provider, selected)) return { candidates: [selected], auto: false };
    } catch { }
    const stickyKey = `${provider}:${options.engine || ''}`;
    const list = models.getFallbackModels(provider, options.engine);
    const sticky = _lastGoodModel.get(stickyKey);
    return { candidates: sticky ? [sticky, ...list.filter((m) => m !== sticky)] : list, auto: true, stickyKey };
}

async function callProvider(provider, apiKey, messageOrMessages, options = {}) {
    let caller = CALLERS[provider];

    if (!caller) {
        try {
            const keys = require('./keys.cjs');
            const store = keys._readStore ? keys._readStore() : {};
            const providerEntry = store[provider];
            if (providerEntry && providerEntry.endpoint) {
                caller = compatible;
                options = { ...options, _customEndpoint: providerEntry.endpoint };
            }
        } catch { }

        if (!caller) {
            throw new Error(`[BYOK] Unknown provider: "${provider}". ` +
                `Known: ${Object.keys(CALLERS).join(', ')}. ` +
                `For custom providers, add an endpoint URL when saving the key.`);
        }
    }

    if (!apiKey || typeof apiKey !== 'string') {
        throw new Error(`[BYOK] No API key provided for ${provider}.`);
    }

    if (!messageOrMessages || (typeof messageOrMessages !== 'string' && !Array.isArray(messageOrMessages))) {
        throw new Error(`[BYOK] No message or history array provided for ${provider}.`);
    }

    const plan = _plan(provider, options);
    const tried = new Set();
    const queue = [...plan.candidates];
    let fetchedLive = false;
    let lastError = null;

    while (queue.length > 0) {
        const modelId = queue.shift();
        if (tried.has(modelId)) continue;
        tried.add(modelId);

        for (let attempt = 0; attempt < 2; attempt++) {
            if (options.signal && options.signal.aborted) throw new Error('Request cancelled by user');
            try {
                const result = await caller.call(apiKey, messageOrMessages, { ...options, provider, modelId });
                if (plan.auto) _lastGoodModel.set(plan.stickyKey, modelId);
                return result;
            } catch (err) {
                lastError = err;
                if (_isAuthError(err)) throw err;
                // Overloaded servers produce no answer, so one short retry cannot double-send.
                if (attempt === 0 && OVERLOADED.has(_status(err))) {
                    await _sleep(1500);
                    continue;
                }
                break;
            }
        }

        const switchable = _isModelUnavailable(lastError) || OVERLOADED.has(_status(lastError));
        if (!plan.auto || !switchable) throw lastError;
        if (plan.stickyKey && _lastGoodModel.get(plan.stickyKey) === modelId) _lastGoodModel.delete(plan.stickyKey);
        console.error(`[BYOK] Model "${modelId}" unavailable for "${provider}" (${lastError.message}). Trying another model...`);

        if (queue.length === 0 && !fetchedLive) {
            fetchedLive = true;
            for (const id of await _liveModels(provider, apiKey, options.engine)) {
                if (!tried.has(id)) queue.push(id);
            }
        }
    }

    throw lastError || new Error(`[BYOK] No usable model found for ${provider}`);
}

module.exports = { callProvider };
