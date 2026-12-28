// Proxima — Perplexity BYOK Connector.
// Connects to Perplexity API, utilizing OpenAI-compatible format without multimodal/tool call support.

'use strict';

const { postJson } = require('./_http.cjs');
const { API_ENDPOINTS, MAX_TOKENS, resolveModel } = require('../models.cjs');
const { contentToText } = require('./_content.cjs');

async function call(apiKey, messageOrMessages, options = {}) {
    const model = resolveModel('perplexity', null, options.modelId || null);

    // Perplexity accepts text only, and tool messages are not supported.
    const messages = Array.isArray(messageOrMessages)
        ? messageOrMessages
            .filter(m => m.role !== 'tool')
            .map(m => ({ role: m.role, content: contentToText(m.content) }))
        : [{ role: 'user', content: contentToText(messageOrMessages) }];

    const body = JSON.stringify({
        model,
        messages,
        max_tokens: MAX_TOKENS.perplexity,
    });

    const start = Date.now();
    const response = await _request(apiKey, body, options.signal);
    const elapsed = Date.now() - start;

    const text = response.choices?.[0]?.message?.content || '';
    const usedModel = response.model || model;

    if (!text) {
        const finish = response.choices?.[0]?.finish_reason;
        throw new Error(
            `Perplexity returned no content${finish ? ` (finish_reason: ${finish})` : ''}.`
        );
    }

    return { text, toolCalls: null, model: usedModel, responseTimeMs: elapsed };
}

function _request(apiKey, body, signal) {
    return postJson(
        API_ENDPOINTS.perplexity,
        {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${apiKey}`,
            'X-Pplx-Integration': 'proxima',
        },
        body,
        'Perplexity API',
        { signal },
    );
}

module.exports = { call };
