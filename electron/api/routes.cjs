// Proxima — REST API Route Dispatch.
// Maps HTTP request paths to local AI gateway operations and provider execution handlers.

const fs = require('fs');
const crypto = require('crypto');
const { contentToText } = require('./byok/providers/_content.cjs');

const TOOL_DEBUG = process.env.PROXIMA_TOOL_DEBUG === '1';
const DEBATE_STANCES = ['FOR / supportive', 'AGAINST / critical', 'NEUTRAL / analytical', 'ALTERNATIVE / unconventional'];
const MAX_CREW_AGENTS = 8;
const DEFAULT_CREW = Object.freeze([
    { role: 'Researcher', model: 'perplexity', instruction: 'Research thoroughly.' },
    { role: 'Writer', model: 'claude', instruction: 'Write detailed response.' },
    { role: 'Reviewer', model: 'chatgpt', instruction: 'Review and improve.' },
]);

function itemsOf(r) {
    if (r && Array.isArray(r.items) && r.items.length > 0) return r.items;
    const providers = (r && r.providers) || [];
    return providers.map((provider, i) => ({
        label: provider,
        provider,
        gemini: (r.geminis && r.geminis[i]) || (i === 0 ? r.gemini || null : null),
        chatgpt: (r.chatgpts && r.chatgpts[i]) || (i === 0 ? r.chatgpt || null : null),
        byokModelId: (r.byokModelIds && r.byokModelIds[i]) || (i === 0 ? r.byokModelId || null : null),
    }));
}

function inputText(input) {
    if (Array.isArray(input)) return input.map((m) => contentToText(m && m.content)).join('\n');
    return input == null ? '' : String(input);
}

// Cancels this request's model calls when the client disconnects first.
function trackRequest(res, handleMCPRequest) {
    const controller = new AbortController();
    const base = `rest-${crypto.randomBytes(6).toString('hex')}`;
    const issued = [];
    const onClose = () => {
        if (res.writableEnded || controller.signal.aborted) return;
        controller.abort();
        if (typeof handleMCPRequest !== 'function') return;
        for (const it of issued) {
            Promise.resolve()
                .then(() => handleMCPRequest({ action: 'cancel', provider: it.provider, data: { requestId: it.requestId } }))
                .catch(() => { });
        }
    };
    if (res && typeof res.once === 'function') res.once('close', onClose);
    const idFor = (provider) => {
        const requestId = `${base}-${issued.length + 1}`;
        issued.push({ provider, requestId });
        return requestId;
    };
    return { signal: controller.signal, idFor };
}

function openStream(res, model) {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', 'Connection': 'keep-alive', ...(res._proximaCors || {}) });
    const id = `chatcmpl-${Date.now()}`;
    const created = Math.floor(Date.now() / 1000);
    let sentAny = false;
    const write = (payload) => {
        if (res.destroyed || res.writableEnded) return;
        res.write(`data: ${JSON.stringify(payload)}\n\n`);
    };
    const chunk = (text) => {
        if (!text) return;
        sentAny = true;
        write({ id, object: 'chat.completion.chunk', created, model, choices: [{ index: 0, delta: { content: text }, finish_reason: null }] });
    };
    const finish = (fullText) => {
        if (!sentAny && fullText) chunk(fullText);
        write({ id, object: 'chat.completion.chunk', created, model, choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] });
        if (!res.destroyed && !res.writableEnded) {
            res.write('data: [DONE]\n\n');
            res.end();
        }
    };
    return { chunk, finish };
}

function declaredToolNames(tools) {
    return (Array.isArray(tools) ? tools : [])
        .map((t) => ((t && (t.function || t)) || {}).name)
        .filter((n) => typeof n === 'string' && n);
}

