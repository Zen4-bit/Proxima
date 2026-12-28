// Proxima — DuckDuckGo Search Tests.
// Verifies results formatting to Markdown and public export exports.

import test from 'node:test';
import assert from 'node:assert';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const ddg = require('../../src/tools/ddg-search.cjs');

test('module loads and exports its public surface without throwing', () => {

    assert.equal(typeof ddg.searchDDG, 'function');
    assert.equal(typeof ddg.formatResultsMarkdown, 'function');
});

test('formatResultsMarkdown renders a titled, numbered result list', () => {
    const md = ddg.formatResultsMarkdown({
        query: 'rust ownership',
        searchTimeMs: 123,
        results: [
            { position: 1, title: 'The Rust Book', url: 'https://doc.rust-lang.org/book/', snippet: 'Ownership rules' },
            { position: 2, title: 'Rustonomicon', url: 'https://doc.rust-lang.org/nomicon/', snippet: 'Unsafe Rust' },
        ],
    });
    assert.match(md, /Search Results: "rust ownership"/);
    assert.match(md, /2 results in 123ms via DuckDuckGo/);
    assert.match(md, /### 1\. The Rust Book/);
    assert.match(md, /https:\/\/doc\.rust-lang\.org\/book\//);
    assert.match(md, /Ownership rules/);
    assert.match(md, /### 2\. Rustonomicon/);
});

test('formatResultsMarkdown omits the snippet line when there is no snippet', () => {
    const md = ddg.formatResultsMarkdown({
        query: 'q',
        searchTimeMs: 5,
        results: [{ position: 1, title: 'No Snippet', url: 'https://example.com/', snippet: '' }],
    });
    assert.match(md, /### 1\. No Snippet/);
    assert.match(md, /https:\/\/example\.com\//);
    assert.ok(!/\n\n\n\n/.test(md));
});

test('formatResultsMarkdown handles an empty result set', () => {
    const md = ddg.formatResultsMarkdown({ query: 'nothing', searchTimeMs: 1, results: [] });
    assert.match(md, /0 results in 1ms/);
});

test('formatResultsMarkdown names the engine that answered', () => {
    const md = ddg.formatResultsMarkdown({ query: 'q', engine: 'bing', searchTimeMs: 2, results: [] });
    assert.match(md, /via Bing/);
});

test('parseDDGResults: a result without a snippet does not borrow the next one', () => {
    const html = `
        <div class="result"><h2><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fa.example%2Fx&rut=1">Tom &amp; Jerry&#x27;s page</a></h2></div>
        <div class="result"><h2><a rel="nofollow" class="result__a" href="https://b.example/">Second <b>result</b></a></h2>
        <a class="result__snippet" href="https://b.example/">Snippet for &quot;B&quot;</a></div>
        <div class="result result--ad"><a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Ad</a></div>`;
    const results = ddg.parseDDGResults(html, 8);
    assert.equal(results.length, 2);
    assert.deepEqual(results[0], { position: 1, title: "Tom & Jerry's page", url: 'https://a.example/x', snippet: '' });
    assert.equal(results[1].title, 'Second result');
    assert.equal(results[1].snippet, 'Snippet for "B"');
});

test('parseDDGLiteResults reads the lite page layout', () => {
    const html = `<tr><td><a rel="nofollow" href="https://c.example/" class='result-link'>Lite one</a></td></tr>
        <tr><td class='result-snippet'>Lite snippet</td></tr>`;
    assert.deepEqual(ddg.parseDDGLiteResults(html, 8), [{ position: 1, title: 'Lite one', url: 'https://c.example/', snippet: 'Lite snippet' }]);
});

test('parseBingResults decodes the redirect link and drops "read more"', () => {
    const target = Buffer.from('https://www.python.org/').toString('base64').replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_');
    const html = `<li class="b_algo"><h2><a target="_blank" href="https://www.bing.com/ck/a?!&amp;&amp;p=x&amp;u=a1${target}&amp;ntb=1">Welcome to <strong>Python.org</strong></a></h2>
        <p class="b_lineclamp2">The mission &amp; goals …<a class="b_algoReadMore" href="#">Read more</a></p></li>`;
    assert.deepEqual(ddg.parseBingResults(html, 8), [{ position: 1, title: 'Welcome to Python.org', url: 'https://www.python.org/', snippet: 'The mission & goals …' }]);
});
