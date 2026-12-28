// Proxima — BYOK Model Mappings.

'use strict';

const FALLBACK_MODELS = Object.freeze({
    chatgpt:    ['gpt-4o-mini', 'gpt-4o'],
    claude:     ['claude-sonnet-4-5', 'claude-3-7-sonnet-latest'],
    gemini:     ['gemini-2.5-flash', 'gemini-2.0-flash'],
    perplexity: ['sonar', 'sonar-pro'],
    deepseek:   ['deepseek-chat'],
    groq:       ['llama-3.3-70b-versatile', 'llama-3.1-8b-instant'],
    xai:        ['grok-3-mini', 'grok-2-1212'],
    openrouter: ['openrouter/auto'],
    together:   ['meta-llama/Llama-3.3-70B-Instruct-Turbo'],
    fireworks:  ['accounts/fireworks/models/llama-v3p1-70b-instruct'],
    mistral:    ['mistral-large-latest', 'mistral-small-latest'],
    nvidia:     ['meta/llama-3.3-70b-instruct'],
});

const DEFAULT_MODELS = Object.freeze(Object.fromEntries(
    Object.entries(FALLBACK_MODELS).map(([provider, list]) => [provider, list[0]]),
));

const GEMINI_ENGINE_FAMILY = Object.freeze({
    auto:   'flash',
    flash:  'flash',
    latest: 'flash-lite',
    pro:    'pro',
    argon:  'pro',
});

const GEMINI_FAMILY_DEFAULTS = Object.freeze({
    'flash':      ['gemini-2.5-flash', 'gemini-2.0-flash'],
    'flash-lite': ['gemini-2.5-flash-lite', 'gemini-2.0-flash-lite'],
    'pro':        ['gemini-2.5-pro'],
});

const GEMINI_ENGINES = Object.freeze(Object.fromEntries(
    Object.entries(GEMINI_ENGINE_FAMILY).map(([engine, family]) => [engine, GEMINI_FAMILY_DEFAULTS[family][0]]),
));

const API_ENDPOINTS = Object.freeze({
    chatgpt:    'https://api.openai.com/v1/chat/completions',
    claude:     'https://api.anthropic.com/v1/messages',
    google:     'https://generativelanguage.googleapis.com/v1beta/models',
    perplexity: 'https://api.perplexity.ai/chat/completions',
    deepseek:   'https://api.deepseek.com/v1/chat/completions',
    groq:       'https://api.groq.com/openai/v1/chat/completions',
    xai:        'https://api.x.ai/v1/chat/completions',
    openrouter: 'https://openrouter.ai/api/v1/chat/completions',
    together:   'https://api.together.ai/v1/chat/completions',
    fireworks:  'https://api.fireworks.ai/inference/v1/chat/completions',
    mistral:    'https://api.mistral.ai/v1/chat/completions',
    nvidia:     'https://integrate.api.nvidia.com/v1/chat/completions',
});

const ANTHROPIC_VERSION = '2023-06-01';

const MAX_TOKENS = Object.freeze({
    chatgpt:    4096,
    claude:     4096,
    gemini:     8192,
    perplexity: 4096,
    deepseek:   4096,
    groq:       4096,
    xai:        4096,
    openrouter: 4096,
    together:   4096,
    fireworks:  4096,
    mistral:    4096,
    nvidia:     4096,
});

const AUTO_NAMES = new Set(['', 'auto', 'default']);

function isAutoModel(provider, modelId) {
    if (modelId == null) return true;
    const id = String(modelId).trim().toLowerCase();
    return AUTO_NAMES.has(id) || id === String(provider || '').toLowerCase();
}

function geminiFamily(engine) {
    return GEMINI_ENGINE_FAMILY[String(engine || 'auto').toLowerCase()] || 'flash';
}

function resolveModel(provider, engine = null, modelId = null) {
    if (!isAutoModel(provider, modelId) && isModelEnabled(provider, modelId)) {
        return modelId;
    }

    if (provider === 'gemini' && engine && GEMINI_ENGINES[engine]) {
        return GEMINI_ENGINES[engine];
    }

    try {
        const keys = require('./keys.cjs');
        const userModel = keys.getSelectedModel(provider);
        if (!isAutoModel(provider, userModel)) return userModel;
    } catch { }

    if (DEFAULT_MODELS[provider]) {
        return DEFAULT_MODELS[provider];
    }

    return provider;
}

