// Proxima — Tool-Calling Bridge.
// Translates OpenAI-style function calling to plain-text session prompts and parses tool invocations.

const TOOL_SYSTEM = `HOW TO USE TOOLS:
When you need to use a tool, respond with ONLY this exact JSON format (nothing else):
{"tool_calls":[{"id":"call_1","type":"function","function":{"name":"TOOL_NAME","arguments":{"key":"value"}}}]}

- The "arguments" must be a JSON OBJECT (not a string)
- ONE tool call per response
- No text before or after the JSON when calling a tool
- Do NOT wrap in code blocks or markdown
- When NOT using a tool, respond with plain text only
- After receiving a tool result, either call another tool OR give your final text response
- When the user clearly asks you to do something actionable, do it instead of only describing how
- CRITICAL: ONLY use the tool names listed below. NEVER invent tools like "google:search", "web_search", "browser:navigate", or any other name.`;

const SYSTEM_ROLES = new Set(['system', 'developer']);

function _text(content) {
    if (typeof content === 'string') return content;
    if (content == null) return '';
    if (Array.isArray(content)) return content.map(p => (p && p.type === 'text' ? p.text : `[${(p && p.type) || 'part'}]`)).join('\n');
    return JSON.stringify(content);
}

function _render(m) {
    if (m.role === 'user') return `[USER]: ${_text(m.content)}`;
    if (m.role === 'tool') return `[TOOL RESULT ${m.tool_call_id || ''}]: ${_text(m.content)}`;
    if (m.role === 'assistant') {
        if (m.tool_calls && m.tool_calls.length > 0) return `[ASSISTANT TOOL CALLS]: ${JSON.stringify(m.tool_calls)}`;
        if (m.content) return `[ASSISTANT]: ${_text(m.content)}`;
    }
    return null;
}

function buildToolCallingPrompt(body) {
    const { messages = [], tools = [], tool_choice } = body;
    const parts = [];
    const list = Array.isArray(messages) ? messages.filter(m => m && typeof m === 'object') : [];
    const toolList = Array.isArray(tools) ? tools : [];

    const sysMsgs = list.filter(m => SYSTEM_ROLES.has(m.role));
    if (sysMsgs.length) {
        sysMsgs.forEach(m => parts.push(_text(m.content)));
        parts.push('');
    }

    parts.push(TOOL_SYSTEM);
    parts.push('');

    parts.push('=== AVAILABLE TOOLS ===');
    const names = [];
    toolList.forEach(t => {
        const fn = (t && (t.function || t)) || {};
        if (fn.name) names.push(fn.name);
        parts.push(`Tool: ${fn.name}`);
        if (fn.description) parts.push(`  Description: ${fn.description}`);
        if (fn.parameters) parts.push(`  Parameters: ${JSON.stringify(fn.parameters)}`);
        parts.push('');
    });
    if (names.length) parts.push(`Allowed tool names: ${names.map(n => `"${n}"`).join(', ')}.`);

    if (tool_choice === 'none') {
        parts.push('NOTE: Do NOT use any tools. Respond with text only.');
    } else if (tool_choice === 'required') {
        parts.push('NOTE: You MUST use at least one tool.');
    } else if (typeof tool_choice === 'object' && tool_choice?.function?.name) {
        parts.push(`NOTE: You MUST use the tool "${tool_choice.function.name}".`);
    }
    parts.push('');

    // The web chat already has earlier turns: send the last message or the trailing tool results.
    parts.push('=== CONVERSATION ===');
    const nonSystem = list.filter(m => !SYSTEM_ROLES.has(m.role));
    let first = nonSystem.length - 1;
    while (first > 0 && nonSystem[first].role === 'tool' && nonSystem[first - 1].role === 'tool') first--;
    for (const m of nonSystem.slice(Math.max(first, 0))) {
        const line = _render(m);
        if (line) parts.push(line);
    }

    return parts.join('\n');
}

// More text than this around a JSON call means the call is quoted, not meant to run.
const MAX_WRAPPER_CHARS = 160;

function _normalizeCalls(parsed) {
    if (!parsed || !Array.isArray(parsed.tool_calls) || parsed.tool_calls.length === 0) return null;
    return parsed.tool_calls.map((tc, i) => ({
        id: (tc && tc.id) || `call_${Date.now()}_${i}`,
        type: 'function',
        function: {
            name: (tc && (tc.function?.name || tc.name)) || '',
            arguments: typeof tc?.function?.arguments === 'string'
                ? tc.function.arguments
                : JSON.stringify(tc?.function?.arguments || tc?.arguments || {})
        }
    }));
}

/** The whole reply, its only code block, or a JSON object with a short lead-in/ending. */
function _candidates(trimmed) {
    const out = [trimmed];
    const fence = trimmed.match(/^([\s\S]{0,160}?)```(?:json|JSON)?\s*\n?([\s\S]*?)\n?\s*```\s*([\s\S]{0,160})$/);
    if (fence && !fence[1].includes('```') && !fence[3].includes('```')) out.push(fence[2].trim());
    const first = trimmed.indexOf('{');
    if (first !== -1 && first <= MAX_WRAPPER_CHARS) {
        const block = extractBalancedJSON(trimmed, first);
        if (block && trimmed.length - (first + block.length) <= MAX_WRAPPER_CHARS) out.push(block);
    }
    return out;
}

