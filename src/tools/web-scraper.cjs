// Proxima — Web Scraper.
// Fetches a URL, validates safety via DNS/IP resolution, and parses HTML content to clean Markdown.

const https = require('https');
const http = require('http');
const dns = require('dns');
const { URL } = require('url');

function isPrivateIpv4(addr) {
    const parts = addr.split('.');
    if (parts.length !== 4) return true;
    const o = parts.map(n => (/^\d{1,3}$/.test(n) ? parseInt(n, 10) : NaN));
    if (o.some(n => Number.isNaN(n) || n < 0 || n > 255)) return true;
    const [a, b] = o;
    if (a === 0 || a === 10 || a === 127) return true;
    if (a === 172 && b >= 16 && b <= 31) return true;
    if (a === 192 && b === 168) return true;
    if (a === 169 && b === 254) return true;
    if (a === 100 && b >= 64 && b <= 127) return true;
    if (a === 192 && b === 0 && o[2] === 0) return true;
    if (a === 198 && (b === 18 || b === 19)) return true;
    if (a >= 224) return true;
    return false;
}

// Expands an IPv6 address to 8 numbers; an embedded IPv4 tail is converted too.
function ipv6Groups(addr) {
    let text = addr;
    const v4 = text.match(/^(.*:)(\d+\.\d+\.\d+\.\d+)$/);
    if (v4) {
        const o = v4[2].split('.').map(Number);
        text = v4[1] + ((o[0] << 8) | o[1]).toString(16) + ':' + ((o[2] << 8) | o[3]).toString(16);
    }
    const halves = text.split('::');
    if (halves.length > 2) return null;
    const head = halves[0] ? halves[0].split(':') : [];
    const tail = halves.length === 2 && halves[1] ? halves[1].split(':') : [];
    const fill = halves.length === 2 ? 8 - head.length - tail.length : 0;
    if (fill < 0) return null;
    const groups = [...head, ...Array(fill).fill('0'), ...tail].map(h => parseInt(h || '0', 16));
    return groups.length === 8 && groups.every(g => g >= 0 && g <= 0xffff) ? groups : null;
}

function embeddedIpv4(groups, from) {
    return [groups[from] >> 8, groups[from] & 255, groups[from + 1] >> 8, groups[from + 1] & 255].join('.');
}

function isPrivateIp(ip) {
    if (!ip) return true;
    let addr = String(ip).toLowerCase().trim().replace(/^\[|\]$/g, '');
    const zone = addr.indexOf('%');
    if (zone !== -1) addr = addr.slice(0, zone);

    if (!addr.includes(':')) return isPrivateIpv4(addr);

    const g = ipv6Groups(addr);
    if (!g) return true;
    if (g.slice(0, 7).every(x => x === 0) && g[7] <= 1) return true;           // :: and ::1
    if (g.slice(0, 5).every(x => x === 0) && (g[5] === 0xffff || g[5] === 0)) {  // IPv4-mapped / compatible
        return isPrivateIpv4(embeddedIpv4(g, 6));
    }
    if (g[0] === 0x64 && g[1] === 0xff9b) return isPrivateIpv4(embeddedIpv4(g, 6)); // NAT64
    if (g[0] === 0x2002) return isPrivateIpv4(embeddedIpv4(g, 1));                 // 6to4
    if ((g[0] & 0xfe00) === 0xfc00) return true;   // unique local fc00::/7
    if ((g[0] & 0xffc0) === 0xfe80) return true;   // link local
    if ((g[0] & 0xffc0) === 0xfec0) return true;   // site local
    if ((g[0] & 0xff00) === 0xff00) return true;   // multicast
    return false;
}

async function _resolveSafe(rawUrl) {
    let parsed;
    try { parsed = new URL(rawUrl); }
    catch { throw new Error(`Blocked: Invalid URL: ${rawUrl}`); }
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        throw new Error(`Blocked: scheme not allowed (${parsed.protocol})`);
    }
    const hostname = (parsed.hostname || '').replace(/^\[|\]$/g, '');
    if (!hostname) throw new Error('Blocked: empty hostname');
    let addrs;
    try { addrs = await dns.promises.lookup(hostname, { all: true }); }
    catch { throw new Error(`Blocked: cannot resolve host (${hostname})`); }
    if (!addrs || !addrs.length) throw new Error(`Blocked: no DNS records (${hostname})`);
    for (const ad of addrs) {
        if (isPrivateIp(ad.address)) {
            throw new Error(`Blocked: private/internal address (${ad.address})`);
        }
    }

    return { parsed, address: addrs[0].address, family: addrs[0].family };
}

async function assertSafeUrl(rawUrl) {
    const { parsed } = await _resolveSafe(rawUrl);
    return parsed;
}

function isBlockedHost(hostname) {
    return isPrivateIp(hostname);
}

