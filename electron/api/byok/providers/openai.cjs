// Proxima — OpenAI BYOK Connector.
// Connects to OpenAI chat completions API, handling bearer authorization and multimodal/tool formatting.

'use strict';

const { postJson } = require('./_http.cjs');
const { API_ENDPOINTS, MAX_TOKENS, resolveModel } = require('../models.cjs');
const { toOpenAIContent } = require('./_content.cjs');

async function call(apiKey, messageOrMessages, options = {}) {
    const model = resolveModel('chatgpt', null, options.modelId || null);
    const { filePath, tools } = options;

    let messages;
    if (Array.isArray(messageOrMessages)) {
        messages = messageOrMessages.map(m => ({ ...m }));
        if (filePath && messages.length > 0) {
            const lastMsg = messages[messages.length - 1];
            if (lastMsg.role === 'user') {
                lastMsg.content = toOpenAIContent(lastMsg.content, filePath);
            }
        }
    } else {
        const content = filePath ? toOpenAIContent(messageOrMessages, filePath) : messageOrMessages;
        messages = [{ role: 'user', content }];
    }

    const payload = {
        model,
        messages,
        max_completion_tokens: MAX_TOKENS.chatgpt,
        store: false,
    };

    if (tools && tools.length > 0) {
        payload.tools = tools;
    }

    const start = Date.now();
    const response = await postJson(
        API_ENDPOINTS.chatgpt,
        {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${apiKey}`,
        },
        JSON.stringify(payload),
        'OpenAI API',
        { signal: options.signal },
    );
    const elapsed = Date.now() - start;

    const choiceMessage = response.choices?.[0]?.message;
    const text = choiceMessage?.content || '';
    const toolCalls = choiceMessage?.tool_calls || null;
    const usedModel = response.model || model;

    if (!text && !toolCalls) {
        const finish = response.choices?.[0]?.finish_reason;
        throw new Error(
            `OpenAI returned no content${finish ? ` (finish_reason: ${finish})` : ''} — ` +
            `the request may have been refused or content-filtered.`
        );
    }

    return { text, toolCalls, model: usedModel, responseTimeMs: elapsed };
}

module.exports = { call };
