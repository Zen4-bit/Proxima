// Proxima — MCP Search Tools.
// Registers web search, UI reference, scraper, and DuckDuckGo search tools.

// Safe DNS resolver for web scraping.
import webScraperTools from '../tools/web-scraper.cjs';
const { scrapeUrl } = webScraperTools;
import ddgSearchTools from '../tools/ddg-search.cjs';
const { searchDDG, formatResultsMarkdown } = ddgSearchTools;

export function register(server, deps) {
    const {
        z, toolResponse, toolError,
        smartChat, buildMessageWithFiles, readFileContents,
        resolveProvider,
    } = deps;
    const fileReadingBlocked = deps.fileReadingBlocked || (() => null);


    const READ_OPEN = Object.freeze({
        readOnlyHint: true,
        destructiveHint: false,
        idempotentHint: false,
        openWorldHint: true,
    });

    const FETCH = Object.freeze({
        readOnlyHint: true,
        destructiveHint: false,
        idempotentHint: true,
        openWorldHint: true,
    });

    server.registerTool('deep_search', {
        title: 'Deep Search (AI research)',
        description: 'AI-powered research with typed prompts (web, reddit, github, news, math, academic, factcheck, stats). Best for sourced research; for a raw page fetch use web_scrape, for raw links use ddg_search.',
        inputSchema: {
            query: z.string().describe('Search query or research question'),
            type: z.enum(['web', 'reddit', 'github', 'news', 'math', 'academic', 'factcheck', 'stats']).optional().describe('Search type (default: web). reddit, github, news, math, academic, factcheck, stats'),
            language: z.string().optional().describe('For github: programming language filter (e.g., JavaScript, Python)'),
            timeframe: z.string().optional().describe('For news: timeframe like "today", "this week", "2024"'),
            year: z.string().optional().describe('For stats: specific year'),
            files: z.array(z.string()).optional().describe('Optional: file paths for context. Supports line ranges like "path/file.js:10-50"'),
            provider: z.string().optional().describe('AI provider: chatgpt, claude, gemini, perplexity, or any configured BYOK provider. Default: auto-select'),
        },
        annotations: READ_OPEN,
    }, async ({ query, type, language, timeframe, year, files, provider: pn }) => {
        const blocked = fileReadingBlocked(files);
        if (blocked) return blocked;
        const p = resolveProvider(pn, 'research');
        if (!p) return toolResponse('No providers available. Enable at least one provider.');
        try {
            const prompts = {
                web: query,
                reddit: `Search Reddit discussions about: ${query}`,
                github: `Search GitHub for open source repositories, code examples, and solutions${language ? ` in ${language}` : ''}: ${query}\n\nFor each result provide: repo name, description, stars/popularity, key features, and the GitHub URL. Focus on actively maintained, well-documented projects.`,
                news: `Latest news${timeframe ? ` from ${timeframe}` : ''}: ${query}`,
                math: `Solve and explain step by step in plain text (use text notation, not LaTeX rendering): ${query}`,
                academic: `Academic research: ${query}. Cite peer-reviewed sources.`,
                factcheck: `Fact check with sources: ${query}`,
                stats: `Find statistics and data${year ? ` for ${year}` : ''}: ${query}`,
            };
            const prompt = prompts[type || 'web'] || query;
            const fullQuery = buildMessageWithFiles(prompt, files);
            return toolResponse(await smartChat(fullQuery, p));
        } catch (err) { return toolError(err); }
    });

    server.registerTool('get_ui_reference', {
        title: 'UI/UX Design Reference',
        description: 'Get a premium UI/UX design reference (colors, typography, layout, components, a11y), optionally improving existing code. For general code generation use generate_code.',
        inputSchema: {
            description: z.string().describe('Describe the UI/UX you need — what kind of page, component, layout, or design style you want'),
            code: z.string().optional().describe('Optional: existing code to analyze and apply design improvements on'),
            files: z.array(z.string()).optional().describe('Optional: file paths of existing code to improve with better UI/UX. Supports line ranges like "path/file.js:10-50"'),
            style: z.string().optional().describe('Design style preference: modern, minimal, glassmorphism, dark, corporate, playful, etc.'),
            provider: z.string().optional().describe('AI provider: chatgpt, claude, gemini, perplexity, or any configured BYOK provider. Default: auto-select best for coding'),
        },
        annotations: READ_OPEN,
    }, async ({ description, code, files, style, provider: pn }) => {
        const blocked = fileReadingBlocked(files);
        if (blocked) return blocked;
        try {
            const p = resolveProvider(pn, 'coding');
            if (!p) return toolResponse('No providers enabled');

            const fileContent = readFileContents(files);
            const fullCode = fileContent ? `${fileContent}\n\n${code || ''}` : (code || '');
            const styleHint = style ? `\nDESIGN STYLE: ${style}` : '';

            let prompt;
            if (fullCode.trim()) {
                prompt = `You are a senior UI/UX designer and frontend developer. Analyze the existing code and apply premium design improvements.\n\nDESIGN REQUEST: ${description}${styleHint}\n\nEXISTING CODE:\n${fullCode}\n\nProvide:\n1. **DESIGN ANALYSIS**: Current UI analysis\n2. **COLOR PALETTE**: Recommended hex colors\n3. **TYPOGRAPHY**: Font families, sizes, weights\n4. **LAYOUT & SPACING**: Grid, padding, margins, breakpoints\n5. **COMPONENTS**: Key UI components\n6. **UX PATTERNS**: Interactions, hover effects, transitions\n7. **UPDATED CODE**: Complete updated code, production-ready\n\nThe updated code must be complete, ready to copy-paste and run.`;
            } else {
                prompt = `You are a senior UI/UX designer. Provide a comprehensive design reference.\n\nDESIGN REQUEST: ${description}${styleHint}\n\nProvide:\n1. **DESIGN CONCEPT**: Overall look and feel\n2. **COLOR PALETTE**: Complete hex color scheme\n3. **TYPOGRAPHY**: Google Fonts, sizes, weights\n4. **LAYOUT**: Page structure, grid, responsive\n5. **KEY COMPONENTS**: UI components with specs\n6. **UX PATTERNS**: Navigation, interactions, micro-animations\n7. **CSS DESIGN TOKENS**: CSS custom properties\n8. **ACCESSIBILITY**: Contrast, focus indicators, ARIA\n\nBe specific with exact values.`;
            }

            const response = await smartChat(prompt, p);
            return toolResponse(response);
        } catch (err) { return toolError(err); }
    });

    server.registerTool('web_scrape', {
        title: 'Web Scrape (URL → Markdown)',
        description: 'Fetch a single URL and convert the page to clean Markdown (SSRF-guarded). Use for a known page; use ddg_search to find URLs, or deep_search for AI research.',
        inputSchema: {
            url: z.string().describe('URL to scrape and convert to markdown'),
            timeout: z.number().optional().describe('Timeout in ms (default 15000)'),
        },
        annotations: FETCH,
    }, async ({ url, timeout }) => {
        try {
            const result = await scrapeUrl(url, { timeout: timeout || 15000 });
            return toolResponse(result.markdown || `> Source: ${url}\n\n(The page has no readable text.)`);
        } catch (err) { return toolError(err); }
    });

    server.registerTool('ddg_search', {
        title: 'DuckDuckGo Search (free links)',
        description: 'Free web search via DuckDuckGo returning ranked title/URL/snippet results (no API key). Use to find pages; use web_scrape to read one, or deep_search for AI-synthesized research.',
        inputSchema: {
            query: z.string().describe('Search query'),
            maxResults: z.number().optional().describe('Max results (default 8)'),
        },
        annotations: FETCH,
    }, async ({ query, maxResults }) => {
        try {
            const max = maxResults || 8;
            const searchResult = await searchDDG(query, { maxResults: max });
            const md = formatResultsMarkdown(searchResult);
            return toolResponse(md);
        } catch (err) { return toolError(err); }
    });
}