function createRouteHandler(deps) {
    const {
        API_PREFIX, VERSION, MODEL_ALIASES,
        sendJSON, sendError, getEnabled, resolveModels, pickBestProvider, extractMessage,
        queryProvider, queryMultiple, formatChatResponse, formatAllResponse, sendStreamResponse, sendStreamToolCallResponse,
        getFormattedStats, handleMCPRequest: getHandler, loadApiKey,
        getDocsPage, getAPIKeyPage, getCLIDocsPage, getWSDocsPage,
        scrapeUrl, searchDDG, formatResultsMarkdown,
        buildToolCallingPrompt, parseToolCallResponse, formatToolCallResponse,
        byok,
        getBoundPort,
    } = deps;
    const fileReadingAllowed = typeof deps.fileReadingAllowed === 'function' ? deps.fileReadingAllowed : () => true;
    const FILE_READING_OFF = deps.FILE_READING_OFF || 'Reading files is turned off in Proxima.';

    return async function handleRoute(method, pathname, body, res, req) {
        const handleMCPRequest = typeof getHandler === 'function' ? getHandler() : null;
        const conversationId = (body && (body.conversationId || body.conversation_id || body.sessionId || body.session_id)) || null;

        if (method === 'POST' && (pathname === `${API_PREFIX}/cancel` || pathname === '/cancel')) {
            if (handleMCPRequest) {
                const targetProvider = (body && body.provider) || null;
                handleMCPRequest({ action: 'cancel', provider: targetProvider });
            }
            return sendJSON(res, 200, { success: true, cancelled: true });
        }

        if (method === 'POST' && pathname === `${API_PREFIX}/chat/completions`) {
            const fn = String(body.function || '').toLowerCase().trim();

            const filePath = body.filePath || null;
            if (filePath) {
                let stat = null;
                try { stat = fs.statSync(filePath); } catch { }
                if (!stat) return sendError(res, 400, `File not found at local path: ${filePath}`);
                if (!stat.isFile()) return sendError(res, 400, `Not a file: ${filePath}`);
                if (!fileReadingAllowed()) return sendError(res, 403, FILE_READING_OFF, 'forbidden');
            }

            // Thinking level / reasoning effort extraction and validation
            let requestedThinking = body.thinking_level !== undefined ? String(body.thinking_level).toLowerCase().trim() : null;
            let requestedReasoning = body.reasoning_effort !== undefined ? String(body.reasoning_effort).toLowerCase().trim() : null;

            let mappedReasoning = null;
            if (requestedReasoning) {
                if (['none', 'default', 'auto'].includes(requestedReasoning)) mappedReasoning = 'default';
                else if (['low', 'medium', 'high'].includes(requestedReasoning)) mappedReasoning = requestedReasoning;
                else {
                    return sendError(res, 400, `Unsupported reasoning_effort: "${body.reasoning_effort}". Supported values: default, low, medium, high (or none, auto).`, 'invalid_request_error');
                }
            }

            if (requestedThinking) {
                if (!['default', 'low', 'medium', 'high'].includes(requestedThinking)) {
                    return sendError(res, 400, `Unsupported thinking_level: "${body.thinking_level}". Supported levels: default, low, medium, high.`, 'invalid_request_error');
                }
            }

            if (requestedThinking && mappedReasoning && requestedThinking !== mappedReasoning) {
                return sendError(res, 400, `Conflicting parameters: thinking_level ("${body.thinking_level}") and reasoning_effort ("${body.reasoning_effort}") cannot have different values.`, 'invalid_request_error');
            }

            const thinkingLevel = requestedThinking || mappedReasoning || null;
            const wantStream = body.stream === true;
            const byokKey = body._byokKey || null;
            const tracker = trackRequest(res, handleMCPRequest);

            const enabledNow = () => {
                try { return (typeof getEnabled === 'function' && getEnabled()) || []; } catch { return []; }
            };

            const chooseModel = (defaultModel) => {
                const unnamed = !body.model || body.model === 'auto';
                let m = unnamed ? (defaultModel || 'auto') : body.model;
                if (unnamed && m !== 'auto' && m !== 'all' && !enabledNow().includes(m)) m = 'auto';
                if (filePath && (m === 'auto' || m === 'all')) m = enabledNow().includes('gemini') ? 'gemini' : 'auto';
                return m;
            };

            const engineFor = (item, requested, fallback = 'auto') => {
                if (item.provider !== 'gemini' || item.byokModelId) return item.gemini || null;
                const named = typeof requested === 'string' ? requested.toLowerCase().trim() : null;
                if (!requested || named === 'auto' || named === 'gemini') return filePath ? 'pro' : (item.gemini || fallback);
                return item.gemini || null;
            };

            const callOptions = (item, requested, extra = {}) => ({
                filePath,
                gemini: engineFor(item, requested, extra.fallbackEngine),
                chatgpt: item.chatgpt || null,
                byokModelId: item.byokModelId || null,
                byokKey,
                thinkingLevel,
                conversationId: extra.conversationId === undefined ? conversationId : extra.conversationId,
                onChunk: extra.onChunk || null,
                tools: extra.tools || null,
                requestId: tracker.idFor(item.provider),
                signal: tracker.signal,
            });

            const fail = (e) => {
                const message = (e && e.message) || String(e);
                if (res.destroyed) return;
                if (res.headersSent) {
                    try { res.write(`data: ${JSON.stringify({ error: { message } })}\n\n`); res.write('data: [DONE]\n\n'); res.end(); } catch { try { res.end(); } catch { } }
                } else {
                    sendError(res, 500, message);
                }
            };

            const answerSingle = async (item, input, requested, extraFields = {}) => {
                const stream = wantStream && item.provider === 'gemini' ? openStream(res, item.provider) : null;
                const result = await queryProvider(item.provider, input, callOptions(item, requested, { onChunk: stream ? stream.chunk : null }));
                if (stream) return stream.finish(result.text);
                if (wantStream) return sendStreamResponse(res, result.text, item.provider);
                return sendJSON(res, 200, { ...formatChatResponse(result, item.provider, inputText(input)), ...extraFields });
            };

            const answerMany = async (items, input, extraFields = {}) => {
                const multi = await queryMultiple(items, input, {
                    filePath, byokKey, thinkingLevel, signal: tracker.signal, requestIdFor: tracker.idFor,
                });
                return sendJSON(res, 200, { ...formatAllResponse(multi), ...extraFields });
            };

            async function run(prompt, defaultModel, extraFields = {}) {
                const requested = chooseModel(defaultModel);
                const r = resolveModels(requested, byokKey);
                if (r.mode === 'error') return sendError(res, 404, r.error, 'model_not_found');
                const items = itemsOf(r);
                try {
                    if (r.mode === 'single') return await answerSingle(items[0], prompt, requested, extraFields);
                    return await answerMany(items, prompt, extraFields);
                } catch (e) {
                    return fail(e);
                }
            }

            if (fn === 'ddg_search' || (fn === 'search' && String(body.engine || '').toLowerCase() === 'duckduckgo')) {
                const query = extractMessage(body);
                if (!query) return sendError(res, 400, 'message required');
                try {
                    const results = await searchDDG(query, { maxResults: body.maxResults || 8 });
                    const engine = results.engine || 'duckduckgo';
                    return sendJSON(res, 200, { id: `proxima-${Date.now()}`, object: 'chat.completion', model: engine, choices: [{ index: 0, message: { role: 'assistant', content: formatResultsMarkdown(results) }, finish_reason: 'stop' }], proxima: { function: 'ddg_search', engine, query, totalResults: results.totalResults, searchTimeMs: results.searchTimeMs, results: results.results } });
                } catch (e) { return sendError(res, 500, `Search failed: ${e.message}`); }
            }

            if (fn === 'search') {
                const q = body.query || extractMessage(body);
                if (!q) return sendError(res, 400, 'message or query required');
                return run(q, 'perplexity', { function: 'search' });
            }

            if (fn === 'translate') {
                const text = body.text || extractMessage(body);
                const to = body.to || body.targetLanguage;
                if (!text) return sendError(res, 400, 'message or text required');
                if (!to) return sendError(res, 400, '"to" field required');
                const from = body.from || body.sourceLanguage || '';
                return run(`Translate the following${from ? ` from ${from}` : ''} to ${to}. Only output the translation:\n\n${text}`, 'auto', { function: 'translate', original: text, to });
            }

            if (fn === 'brainstorm') {
                const topic = body.topic || extractMessage(body);
                if (!topic) return sendError(res, 400, 'message or topic required');
                return run(`Brainstorm creative ideas for: ${topic}\n\nProvide diverse, practical suggestions.`, 'auto', { function: 'brainstorm', topic });
            }

            if (fn === 'code') {
                const action = body.action || 'generate';
                const lang = body.language || '';
                const code = body.code || (action !== 'generate' ? extractMessage(body) : null);
                let prompt;
                switch (action) {
                    case 'generate': { const desc = body.description || extractMessage(body); if (!desc) return sendError(res, 400, 'description required'); prompt = `Generate ${lang || 'JavaScript'} code:\n${desc}\n\nProvide clean, production-ready code.`; break; }
                    case 'review': if (!code) return sendError(res, 400, 'code required'); prompt = `Review this ${lang} code for bugs, performance, security:\n\`\`\`${lang}\n${code}\n\`\`\``; break;
                    case 'debug': if (!code && !body.error) return sendError(res, 400, 'code or error required'); prompt = 'Debug:\n'; if (code) prompt += `\`\`\`${lang}\n${code}\n\`\`\`\n`; if (body.error) prompt += `Error: ${body.error}\n`; prompt += 'Identify the bug, explain, and fix.'; break;
                    case 'explain': if (!code) return sendError(res, 400, 'code required'); prompt = `Explain this ${lang} code:\n\`\`\`${lang}\n${code}\n\`\`\``; break;
                    default: return sendError(res, 400, `Unknown action: ${action}`);
                }
                return run(prompt, 'claude', { function: 'code', action });
            }

            if (fn === 'analyze') {
                const url = body.url; const content = url || extractMessage(body);
                if (!content) return sendError(res, 400, 'message, url, or content required');
                const prompt = url ? `Analyze this URL: ${url}${body.question ? `\nQuestion: ${body.question}` : ''}${body.focus ? `\nFocus: ${body.focus}` : ''}` : `Analyze: ${content}${body.question ? `\nQuestion: ${body.question}` : ''}`;
                return run(prompt, url ? 'perplexity' : 'auto', { function: 'analyze' });
            }

            if (fn === 'security_audit') {
                const code = body.code || extractMessage(body);
                if (!code) return sendError(res, 400, 'code required');
                const prompt = `You are a senior security engineer. Perform a thorough security audit of this code${body.language ? ` (${body.language})` : ''}.\n\nCODE:\n${code}\n\nCheck for: injection, auth flaws, data exposure, input validation, crypto issues, config problems.\n\nFor each: Severity (CRITICAL/HIGH/MEDIUM/LOW), Location, Description, Fix.\nEnd with security score (0-100).`;
                return run(prompt, 'claude', { function: 'security_audit' });
            }

            if (fn === 'debate') {
                const topic = body.topic || extractMessage(body);
                if (!topic) return sendError(res, 400, 'topic required');
                const sides = Math.min(Math.max(parseInt(body.sides, 10) || 2, 2), DEBATE_STANCES.length);
                const r2 = resolveModels(body.model || 'all', byokKey);
                if (r2.mode === 'error') return sendError(res, 404, r2.error, 'model_not_found');
                const debaters = itemsOf(r2).slice(0, sides);
                if (debaters.length < 2) return run(`Debate from ${sides} perspectives:\n\nTopic: ${topic}`, 'auto', { function: 'debate', topic });

                const results = {}, timings = {};
                await Promise.all(debaters.map(async (item, i) => {
                    const stance = DEBATE_STANCES[i];
                    try {
                        const r = await queryProvider(item.provider, `You are debating. Position: ${stance}.\n\nTopic: ${topic}\n\nPresent strongest arguments.`, callOptions(item, body.model, { fallbackEngine: 'latest', conversationId: null }));
                        results[item.label] = { stance, response: r.text };
                        timings[item.label] = r.responseTimeMs;
                    } catch (e) { results[item.label] = { stance, error: e.message }; }
                }));
                if (res.destroyed) return;
                return sendJSON(res, 200, { id: `proxima-${Date.now()}`, object: 'chat.completion', model: 'debate', topic, perspectives: results, timings, proxima: { function: 'debate', providers: debaters.map((d) => d.label) } });
            }

            if (fn === 'scrape') {
                const url = body.url || extractMessage(body);
                if (!url) return sendError(res, 400, 'url required');
                try {
                    const result = await scrapeUrl(url, { timeout: body.timeout || 15000 });
                    return sendJSON(res, 200, { id: `proxima-${Date.now()}`, object: 'chat.completion', model: 'scraper', choices: [{ index: 0, message: { role: 'assistant', content: result.markdown }, finish_reason: 'stop' }], proxima: { function: 'scrape', url: result.url, statusCode: result.statusCode, metadata: result.metadata } });
                } catch (e) { return sendError(res, 500, `Scrape failed: ${e.message}`); }
            }

            if (fn === 'crew') {
                const task = extractMessage(body);
                if (!task) return sendError(res, 400, 'message required');
                const custom = body.agents !== undefined && body.agents !== null;
                const agents = custom ? body.agents : DEFAULT_CREW;
                if (!Array.isArray(agents)) {
                    return sendError(res, 400, '"agents" must be an array.');
                }
                if (agents.length === 0) {
                    return sendError(res, 400, '"agents" must contain at least one agent.');
                }
                if (agents.length > MAX_CREW_AGENTS) {
                    return sendError(res, 400, `Too many crew agents (${agents.length}); max ${MAX_CREW_AGENTS}.`);
                }
                const crewResults = {}, crewTimings = {};
                let prev = task;
                let finalText = null;
                for (let i = 0; i < agents.length; i++) {
                    if (tracker.signal.aborted) break;
                    const agent = agents[i] && typeof agents[i] === 'object' ? agents[i] : {};
                    const baseRole = typeof agent.role === 'string' && agent.role.trim() ? agent.role.trim() : `Agent ${i + 1}`;
                    const role = crewResults[baseRole] ? `${baseRole} (${i + 1})` : baseRole;
                    let wanted = agent.model || 'auto';
                    if (!custom && !enabledNow().includes(wanted)) wanted = 'auto';
                    const ra = resolveModels(wanted, byokKey);
                    const item = ra.mode === 'error' ? null : itemsOf(ra)[0];
                    if (!item) { crewResults[role] = { error: `${agent.model || 'auto'} not available` }; continue; }
                    const prompt = `You are a ${baseRole}. ${agent.instruction || ''}\n\nTASK: ${task}\n\n${prev !== task ? `PREVIOUS OUTPUT:\n${prev}\n\n` : ''}`;
                    try {
                        const r = await queryProvider(item.provider, prompt, callOptions(item, wanted, { fallbackEngine: 'latest', conversationId: null }));
                        crewResults[role] = { provider: item.provider, response: r.text, responseTimeMs: r.responseTimeMs };
                        crewTimings[role] = r.responseTimeMs;
                        prev = r.text;
                        finalText = r.text;
                    } catch (e) { crewResults[role] = { provider: item.provider, error: e.message }; }
                }
                if (res.destroyed) return;
                if (finalText === null) {
                    const reasons = Object.entries(crewResults).map(([role, r]) => `${role}: ${r.error || 'no answer'}`).join('; ');
                    return sendError(res, 500, `Every crew agent failed. ${reasons}`);
                }
                return sendJSON(res, 200, { id: `proxima-${Date.now()}`, object: 'chat.completion', model: 'crew', choices: [{ index: 0, message: { role: 'assistant', content: finalText }, finish_reason: 'stop' }], proxima: { function: 'crew', task, agents: Object.keys(crewResults), pipeline: crewResults, timings: crewTimings, totalTimeMs: Object.values(crewTimings).reduce((a, b) => a + b, 0) } });
            }

            const modelInput = chooseModel('auto');
            const resolved = resolveModels(modelInput, byokKey);
            if (resolved.mode === 'error') return sendError(res, 404, resolved.error, 'model_not_found');
            const items = itemsOf(resolved);

            if (body.tools && Array.isArray(body.tools) && body.tools.length > 0) {
                try {
                    let item = resolved.mode === 'single' ? items[0] : null;
                    if (!item) {
                        const best = pickBestProvider();
                        item = best ? { label: best, provider: best, gemini: null, chatgpt: null, byokModelId: null } : null;
                    }
                    if (!item) return sendError(res, 503, 'No provider available');
                    const provider = item.provider;

                    const isByokActive = !!(byokKey || (byok.keys.isEnabled() ? byok.keys.getKey(provider) : null));

                    if (isByokActive) {
                        let history = Array.isArray(body.messages) && body.messages.length > 0 ? body.messages : null;
                        if (!history) {
                            const single = extractMessage(body);
                            if (!single) return sendError(res, 400, 'No message provided');
                            history = [{ role: 'user', content: single }];
                        }
                        if (TOOL_DEBUG) console.log('[TOOL-CALL/BYOK] Native Tool Calling | Provider:', provider, '| Tools:', body.tools.length);
                        const result = await queryProvider(provider, history, callOptions(item, modelInput, { tools: body.tools }));

                        if (result.toolCalls && result.toolCalls.length > 0) {
                            if (TOOL_DEBUG) console.log('[TOOL-CALL/BYOK] [OK] Native tool_calls, count:', result.toolCalls.length);
                            if (wantStream) {
                                sendStreamToolCallResponse(res, result.toolCalls, provider);
                            } else {
                                sendJSON(res, 200, formatToolCallResponse(result.toolCalls, provider, result.responseTimeMs));
                            }
                        } else {
                            if (TOOL_DEBUG) console.log('[TOOL-CALL/BYOK] [FAIL] No native tool calls returned, sending as text');
                            if (wantStream) sendStreamResponse(res, result.text, provider);
                            else sendJSON(res, 200, formatChatResponse(result, provider, inputText(history)));
                        }
                    } else {
                        const toolPrompt = buildToolCallingPrompt(body);
                        if (!toolPrompt) return sendError(res, 400, 'No message provided');
                        if (TOOL_DEBUG) console.log('[TOOL-CALL/Legacy] Provider:', provider, '| Tools:', body.tools.length);
                        const result = await queryProvider(provider, toolPrompt, callOptions(item, modelInput));
                        if (TOOL_DEBUG) console.log('[TOOL-CALL/Legacy] Response text (first 300):', JSON.stringify(result.text?.slice(0, 300)));
                        const parsed = body.tool_choice === 'none'
                            ? { isToolCall: false, toolCalls: null, text: result.text }
                            : parseToolCallResponse(result.text, declaredToolNames(body.tools));
                        if (TOOL_DEBUG) console.log('[TOOL-CALL/Legacy] Parsed:', parsed.isToolCall, '| toolCalls:', parsed.toolCalls?.length || 0);
                        if (parsed.isToolCall) {
                            if (TOOL_DEBUG) console.log('[TOOL-CALL/Legacy] [OK] Returning tool_calls to client, stream:', wantStream);
                            if (wantStream) {
                                sendStreamToolCallResponse(res, parsed.toolCalls, provider);
                            } else {
                                sendJSON(res, 200, formatToolCallResponse(parsed.toolCalls, provider, result.responseTimeMs));
                            }
                        } else {
                            if (TOOL_DEBUG) console.log('[TOOL-CALL/Legacy] [FAIL] No tool call detected, returning as text');
                            if (wantStream) sendStreamResponse(res, result.text, provider);
                            else sendJSON(res, 200, formatChatResponse(result, provider, toolPrompt));
                        }
                    }
                } catch (e) { console.error('[TOOL-CALL] Error:', e.message); fail(e); }
                return;
            }

            const message = extractMessage(body);
            if (!message) return sendError(res, 400, 'No message provided');
            const input = Array.isArray(body.messages) && body.messages.length > 0 ? body.messages : message;
            try {
                if (resolved.mode === 'single') await answerSingle(items[0], input, modelInput);
                else await answerMany(items, input);
            } catch (e) {
                fail(e);
            }
            return;
        }

        if (method === 'GET' && pathname === `${API_PREFIX}/models`) {
            const isByokMode = byok.keys.isEnabled();
            const enabled = getEnabled();
            const models = [];

            if (isByokMode) {
                for (const p of enabled) {
                    const providerModels = byok.keys.getModels(p);
                    if (providerModels.length > 0) {
                        for (const m of providerModels) {
                            models.push({
                                id: m.id,
                                object: 'model',
                                created: Math.floor(Date.now() / 1000),
                                owned_by: 'proxima',
                                provider: p,
                                status: m.enabled ? 'enabled' : 'disabled',
                            });
                        }
                    } else {
                        models.push({
                            id: p,
                            object: 'model',
                            created: Math.floor(Date.now() / 1000),
                            owned_by: 'proxima',
                            provider: p,
                            status: 'enabled',
                            selectedModel: byok.keys.getSelectedModel(p) || byok.models.DEFAULT_MODELS[p] || p,
                        });
                    }
                }

                byok.keys.KNOWN_PROVIDERS.filter(p => !enabled.includes(p)).forEach(p =>
                    models.push({ id: p, object: 'model', owned_by: 'proxima', status: 'disabled' })
                );
            } else {
                for (const p of enabled) {
                    models.push({
                        id: p,
                        object: 'model',
                        created: Math.floor(Date.now() / 1000),
                        owned_by: 'proxima',
                        status: 'enabled',
                        aliases: Object.entries(MODEL_ALIASES).filter(([_, v]) => v === p).map(([k]) => k).filter(k => k !== p),
                    });
                }
                ['chatgpt', 'claude', 'gemini', 'perplexity'].filter(p => !enabled.includes(p)).forEach(p =>
                    models.push({ id: p, object: 'model', owned_by: 'proxima', status: 'disabled' })
                );
            }

            if (enabled.includes('gemini')) {
                let discoveredGeminiModels = [];
                if (handleMCPRequest && !isByokMode) {
                    try {
                        const mRes = await handleMCPRequest({ action: 'getProviderModels', provider: 'gemini' });
                        if (mRes && mRes.success && Array.isArray(mRes.models)) {
                            discoveredGeminiModels = mRes.models;
                        }
                    } catch (_) {}
                }

                if (discoveredGeminiModels.length > 0) {
                    const hasAuto = discoveredGeminiModels.some(m => m.slug === 'auto' || m.id === 'gemini:auto');
                    if (!hasAuto) {
                        models.push({ id: 'gemini:auto', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'Auto (Best available Gemini model)', thinking_levels: ['default', 'low', 'medium', 'high'] });
                    }
                    for (const m of discoveredGeminiModels) {
                        const mid = m.id && m.id.startsWith('gemini:') ? m.id : `gemini:${m.slug || m.id}`;
                        models.push({
                            id: mid,
                            object: 'model',
                            owned_by: 'proxima',
                            status: m.hasError ? 'degraded' : 'enabled',
                            description: m.displayName || m.name || m.slug,
                            tags: m.tags || (m.tag ? [m.tag] : []),
                            thinking_levels: m.thinking_levels || ['default', 'low', 'medium', 'high']
                        });
                    }
                } else {
                    models.push({ id: 'gemini:auto', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'Gemini Auto engine' });
                    models.push({ id: 'gemini:latest', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'Gemini 3.5 Flash-Lite' });
                    models.push({ id: 'gemini:flash', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'Gemini 3.8 Flash' });
                    models.push({ id: 'gemini:pro', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'Gemini 3.1 Pro' });
                    models.push({ id: 'gemini:argon', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'Gemini 4 Argon' });
                }
            }

            if (enabled.includes('chatgpt')) {
                let discoveredChatgptModels = [];
                if (handleMCPRequest && !isByokMode) {
                    try {
                        const mRes = await handleMCPRequest({ action: 'getProviderModels', provider: 'chatgpt' });
                        if (mRes && mRes.success && Array.isArray(mRes.models)) {
                            discoveredChatgptModels = mRes.models;
                        }
                    } catch (_) {}
                }

                if (discoveredChatgptModels.length > 0) {
                    const hasAuto = discoveredChatgptModels.some(m => m.slug === 'auto' || m.id === 'chatgpt:auto');
                    if (!hasAuto) {
                        models.push({ id: 'chatgpt:auto', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'Auto (Fastest 5.6+ Mini)' });
                    }
                    for (const m of discoveredChatgptModels) {
                        const mid = m.id && m.id.startsWith('chatgpt:') ? m.id : `chatgpt:${m.slug || m.id}`;
                        models.push({
                            id: mid,
                            object: 'model',
                            owned_by: 'proxima',
                            status: m.hasError ? 'degraded' : 'enabled',
                            description: m.displayName || m.name || m.slug,
                            tags: m.tags || (m.tag ? [m.tag] : [])
                        });
                    }
                } else {
                    models.push({ id: 'chatgpt:auto', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'ChatGPT Auto/Default model' });
                    models.push({ id: 'chatgpt:thinking', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'ChatGPT Thinking / Reasoning model' });
                    models.push({ id: 'chatgpt:instant', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'ChatGPT Instant model' });
                    models.push({ id: 'chatgpt:mini', object: 'model', owned_by: 'proxima', status: 'enabled', description: 'ChatGPT Lightweight Mini model' });
                }
            }

            models.push({ id: 'auto', object: 'model', owned_by: 'proxima', status: enabled.length > 0 ? 'enabled' : 'disabled', description: 'Auto-picks best available' });
            return sendJSON(res, 200, { object: 'list', mode: isByokMode ? 'api' : 'session', data: models });
        }

        if (method === 'GET' && pathname === `${API_PREFIX}/functions`) {
            const functions = [
                {
                    function: null,
                    name: 'chat',
                    description: 'Default chat completion. Omit the "function" field to chat with a model.',
                    fields: { model: 'auto|claude|chatgpt|gemini|perplexity|all (or array of models)', message: 'string (or use messages[])', stream: 'boolean (optional)', filePath: 'local file path for multimodal/Gemini routing (optional)' }
                },
                {
                    function: 'search',
                    name: 'Web search',
                    description: 'AI web search (defaults to Perplexity). Set engine:"duckduckgo" to route to ddg_search.',
                    fields: { query: 'string (or message)', engine: '"duckduckgo" for direct results (optional)', model: 'provider override (optional)' }
                },
                {
                    function: 'translate',
                    name: 'Translate',
                    description: 'Translate text into a target language.',
                    fields: { text: 'string (or message)', to: 'target language (required)', from: 'source language (optional)' }
                },
                {
                    function: 'brainstorm',
                    name: 'Brainstorm',
                    description: 'Generate diverse, practical ideas for a topic.',
                    fields: { topic: 'string (or message)', model: 'provider override (optional)' }
                },
                {
                    function: 'code',
                    name: 'Code assistant',
                    description: 'Generate, review, debug, or explain code (defaults to Claude).',
                    fields: { action: 'generate|review|debug|explain (default generate)', description: 'for generate (or message)', code: 'for review/debug/explain', error: 'for debug (optional)', language: 'programming language (optional)' }
                },
                {
                    function: 'analyze',
                    name: 'Analyze',
                    description: 'Analyze a URL or text content. URLs route to Perplexity.',
                    fields: { url: 'URL to analyze (optional)', message: 'text/content (or content)', question: 'specific question (optional)', focus: 'focus area (optional)' }
                },
                {
                    function: 'security_audit',
                    name: 'Security audit',
                    description: 'Senior-engineer security review of code with severity ratings and a 0-100 score (defaults to Claude).',
                    fields: { code: 'string (or message)', language: 'programming language (optional)' }
                },
                {
                    function: 'debate',
                    name: 'Multi-AI debate',
                    description: 'Have multiple providers argue distinct stances on a topic.',
                    fields: { topic: 'string (or message)', sides: 'number of perspectives, default 2', model: 'providers to use, default "all" (or array)' }
                },
                {
                    function: 'scrape',
                    name: 'Scrape URL',
                    description: 'Fetch a URL and return clean markdown (no provider call).',
                    fields: { url: 'string (or message)', timeout: 'ms, default 15000 (optional)' }
                },
                {
                    function: 'ddg_search',
                    name: 'DuckDuckGo search',
                    description: 'Direct DuckDuckGo results, no AI provider call.',
                    fields: { message: 'query string (or query)', maxResults: 'number, default 8 (optional)' }
                },
                {
                    function: 'crew',
                    name: 'Multi-agent crew',
                    description: 'Run a sequential multi-agent pipeline (role-based); each agent feeds the next.',
                    fields: { message: 'task string', agents: 'array of { role, model, instruction } (optional, defaults to Researcher→Writer→Reviewer)' }
                }
            ];
            return sendJSON(res, 200, {
                object: 'list',
                endpoint: `${API_PREFIX}/chat/completions`,
                method: 'POST',
                description: 'All functions are invoked via POST /v1/chat/completions using the "function" field.',
                data: functions
            });
        }

        if (method === 'GET' && pathname === `${API_PREFIX}/stats`) return sendJSON(res, 200, { ...getFormattedStats(), timestamp: new Date().toISOString() });

        if (method === 'POST' && pathname === `${API_PREFIX}/conversations/new`) {
            const requested = (body && (body.provider || body.model)) || null;
            if (!requested) {
                return sendError(res, 400, 'A "provider" (or "model") is required: chatgpt, claude, gemini, or perplexity.');
            }
            const target = pickBestProvider(requested);
            if (!target) {
                return sendError(res, 400, `Unknown or disabled provider: ${requested}`);
            }
            if (typeof handleMCPRequest !== 'function') return sendError(res, 503, 'Proxima is still starting. Try again in a moment.');
            try { const r = await handleMCPRequest({ action: 'newConversation', provider: target, data: {} }); return sendJSON(res, 200, { success: true, provider: target, result: r }); }
            catch (e) { return sendError(res, 500, e.message); }
        }

        if (method === 'GET' && (pathname === `${API_PREFIX}/openapi.json` || pathname === '/openapi.json')) {
            try { return sendJSON(res, 200, JSON.parse(fs.readFileSync(require('path').join(__dirname, '..', '..', 'docs', 'openapi.json'), 'utf8'))); }
            catch (e) { return sendError(res, 500, 'OpenAPI spec not found'); }
        }

        if (method === 'POST' && pathname.startsWith('/api/ask/')) {
            const message = extractMessage(body);
            if (!message) return sendError(res, 400, 'message required');
            let name = '';
            try { name = decodeURIComponent(pathname.slice('/api/ask/'.length)).replace(/\/+$/, '').trim(); }
            catch { return sendError(res, 400, 'Malformed model name.'); }
            const rr = resolveModels(name || 'auto', body._byokKey || null);
            if (rr.mode === 'error') return sendError(res, 503, rr.error);
            const tracker = trackRequest(res, handleMCPRequest);
            try {
                if (rr.mode !== 'single') {
                    const r = await queryMultiple(itemsOf(rr), message, { byokKey: body._byokKey || null, signal: tracker.signal, requestIdFor: tracker.idFor });
                    return sendJSON(res, 200, { success: true, responses: r.results, timings: r.timings });
                }
                const it = itemsOf(rr)[0];
                const r = await queryProvider(it.provider, message, {
                    gemini: it.gemini, chatgpt: it.chatgpt, byokModelId: it.byokModelId, conversationId,
                    byokKey: body._byokKey || null, requestId: tracker.idFor(it.provider), signal: tracker.signal,
                });
                return sendJSON(res, 200, { success: true, provider: it.provider, response: r.text, responseTimeMs: r.responseTimeMs });
            } catch (e) {
                if (res.destroyed) return;
                return sendError(res, 500, e.message);
            }
        }

        if (method === 'GET' && pathname === '/api/status') {
            const r = typeof handleMCPRequest === 'function'
                ? await Promise.resolve().then(() => handleMCPRequest({ action: 'getStatus', provider: 'all', data: {} })).catch(() => ({}))
                : {};
            const resolvedPort = (typeof getBoundPort === 'function' ? getBoundPort() : null)
                || (res && res.socket && typeof res.socket.localPort === 'number' ? res.socket.localPort : null)
                || null;
            return sendJSON(res, 200, {
                success: true,
                server: 'Proxima API',
                version: VERSION,
                port: resolvedPort,
                enabledProviders: getEnabled(),
                providers: (r && r.providers) || {},
                stats: getFormattedStats()
            });
        }

        if (method === 'GET' && (pathname === '/' || pathname === '/docs')) { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end(getDocsPage(getEnabled, getFormattedStats)); }
        if (method === 'GET' && pathname === '/cli') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end(getCLIDocsPage()); }
        if (method === 'GET' && (pathname === '/ws' || pathname === '/websocket')) { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end(getWSDocsPage()); }
        if (method === 'GET' && pathname === '/api-key') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end(getAPIKeyPage(loadApiKey)); }

        if (method === 'GET' && pathname === `${API_PREFIX}/byok/keys`) {
            return sendJSON(res, 200, { providers: byok.keys.getStatus(), enabled: byok.keys.isEnabled() });
        }

        if (method === 'POST' && pathname === `${API_PREFIX}/byok/keys`) {
            const { provider, key } = body;
            if (!provider || !key) return sendError(res, 400, '"provider" and "key" are required.');
            try {
                const saved = byok.keys.saveKey(provider, key) || {};
                return sendJSON(res, 200, { success: true, provider, message: `BYOK key saved for ${provider}.`, ...(saved.warning ? { warning: saved.warning } : {}) });
            } catch (e) {
                return sendError(res, 400, e.message);
            }
        }

        if (method === 'DELETE' && (pathname.startsWith(`${API_PREFIX}/byok/keys/`) || pathname === `${API_PREFIX}/byok/keys`)) {
            const raw = pathname.startsWith(`${API_PREFIX}/byok/keys/`)
                ? pathname.slice(`${API_PREFIX}/byok/keys/`.length).replace(/\/+$/, '')
                : '';
            let provider = '';
            try { provider = decodeURIComponent(raw).trim(); } catch { return sendError(res, 400, 'Malformed provider identifier.'); }
            if (!provider) return sendError(res, 400, 'Provider identifier is required.');
            try {
                byok.keys.removeKey(provider);
                return sendJSON(res, 200, { success: true, provider, message: `BYOK key removed for ${provider}.` });
            } catch (e) {
                return sendError(res, 400, e.message);
            }
        }

        if (method === 'GET' && pathname === `${API_PREFIX}/byok/enabled`) {
            return sendJSON(res, 200, { enabled: byok.keys.isEnabled() });
        }

        if (method === 'POST' && pathname === `${API_PREFIX}/byok/enabled`) {
            const { enabled } = body;
            if (typeof enabled !== 'boolean') return sendError(res, 400, '"enabled" (boolean) is required.');
            try {
                byok.keys.setEnabled(enabled);
                return sendJSON(res, 200, { success: true, enabled: byok.keys.isEnabled() });
            } catch (e) {
                return sendError(res, 500, e.message);
            }
        }

        if (method === 'POST' && pathname === `${API_PREFIX}/byok/test`) {
            const { provider, key } = body;
            if (!provider || !key) return sendError(res, 400, '"provider" and "key" are required.');
            try {
                const result = await byok.callProvider(provider, key, 'Say "hello" in one word.', {});
                return sendJSON(res, 200, { success: true, provider, response: String(result.text || '').slice(0, 100), responseTimeMs: result.responseTimeMs });
            } catch (e) {
                return sendJSON(res, 200, { success: false, provider, error: e.message });
            }
        }

        if (method === 'GET' && pathname === `${API_PREFIX}/byok/models`) {
            const enabled = byok.keys.isEnabled();
            const status = byok.keys.getStatus();
            const providers = [];
            const models = [];

            if (enabled) {
                const PROVIDER_NAMES = {
                    chatgpt: 'OpenAI', claude: 'Anthropic', gemini: 'Gemini AI',
                    perplexity: 'Perplexity', deepseek: 'DeepSeek', groq: 'Groq',
                    xai: 'xAI (Grok)', openrouter: 'OpenRouter', together: 'Together AI',
                    fireworks: 'Fireworks', mistral: 'Mistral', nvidia: 'NVIDIA NIM',
                };

                for (const [provider, info] of Object.entries(status)) {
                    if (info.configured) {
                        const modelList = byok.keys.getModels(provider);
                        const defaultModel = byok.keys.getSelectedModel(provider) || byok.models.DEFAULT_MODELS[provider] || provider;
                        const providerName = PROVIDER_NAMES[provider] || provider;

                        providers.push({
                            id: provider,
                            name: providerName,
                            defaultModel,
                            models: modelList,
                        });

                        const enabledModels = modelList.filter(m => m.enabled !== false);
                        if (enabledModels.length > 0) {
                            for (const m of enabledModels) {
                                models.push({
                                    id: `${provider}@${m.id}`,
                                    name: providerName,
                                    model: m.id,
                                });
                            }
                        } else {
                            models.push({
                                id: provider,
                                name: providerName,
                                model: defaultModel,
                            });
                        }
                    }
                }
            }

            return sendJSON(res, 200, { enabled, providers, models });
        }

        if (method === 'POST' && pathname === `${API_PREFIX}/byok/models/add`) {
            const { provider, model } = body;
            if (!provider || !model) return sendError(res, 400, '"provider" and "model" are required.');
            try {
                const added = byok.keys.addModel(provider, model);
                return sendJSON(res, 200, { success: true, added, provider, model });
            } catch (e) {
                return sendJSON(res, 400, { success: false, error: e.message });
            }
        }

        if (method === 'POST' && pathname === `${API_PREFIX}/byok/models/remove`) {
            const { provider, model } = body;
            if (!provider || !model) return sendError(res, 400, '"provider" and "model" are required.');
            try {
                byok.keys.removeModel(provider, model);
                return sendJSON(res, 200, { success: true, provider, model });
            } catch (e) {
                return sendJSON(res, 400, { success: false, error: e.message });
            }
        }

        if (method === 'POST' && pathname === `${API_PREFIX}/byok/models/toggle`) {
            const { provider, model, enabled: toggleEnabled } = body;
            if (!provider || !model || typeof toggleEnabled !== 'boolean') return sendError(res, 400, '"provider", "model", and "enabled" (boolean) are required.');
            try {
                byok.keys.toggleModel(provider, model, toggleEnabled);
                return sendJSON(res, 200, { success: true, provider, model, enabled: toggleEnabled });
            } catch (e) {
                return sendJSON(res, 400, { success: false, error: e.message });
            }
        }

        sendError(res, 404, `Not found: ${method} ${pathname}`);
    };
}

module.exports = { createRouteHandler };