function getFallbackModels(provider, engine = null) {
    if (provider === 'gemini') {
        return [...GEMINI_FAMILY_DEFAULTS[geminiFamily(engine)]];
    }
    if (FALLBACK_MODELS[provider]) {
        return [...FALLBACK_MODELS[provider]];
    }
    return [provider];
}

const NOT_CHAT = /(audio|realtime|transcribe|tts|speech|image|dall-e|embed|moderation|whisper|search|instruct|davinci|babbage|codex|computer-use|deep-research|live|vision-preview|guard)/i;

function _version(id, rx) {
    const m = id.match(rx);
    return m ? parseFloat(m[1]) : -1;
}

/** Ranks live model ids for "Auto": chat models only, newest first. */
function pickAutoModels(provider, ids, engine = null, limit = 3) {
    const list = (ids || []).filter((id) => typeof id === 'string' && id && !NOT_CHAT.test(id));
    let ranked = [];

    if (provider === 'chatgpt') {
        ranked = list
            .filter((id) => /^gpt-\d+(\.\d+)?o?(-mini)?$/i.test(id))
            .sort((a, b) => {
                const v = _version(b, /^gpt-(\d+(?:\.\d+)?)/i) - _version(a, /^gpt-(\d+(?:\.\d+)?)/i);
                if (v !== 0) return v;
                return Number(/-mini$/i.test(a)) - Number(/-mini$/i.test(b));
            });
    } else if (provider === 'claude') {
        const score = (id) => {
            const fam = (id.match(/(opus|sonnet|haiku)/i) || [])[1] || '';
            const modern = id.match(/^claude-(?:opus|sonnet|haiku)-(\d+)(?:-(\d))?(?:-|$)/i);
            const legacy = id.match(/^claude-(\d)-(\d)?-?(?:opus|sonnet|haiku)/i);
            let ver = -1;
            if (modern) ver = parseFloat(`${modern[1]}.${modern[2] || 0}`);
            else if (legacy) ver = parseFloat(`${legacy[1]}.${legacy[2] || 0}`);
            const famWeight = { sonnet: 0.03, opus: 0.02, haiku: 0.01 }[fam.toLowerCase()] || 0;
            return ver + famWeight;
        };
        ranked = list.filter((id) => /^claude-/i.test(id)).sort((a, b) => score(b) - score(a));
    } else if (provider === 'gemini') {
        const family = geminiFamily(engine);
        const rx = family === 'flash-lite'
            ? /^gemini-(\d+(?:\.\d+)?)-flash-lite$/i
            : new RegExp(`^gemini-(\\d+(?:\\.\\d+)?)-${family}$`, 'i');
        ranked = list.filter((id) => rx.test(id)).sort((a, b) => _version(b, rx) - _version(a, rx));
    } else {
        ranked = list;
    }
    return ranked.slice(0, limit);
}

function getEnabledModels(provider) {
    try {
        const keys = require('./keys.cjs');
        const models = keys.getModels(provider);
        return models.filter(m => m.enabled !== false).map(m => m.id);
    } catch {
        return [];
    }
}

function isModelEnabled(provider, modelId) {
    try {
        const keys = require('./keys.cjs');
        const models = keys.getModels(provider);
        if (models.length === 0) return true;
        const match = models.find(m => m.id === modelId);
        return match ? match.enabled !== false : false;
    } catch {
        return true;
    }
}

function getEndpoint(provider, customEndpoint = null) {
    if (customEndpoint) return customEndpoint;

    if (API_ENDPOINTS[provider]) return API_ENDPOINTS[provider];

    try {
        const keys = require('./keys.cjs');
        const store = keys._readStore ? keys._readStore() : {};
        const entry = store[provider];
        if (entry && entry.endpoint) return entry.endpoint;
    } catch { }

    return null;
}

module.exports = {
    DEFAULT_MODELS,
    FALLBACK_MODELS,
    GEMINI_ENGINES,
    API_ENDPOINTS,
    ANTHROPIC_VERSION,
    MAX_TOKENS,
    isAutoModel,
    resolveModel,
    getEndpoint,
    getFallbackModels,
    pickAutoModels,
    getEnabledModels,
    isModelEnabled,
};
