// Proxima — Web Search (DuckDuckGo, with Bing as backup).

const https = require('https');
const { URL } = require('url');

const { _resolveSafe, decodeEntities } = require('./web-scraper.cjs');

const ENGINE_LABELS = { duckduckgo: 'DuckDuckGo', bing: 'Bing' };
const USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';

class SearchBlockedError extends Error {}

function cleanText(html) {
    return decodeEntities(String(html || '').replace(/<br\s*\/?>/gi, ' ').replace(/<[^>]*>/g, ''))
        .replace(/\s+/g, ' ').trim();
}

function unwrapDuckUrl(href) {
    let url = decodeEntities(href || '');
    if (url.startsWith('//')) url = 'https:' + url;
    const m = url.match(/[?&]uddg=([^&]+)/);
    if (m) {
        try { url = decodeURIComponent(m[1]); } catch { /* keep as is */ }
    }
    return url;
}

function unwrapBingUrl(href) {
    const url = decodeEntities(href || '');
    const m = url.match(/[?&]u=a1([^&]+)/);
    if (!m) return url;
    try {
        const b64 = m[1].replace(/-/g, '+').replace(/_/g, '/');
        const decoded = Buffer.from(b64 + '='.repeat((4 - (b64.length % 4)) % 4), 'base64').toString('utf8');
        return decoded.startsWith('http') ? decoded : url;
    } catch {
        return url;
    }
}

