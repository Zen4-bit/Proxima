// Proxima — BYOK Message Content Helpers.

'use strict';

const fs = require('fs');
const path = require('path');

const IMAGE_TYPES = Object.freeze({
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
    '.gif': 'image/gif', '.webp': 'image/webp',
});

function contentToText(content) {
    if (content == null) return '';
    if (typeof content === 'string') return content;
    if (Array.isArray(content)) {
        return content.map((part) => {
            if (typeof part === 'string') return part;
            if (!part || typeof part !== 'object') return '';
            if (part.type === 'text' || typeof part.text === 'string') return part.text || '';
            if (part.type === 'image_url' || part.type === 'image' || part.type === 'input_image') return '[image]';
            return '';
        }).filter(Boolean).join('\n');
    }
    if (typeof content === 'object' && typeof content.text === 'string') return content.text;
    try { return JSON.stringify(content); } catch { return String(content); }
}

function readAttachment(filePath, allowed = IMAGE_TYPES) {
    if (!filePath) return null;
    try {
        const mime = allowed[path.extname(filePath).toLowerCase()];
        if (!mime || !fs.existsSync(filePath)) return null;
        return { mime, data: fs.readFileSync(filePath).toString('base64') };
    } catch (e) {
        console.error('[BYOK] Could not read attached file:', e.message);
        return null;
    }
}

function _parseDataUrl(url) {
    const m = /^data:([^;,]+);base64,(.+)$/i.exec(url || '');
    return m ? { mime: m[1], data: m[2] } : null;
}

function _imageUrlOf(part) {
    if (!part || typeof part !== 'object') return null;
    if (part.type === 'image_url') return typeof part.image_url === 'string' ? part.image_url : part.image_url && part.image_url.url;
    if (part.type === 'input_image') return part.image_url || part.url || null;
    return null;
}

function _asParts(content) {
    if (Array.isArray(content)) return content;
    return [{ type: 'text', text: contentToText(content) }];
}

function toOpenAIContent(content, filePath) {
    const parts = _asParts(content).map((p) => (typeof p === 'string' ? { type: 'text', text: p } : p));
    const file = readAttachment(filePath);
    if (file) parts.push({ type: 'image_url', image_url: { url: `data:${file.mime};base64,${file.data}` } });
    return parts;
}

function toAnthropicContent(content, filePath) {
    const blocks = [];
    const file = readAttachment(filePath);
    if (file) blocks.push({ type: 'image', source: { type: 'base64', media_type: file.mime, data: file.data } });
    if (typeof content === 'string') {
        blocks.push({ type: 'text', text: content });
        return blocks;
    }
    for (const part of _asParts(content)) {
        if (typeof part === 'string') { blocks.push({ type: 'text', text: part }); continue; }
        if (!part || typeof part !== 'object') continue;
        if (part.type === 'text') { blocks.push({ type: 'text', text: part.text || '' }); continue; }
        if (part.type === 'image' || part.type === 'tool_use' || part.type === 'tool_result' || part.type === 'document') {
            blocks.push(part);
            continue;
        }
        const url = _imageUrlOf(part);
        if (url) {
            const data = _parseDataUrl(url);
            blocks.push(data
                ? { type: 'image', source: { type: 'base64', media_type: data.mime, data: data.data } }
                : { type: 'image', source: { type: 'url', url } });
        }
    }
    return blocks;
}

const GEMINI_FILE_TYPES = Object.freeze({ ...IMAGE_TYPES, '.pdf': 'application/pdf' });

function toGeminiParts(content, filePath) {
    const parts = [];
    const file = readAttachment(filePath, GEMINI_FILE_TYPES);
    if (file) parts.push({ inlineData: { mimeType: file.mime, data: file.data } });
    for (const part of _asParts(content)) {
        if (typeof part === 'string') { parts.push({ text: part }); continue; }
        if (!part || typeof part !== 'object') continue;
        if (part.type === 'text') { parts.push({ text: part.text || '' }); continue; }
        const url = _imageUrlOf(part);
        if (url) {
            const data = _parseDataUrl(url);
            parts.push(data ? { inlineData: { mimeType: data.mime, data: data.data } } : { text: `[image: ${url}]` });
        }
    }
    if (parts.length === 0) parts.push({ text: '' });
    return parts;
}

module.exports = {
    IMAGE_TYPES,
    contentToText,
    readAttachment,
    toOpenAIContent,
    toAnthropicContent,
    toGeminiParts,
};