function htmlToMarkdown(html, sourceUrl = '') {
    if (!html) return '';

    let text = html
        .replace(/<script[\s\S]*?<\/script>/gi, '')
        .replace(/<style[\s\S]*?<\/style>/gi, '')
        .replace(/<svg[\s\S]*?<\/svg>/gi, '')
        .replace(/<!--[\s\S]*?-->/g, '')
        .replace(/<noscript[\s\S]*?<\/noscript>/gi, '')
        .replace(/<iframe[\s\S]*?<\/iframe>/gi, '');

    const titleMatch = html.match(/<title[^>]*>([\s\S]*?)<\/title>/i);
    const title = titleMatch ? titleMatch[1].trim().replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>') : '';

    const metaMatch = html.match(/<meta[^>]*name=["']description["'][^>]*content=["']([^"']*)["']/i);
    const description = metaMatch ? metaMatch[1].trim() : '';

    text = text.replace(/<h1[^>]*>([\s\S]*?)<\/h1>/gi, '\n# $1\n');
    text = text.replace(/<h2[^>]*>([\s\S]*?)<\/h2>/gi, '\n## $1\n');
    text = text.replace(/<h3[^>]*>([\s\S]*?)<\/h3>/gi, '\n### $1\n');
    text = text.replace(/<h4[^>]*>([\s\S]*?)<\/h4>/gi, '\n#### $1\n');
    text = text.replace(/<h5[^>]*>([\s\S]*?)<\/h5>/gi, '\n##### $1\n');
    text = text.replace(/<h6[^>]*>([\s\S]*?)<\/h6>/gi, '\n###### $1\n');

    text = text.replace(/<(strong|b)[^>]*>([\s\S]*?)<\/\1>/gi, '**$2**');
    text = text.replace(/<(em|i)[^>]*>([\s\S]*?)<\/\1>/gi, '*$2*');


    text = text.replace(/<a[^>]*href=["']([^"']*)["'][^>]*>([\s\S]*?)<\/a>/gi, (match, href, linkText) => {
        const cleanText = linkText.replace(/<[^>]*>/g, '').trim();
        if (!cleanText) return '';
        try {
            const fullUrl = href.startsWith('http') ? href : new URL(href, sourceUrl).href;
            return `[${cleanText}](${fullUrl})`;
        } catch {
            return `[${cleanText}](${href})`;
        }
    });

    text = text.replace(/<img[^>]*alt=["']([^"']*)["'][^>]*src=["']([^"']*)["'][^>]*\/?>/gi, '![$1]($2)');
    text = text.replace(/<img[^>]*src=["']([^"']*)["'][^>]*alt=["']([^"']*)["'][^>]*\/?>/gi, '![$2]($1)');
    text = text.replace(/<img[^>]*src=["']([^"']*)["'][^>]*\/?>/gi, '![]($1)');

    text = text.replace(/<pre[^>]*><code[^>]*(?:class=["'][^"']*language-(\w+)[^"']*["'])?[^>]*>([\s\S]*?)<\/code><\/pre>/gi,
        (m, lang, code) => `\n\`\`\`${lang || ''}\n${decodeEntities(code).trim()}\n\`\`\`\n`);
    text = text.replace(/<pre[^>]*>([\s\S]*?)<\/pre>/gi, '\n```\n$1\n```\n');
    text = text.replace(/<code[^>]*>([\s\S]*?)<\/code>/gi, '`$1`');

    text = text.replace(/<li[^>]*>([\s\S]*?)<\/li>/gi, '- $1\n');
    text = text.replace(/<\/?[ou]l[^>]*>/gi, '\n');

    text = text.replace(/<blockquote[^>]*>([\s\S]*?)<\/blockquote>/gi, (m, content) => {
        return content.split('\n').map(l => `> ${l.trim()}`).join('\n');
    });

    text = text.replace(/<table[\s\S]*?<\/table>/gi, (table) => {
        const rows = [];
        const trMatches = table.match(/<tr[\s\S]*?<\/tr>/gi) || [];
        for (const tr of trMatches) {
            const cells = [];
            const tdMatches = tr.match(/<(?:td|th)[^>]*>([\s\S]*?)<\/(?:td|th)>/gi) || [];
            for (const td of tdMatches) {
                const cellContent = td.replace(/<[^>]*>/g, '').trim();
                cells.push(cellContent);
            }
            rows.push(cells);
        }
        if (rows.length === 0) return '';

        let md = '\n';
        md += '| ' + rows[0].join(' | ') + ' |\n';
        md += '| ' + rows[0].map(() => '---').join(' | ') + ' |\n';
        for (let i = 1; i < rows.length; i++) {
            md += '| ' + rows[i].join(' | ') + ' |\n';
        }
        return md;
    });

    text = text.replace(/<br\s*\/?>/gi, '\n');
    text = text.replace(/<p[^>]*>([\s\S]*?)<\/p>/gi, '\n$1\n');
    text = text.replace(/<div[^>]*>([\s\S]*?)<\/div>/gi, '\n$1\n');

    text = text.replace(/<hr[^>]*\/?>/gi, '\n---\n');

    text = text.replace(/<[^>]*>/g, '');

    text = decodeEntities(text);

    text = text
        .replace(/\n{4,}/g, '\n\n\n')
        .replace(/[ \t]+/g, ' ')
        .replace(/\n /g, '\n')
        .trim();

    let output = '';
    if (title) output += `# ${title}\n\n`;
    if (sourceUrl) output += `> Source: ${sourceUrl}\n\n`;
    if (description) output += `*${description}*\n\n---\n\n`;
    output += text;

    return output;
}

function decodeEntities(text) {
    return text
        .replace(/&amp;/g, '&')
        .replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>')
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'")
        .replace(/&nbsp;/g, ' ')
        .replace(/&#(\d+);/g, (m, n) => String.fromCharCode(parseInt(n)))
        .replace(/&#x([0-9a-f]+);/gi, (m, n) => String.fromCharCode(parseInt(n, 16)));
}

const READABLE_TYPES = /^(text\/|application\/(xhtml\+xml|xml|json|ld\+json|rss\+xml|atom\+xml)|$)/i;

function decodeBody(buffer, contentType) {
    let charset = (contentType.match(/charset\s*=\s*["']?([\w-]+)/i) || [])[1];
    if (!charset) {
        const head = buffer.subarray(0, 2048).toString('latin1');
        charset = (head.match(/<meta[^>]+charset\s*=\s*["']?([\w-]+)/i) || [])[1];
    }
    try {
        return new TextDecoder((charset || 'utf-8').toLowerCase(), { fatal: false }).decode(buffer);
    } catch {
        return buffer.toString('utf-8');
    }
}

async function fetchUrl(url, options = {}) {

    const { parsed: parsedUrl, address, family } = await _resolveSafe(url);

    return new Promise((resolve, reject) => {
        const timeout = options.timeout || 15000;
        const maxSize = options.maxSize || 5 * 1024 * 1024;
        let settled = false;
        const fail = (err) => { if (!settled) { settled = true; reject(err); } };

        const client = parsedUrl.protocol === 'https:' ? https : http;
        const reqOptions = {
            host: address,
            family,
            servername: parsedUrl.hostname,
            port: parsedUrl.port || (parsedUrl.protocol === 'https:' ? 443 : 80),
            path: parsedUrl.pathname + parsedUrl.search,
            method: 'GET',
            headers: {

                'Host': parsedUrl.host,
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Accept': 'text/html,application/xhtml+xml,*/*',
                'Accept-Language': 'en-US,en;q=0.9',
                'Accept-Encoding': 'identity',
            },
            timeout,

            rejectUnauthorized: options.allowInsecureTLS !== true,
        };

        const req = client.request(reqOptions, (res) => {

            if ([301, 302, 303, 307, 308].includes(res.statusCode) && res.headers.location) {
                const redirects = (options._redirects || 0) + 1;
                res.resume();
                if (redirects > 5) return fail(new Error('Too many redirects'));
                const newUrl = res.headers.location.startsWith('http')
                    ? res.headers.location
                    : new URL(res.headers.location, url).href;
                settled = true;
                return fetchUrl(newUrl, { ...options, _redirects: redirects }).then(resolve, reject);
            }

            if (res.statusCode >= 400) {
                res.resume();
                return fail(new Error(`HTTP ${res.statusCode}: ${url}`));
            }

            const contentType = res.headers['content-type'] || '';
            if (!READABLE_TYPES.test(contentType.split(';')[0].trim())) {
                res.resume();
                return fail(new Error(`Not a web page (${contentType.split(';')[0]}): ${url}`));
            }

            const chunks = [];
            let totalSize = 0;

            res.on('data', (chunk) => {
                totalSize += chunk.length;
                if (totalSize > maxSize) {
                    req.destroy();
                    return fail(new Error(`Response too large (>${Math.round(maxSize / 1024 / 1024)}MB)`));
                }
                chunks.push(chunk);
            });

            res.on('end', () => {
                if (settled) return;
                settled = true;
                const body = decodeBody(Buffer.concat(chunks), contentType);
                resolve({
                    url: url,
                    statusCode: res.statusCode,
                    contentType,
                    html: body,
                    size: totalSize,
                });
            });
        });

        req.on('error', (e) => fail(new Error(`Fetch failed: ${e.message}`)));
        req.on('timeout', () => { req.destroy(); fail(new Error('Request timeout')); });
        req.end();
    });
}

async function scrapeUrl(url, options = {}) {
    const startTime = Date.now();
    const result = await fetchUrl(url, options);
    const markdown = htmlToMarkdown(result.html, url);

    return {
        success: true,
        url: result.url,
        statusCode: result.statusCode,
        markdown: markdown,
        metadata: {
            contentType: result.contentType,
            htmlSize: result.size,
            markdownSize: markdown.length,
            fetchTimeMs: Date.now() - startTime,
        }
    };
}

module.exports = { scrapeUrl, fetchUrl, htmlToMarkdown, decodeEntities, isBlockedHost, isPrivateIp, assertSafeUrl, _resolveSafe };