function hrefOf(tag) {
    const m = tag.match(/\bhref\s*=\s*(["'])(.*?)\1/i);
    return m ? m[2] : '';
}

// A snippet is searched for only up to the next title, so results never share one.
function collect(html, titleRx, snippetRx, unwrap, max) {
    const titles = [...html.matchAll(titleRx)];
    const results = [];
    for (let i = 0; i < titles.length && results.length < max; i++) {
        const tag = titles[i][0];
        const url = unwrap(hrefOf(tag));
        if (!/^https?:\/\//i.test(url) || /duckduckgo\.com\/y\.js/i.test(url)) continue;
        const title = cleanText(titles[i][1]);
        if (!title) continue;
        const from = titles[i].index + tag.length;
        const to = i + 1 < titles.length ? titles[i + 1].index : html.length;
        const snip = html.slice(from, to).match(snippetRx);
        results.push({ position: results.length + 1, title, url, snippet: snip ? cleanText(snip[1]) : '' });
    }
    return results;
}

function parseDDGResults(html, max = 8) {
    return collect(
        html,
        /<a\b[^>]*class="[^"]*\bresult__a\b[^"]*"[^>]*>([\s\S]*?)<\/a>/gi,
        /<(?:a|div|td)\b[^>]*class="[^"]*\bresult__snippet\b[^"]*"[^>]*>([\s\S]*?)<\/(?:a|div|td)>/i,
        unwrapDuckUrl,
        max,
    );
}

function parseDDGLiteResults(html, max = 8) {
    return collect(
        html,
        /<a\b[^>]*class=["']result-link["'][^>]*>([\s\S]*?)<\/a>/gi,
        /<td\b[^>]*class=["']result-snippet["'][^>]*>([\s\S]*?)<\/td>/i,
        unwrapDuckUrl,
        max,
    );
}

function parseBingResults(html, max = 8) {
    const results = [];
    for (const block of html.split(/<li class="b_algo"/i).slice(1)) {
        if (results.length >= max) break;
        const h2 = block.match(/<h2[^>]*>\s*<a\b([^>]*)>([\s\S]*?)<\/a>/i);
        if (!h2) continue;
        const url = unwrapBingUrl(hrefOf(`<a ${h2[1]}>`));
        const title = cleanText(h2[2]);
        if (!title || !/^https?:\/\//i.test(url)) continue;
        const p = block.match(/<p\b[^>]*>([\s\S]*?)<\/p>/i);
        const snippet = p ? cleanText(p[1].replace(/<a\b[^>]*class="b_algoReadMore"[\s\S]*?<\/a>/gi, '')) : '';
        results.push({ position: results.length + 1, title, url, snippet });
    }
    return results;
}

function fetchPage(url, depth = 0) {
    const MAX_REDIRECTS = 5;
    const MAX_SIZE = 5 * 1024 * 1024;
    return _resolveSafe(url).then(({ parsed, address, family }) => new Promise((resolve, reject) => {
        const options = {
            host: address,
            family,
            servername: parsed.hostname,
            port: parsed.port || 443,
            path: parsed.pathname + parsed.search,
            method: 'GET',
            headers: {
                'Host': parsed.host,
                'User-Agent': USER_AGENT,
                'Accept': 'text/html,application/xhtml+xml,*/*',
                'Accept-Language': 'en-US,en;q=0.9',
                'Accept-Encoding': 'identity',
            },
            timeout: 10000,
        };

        const req = https.request(options, (res) => {
            if ([301, 302, 303, 307, 308].includes(res.statusCode) && res.headers.location) {
                res.resume();
                if (depth >= MAX_REDIRECTS) return reject(new Error('Too many redirects'));
                const nextUrl = res.headers.location.startsWith('http')
                    ? res.headers.location
                    : new URL(res.headers.location, url).href;
                return fetchPage(nextUrl, depth + 1).then(resolve, reject);
            }
            if (res.statusCode === 202 || res.statusCode === 429) {
                res.resume();
                return reject(new SearchBlockedError(`bot check (HTTP ${res.statusCode})`));
            }
            if (res.statusCode >= 400) {
                res.resume();
                return reject(new Error(`HTTP ${res.statusCode}`));
            }
            const chunks = [];
            let total = 0;
            res.on('data', c => {
                total += c.length;
                if (total > MAX_SIZE) {
                    req.destroy();
                    return reject(new Error(`Response too large (>${Math.round(MAX_SIZE / 1024 / 1024)}MB)`));
                }
                chunks.push(c);
            });
            res.on('end', () => {
                const html = Buffer.concat(chunks).toString('utf-8');
                if (html.includes('anomaly-modal') || html.includes('id="challenge-form"') || html.includes('action="/anomaly"')) {
                    return reject(new SearchBlockedError('bot check'));
                }
                resolve(html);
            });
        });
        req.on('error', e => reject(e));
        req.on('timeout', () => { req.destroy(); reject(new Error('timeout')); });
        req.end();
    }));
}

const SOURCES = [
    { engine: 'duckduckgo', url: (q) => `https://html.duckduckgo.com/html/?q=${q}`, parse: parseDDGResults },
    { engine: 'duckduckgo', url: (q) => `https://lite.duckduckgo.com/lite/?q=${q}`, parse: parseDDGLiteResults },
    { engine: 'bing', url: (q) => `https://www.bing.com/search?q=${q}&setlang=en`, parse: parseBingResults },
];

async function searchDDG(query, options = {}) {
    const maxResults = options.maxResults || 8;
    const startTime = Date.now();
    const q = encodeURIComponent(query);
    const problems = [];

    for (const source of SOURCES) {
        try {
            const results = source.parse(await fetchPage(source.url(q)), maxResults);
            if (results.length > 0) {
                return {
                    success: true,
                    engine: source.engine,
                    query,
                    results,
                    totalResults: results.length,
                    searchTimeMs: Date.now() - startTime,
                };
            }
            problems.push(`${ENGINE_LABELS[source.engine]}: no results`);
        } catch (e) {
            problems.push(`${ENGINE_LABELS[source.engine]}: ${e.message}`);
        }
    }
    if (problems.every((p) => p.endsWith('no results'))) {
        return { success: true, engine: 'duckduckgo', query, results: [], totalResults: 0, searchTimeMs: Date.now() - startTime };
    }
    throw new Error(`Web search is not available right now (${[...new Set(problems)].join('; ')}). Try again in a few minutes, or use deep_search.`);
}

function formatResultsMarkdown(searchResult) {
    const { query, results, searchTimeMs } = searchResult;
    const via = ENGINE_LABELS[searchResult.engine] || 'DuckDuckGo';
    let md = `# 🔍 Search Results: "${query}"\n\n`;
    md += `*${results.length} results in ${searchTimeMs}ms via ${via}*\n\n---\n\n`;

    for (const r of results) {
        md += `### ${r.position}. ${r.title}\n`;
        md += `🔗 ${r.url}\n\n`;
        if (r.snippet) md += `${r.snippet}\n\n`;
        md += `---\n\n`;
    }

    return md;
}

module.exports = { searchDDG, formatResultsMarkdown, parseDDGResults, parseDDGLiteResults, parseBingResults };