function _parseCandidate(str) {
    let parsed = tryParse(str);
    const objectLike = str.startsWith('{') && str.endsWith('}');
    if (!parsed && objectLike) parsed = tryExtractToolCall(str);
    if (!parsed && objectLike && str.includes('\\"')) {
        try { parsed = tryParse(str.replace(/\\"/g, '"').replace(/\\\\/g, '\\')); } catch { }
    }
    return parsed;
}

function parseToolCallResponse(text, allowedNames = null) {
    if (!text || typeof text !== 'string') return { isToolCall: false, toolCalls: null, text: text || '' };

    const trimmed = text.trim();

    const hasToolCallSignal = (
        trimmed.includes('tool_calls') ||
        trimmed.includes('"name"') && trimmed.includes('"arguments"') ||
        trimmed.includes('"function"') && trimmed.includes('"name"')
    );

    if (!hasToolCallSignal) {
        return { isToolCall: false, toolCalls: null, text };
    }

    const allowed = Array.isArray(allowedNames) && allowedNames.length ? new Set(allowedNames) : null;
    for (const candidate of _candidates(trimmed)) {
        const toolCalls = _normalizeCalls(_parseCandidate(candidate));
        if (!toolCalls) continue;
        const known = toolCalls.every((tc) => tc.function.name && (!allowed || allowed.has(tc.function.name)));
        if (known) return { isToolCall: true, toolCalls, text: null };
        return { isToolCall: false, toolCalls: null, text };
    }

    return { isToolCall: false, toolCalls: null, text };
}

function toolNames(tools) {
    return (Array.isArray(tools) ? tools : [])
        .map((t) => (t && (t.function || t) || {}).name)
        .filter((n) => typeof n === 'string' && n);
}

function tryParse(str) {
    try { const p = JSON.parse(str); return p?.tool_calls ? p : null; }
    catch {
        try {
            const fixed = str.replace(/\\(?!["\\/bfnrtu])/g, '\\\\');
            const p = JSON.parse(fixed);
            return p?.tool_calls ? p : null;
        } catch { return null; }
    }
}

function extractBalancedJSON(str, start) {
    let depth = 0;
    let inString = false;
    let escape = false;

    for (let i = start; i < str.length; i++) {
        const ch = str[i];
        if (escape) { escape = false; continue; }
        if (ch === '\\') { escape = true; continue; }
        if (ch === '"') { inString = !inString; continue; }
        if (inString) continue;
        if (ch === '{') depth++;
        if (ch === '}') { depth--; if (depth === 0) return str.slice(start, i + 1); }
    }
    return null;
}

function tryExtractToolCall(text) {
    const nameMatch = text.match(/"name"\s*:\s*"([^"]+)"/);
    if (!nameMatch) return null;
    const name = nameMatch[1];

    const argsStart = text.indexOf('"arguments"');
    if (argsStart === -1) return null;

    const colonIdx = text.indexOf(':', argsStart + 11);
    if (colonIdx === -1) return null;

    let valueStart = colonIdx + 1;
    while (valueStart < text.length && /\s/.test(text[valueStart])) valueStart++;

    let argsValue = null;

    if (text[valueStart] === '{') {
        const jsonStr = extractBalancedJSON(text, valueStart);
        if (jsonStr) {
            try { argsValue = JSON.parse(jsonStr); } catch {
                try {
                    const fixed = jsonStr.replace(/\\(?!["\\/bfnrtu])/g, '\\\\');
                    argsValue = JSON.parse(fixed);
                } catch { }
            }
        }
    } else if (text[valueStart] === '"') {
        let end = valueStart + 1;
        while (end < text.length) {
            if (text[end] === '\\') { end += 2; continue; }
            if (text[end] === '"') break;
            end++;
        }
        const str = text.slice(valueStart, end + 1);
        try { argsValue = JSON.parse(str); } catch { }
    }

    if (argsValue !== null) {
        return {
            tool_calls: [{
                id: `call_${Date.now()}_0`,
                type: 'function',
                function: { name, arguments: argsValue }
            }]
        };
    }

    return null;
}

function formatToolCallResponse(toolCalls, model, timeMs) {
    return {
        id: `chatcmpl-${Date.now()}`,
        object: 'chat.completion',
        created: Math.floor(Date.now() / 1000),
        model,
        choices: [{
            index: 0,
            message: { role: 'assistant', content: null, tool_calls: toolCalls },
            finish_reason: 'tool_calls'
        }],
        usage: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
        proxima: { provider: model, responseTimeMs: timeMs, toolCalling: true }
    };
}

module.exports = { buildToolCallingPrompt, parseToolCallResponse, formatToolCallResponse, toolNames };
