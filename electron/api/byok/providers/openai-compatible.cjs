// Proxima — OpenAI-Compatible BYOK Connector.

'use strict';

const { postJson } = require('./_http.cjs');
const { MAX_TOKENS, resolveModel, getEndpoint } = require('../models.cjs');
const { toOpenAIContent } = require('./_content.cjs');

const VISION_PROVIDERS = new Set(['deepseek', 'groq', 'xai', 'openrouter', 'fireworks']);

function _getExtraHeaders(provider) {
    switch (provider) {
        case 'openrouter':
            return {
                'HTTP-Referer': 'https://proxima.app',
                'X-Title': 'Proxima AI Gateway',
            };
        default:
            return {};
    }
}

async function call(apiKey, messageOrMessages, options = {}) {
    const provider = options.provider;
    if (!provider) {
        throw new Error('[BYOK/Compatible] No provider name passed in options.');
    }

    const endpoint = getEndpoint(provider, options._customEndpoint);
    if (!endpoint) {
        throw new Error(`[BYOK/Compatible] No API endpoint for provider: "${provider}". ` +
            `Add an endpoint URL when configuring this provider.`);
    }

    const model = resolveModel(provider, options.engine, options.modelId || null);
    const attachImage = options.filePath && (VISION_PROVIDERS.has(provider) || options._customEndpoint);

    let messages;
    if (Array.isArray(messageOrMessages)) {
        messages = messageOrMessages.map(m => ({ ...m }));
        const last = messages[messages.length - 1];
        if (attachImage && last && last.role === 'user') {
            last.content = toOpenAIContent(last.content, options.filePath);
        }
    } else {
        messages = [{ role: 'user', content: attachImage ? toOpenAIContent(messageOrMessages, options.filePath) : messageOrMessages }];
    }

    const payload = { model, messages, max_tokens: MAX_TOKENS[provider] || 4096 };
    if (options.tools && options.tools.length > 0) payload.tools = options.tools;

    const start = Date.now();
    const response = await postJson(
        endpoint,
        {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${apiKey}`,
            ..._getExtraHeaders(provider),
        },
        JSON.stringify(payload),
        `${provider} API`,
        { signal: options.signal },
    );
    const elapsed = Date.now() - start;

    const choiceMessage = response.choices?.[0]?.message;
    const text = choiceMessage?.content || '';
    const toolCalls = choiceMessage?.tool_calls || null;
    if (!text && !toolCalls) {
        throw new Error(`${provider} returned no content (empty completion)`);
    }

    return { text, toolCalls, model: response.model || model, responseTimeMs: elapsed };
}

module.exports = { call };
