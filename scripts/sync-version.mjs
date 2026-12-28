#!/usr/bin/env node
// Proxima — Version Sync.
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const SEMVER = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$/;

// Finds `pattern` (prefix, version, suffix) only inside one [table] of a TOML file.
function inTomlTable(text, table, pattern) {
    const head = new RegExp(`^\\[${table.replace(/\./g, '\\.')}\\][ \\t]*\\r?$`, 'm').exec(text);
    if (!head) return null;
    const from = head.index + head[0].length;
    const next = /^\[/m.exec(text.slice(from));
    const m = pattern.exec(text.slice(from, next ? from + next.index : text.length));
    return m && { index: from + m.index + m[1].length, value: m[2] };
}

function first(text, pattern) {
    const m = pattern.exec(text);
    return m && { index: m.index + m[1].length, value: m[2] };
}

const JSON_VERSION = /^(\s*"version":\s*")([^"\r\n]*)(")/m;
const PROXIMA_V = /(\*\*Proxima v)(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)(\*\*)/;

export const TARGETS = [
    {
        file: 'proxima-agent/pyproject.toml',
        locate: (t) => inTomlTable(t, 'project', /^(version\s*=\s*")([^"\r\n]*)(")/m),
    },
    {
        file: 'proxima-agent/proxima_agent/__init__.py',
        locate: (t) => first(t, /^(__version__\s*=\s*")([^"\r\n]*)(")/m),
    },
    {
        file: 'proxima-agent/uv.lock',
        locate: (t) => first(t, /(\[\[package\]\]\r?\nname = "proxima-agent"\r?\nversion = ")([^"\r\n]*)(")/),
    },
    { file: 'electron/package.json', locate: (t) => first(t, JSON_VERSION) },
    { file: 'sdk/package.json', locate: (t) => first(t, JSON_VERSION) },
    {
        // info.version must be the first "version" string in the file.
        file: 'docs/openapi.json',
        locate: (t) => first(t, /("version":\s*")([^"\r\n]*)(")/),
    },
    {
        file: 'docs/openapi.json',
        locate: (t) => first(t, /("version":\s*\{\s*"type":\s*"string",\s*"example":\s*")([^"\r\n]*)(")/),
    },
    {
        // A shields.io badge writes "-" inside its text as "--".
        file: 'README.md',
        locate: (t) => {
            const found = first(t, /(img\.shields\.io\/badge\/Version-v)((?:[^-\s"')]|--)+)(-)/);
            return found && { ...found, raw: found.value, value: found.value.replace(/--/g, '-') };
        },
        write: (v) => v.replace(/-/g, '--'),
    },
    { file: 'README.md', locate: (t) => first(t, PROXIMA_V) },
    { file: 'docs/architecture.md', locate: (t) => first(t, PROXIMA_V) },
];

const readJson = (root, file) => JSON.parse(fs.readFileSync(path.join(root, file), 'utf8'));

export function appVersion(root = ROOT) {
    return readJson(root, 'package.json').version;
}

export function readVersions(root = ROOT) {
    let lock = null;
    try {
        const l = readJson(root, 'package-lock.json');
        lock = (l.packages && l.packages[''] && l.packages[''].version) || l.version || null;
    } catch { /* no lock file */ }
    const files = TARGETS.map(({ file, locate }) => {
        try {
            const found = locate(fs.readFileSync(path.join(root, file), 'utf8'));
            return { file, value: found ? found.value : null };
        } catch {
            return { file, value: null };
        }
    });
    return { app: appVersion(root), lock, files };
}

// Writes `version` into TARGETS and adds its CHANGELOG heading; returns the changed files.
export function syncVersion(root = ROOT, version = appVersion(root), today = new Date()) {
    if (!SEMVER.test(version)) throw new Error(`"${version}" is not a version like 5.6.0.`);
    const changed = [];
    for (const { file, locate, write } of TARGETS) {
        const full = path.join(root, file);
        if (!fs.existsSync(full)) continue;
        const text = fs.readFileSync(full, 'utf8');
        const found = locate(text);
        if (!found) {
            console.warn(`[version] No version found in ${file}; left as it is.`);
            continue;
        }
        const old = found.raw ?? found.value;
        const now = write ? write(version) : version;
        if (old === now) continue;
        fs.writeFileSync(full, text.slice(0, found.index) + now + text.slice(found.index + old.length));
        changed.push(file);
    }
    const log = path.join(root, 'CHANGELOG.md');
    if (fs.existsSync(log)) {
        const text = fs.readFileSync(log, 'utf8');
        const eol = text.includes('\r\n') ? '\r\n' : '\n';
        const hasSection = text.split(/\r?\n/).some((line) => line.startsWith(`## [${version}]`));
        if (!hasSection && /^## \[Unreleased\][ \t]*\r?$/m.test(text)) {
            const date = today.toISOString().slice(0, 10);
            fs.writeFileSync(log, text.replace(/^## \[Unreleased\][ \t]*(?=\r?$)/m,
                `## [Unreleased]${eol}${eol}## [${version}] - ${date}`));
            changed.push('CHANGELOG.md');
        } else if (!hasSection) {
            console.warn(`[version] CHANGELOG.md has no "## [${version}]" section, so the GitHub release `
                + 'will get GitHub\'s automatic notes. Add the section (or write it under "## [Unreleased]").');
        }
    }
    return [...new Set(changed)];
}

// Checks the app version against a tag like "v5.6.0"; returns { problems, warnings }.
export function checkVersion(root = ROOT, expected = null) {
    const { app, lock, files } = readVersions(root);
    const want = expected ? String(expected).trim().replace(/^v/, '') : app;
    const problems = [];
    const warnings = [];
    if (app !== want) {
        problems.push(`The tag says ${want} but package.json says ${app}, so the apps would be named ${app}. `
            + `Make versions with "npm version ${want}" (it updates every file, commits and tags), `
            + 'then send them with "git push --follow-tags".');
    }
    if (lock && lock !== app) warnings.push(`package-lock.json says ${lock}, package.json says ${app}.`);
    for (const { file, value } of files) {
        if (value !== app) warnings.push(`${file} says ${value ?? '(no version found)'}, package.json says ${app}.`);
    }
    return { problems, warnings };
}

// Mirrors the checks in .github/workflows/ci.yml.
function preflight(root = ROOT) {
    const failures = [];
    const npmCli = process.env.npm_execpath;
    const ciArgs = ['ci', '--dry-run', '--ignore-scripts', '--no-audit', '--no-fund'];
    // npm_execpath is set only when run through npm.
    const ci = npmCli && /\.c?js$/.test(npmCli)
        ? spawnSync(process.execPath, [npmCli, ...ciArgs], { cwd: root, encoding: 'utf8' })
        : spawnSync(`npm ${ciArgs.join(' ')}`, { cwd: root, encoding: 'utf8', shell: true });
    if (ci.status !== 0) {
        const detail = `${ci.stderr || ''}${ci.stdout || ''}`.split(/\r?\n/).filter((l) => /error/i.test(l)).slice(0, 4).join('\n');
        failures.push('package-lock.json does not match package.json, so the install on GitHub would fail. '
            + `Run "npm install" and commit the updated package-lock.json.${detail ? `\n${detail}` : ''}`);
    }
    for (const file of ['src/mcp/index.js', 'cli/proxima-cli.cjs']) {
        const r = spawnSync(process.execPath, ['--check', path.join(root, file)], { encoding: 'utf8' });
        if (r.status !== 0) failures.push(`${file} has a syntax error:\n${(r.stderr || '').trim().split(/\r?\n/).slice(0, 6).join('\n')}`);
    }
    return failures;
}

function report(kind, message) {
    if (process.env.GITHUB_ACTIONS === 'true') console.log(`::${kind}::${message.replace(/\r?\n/g, '%0A')}`);
    else (kind === 'error' ? console.error : console.warn)(`[version] ${kind === 'error' ? 'Error' : 'Note'}: ${message}`);
}

function main(argv) {
    if (argv[0] === '--check') {
        const { problems, warnings } = checkVersion(ROOT, argv[1] || null);
        warnings.forEach((w) => report('warning', w));
        problems.forEach((p) => report('error', p));
        if (problems.length) return 1;
        console.log(`[version] ${appVersion()} is the version everywhere it matters.`);
        return 0;
    }
    if (argv[0] === '--preflight') {
        const failures = preflight();
        failures.forEach((f) => report('error', f));
        if (failures.length) {
            console.error('[version] Nothing was changed. Fix the above, then run npm version again.');
            return 1;
        }
        console.log('[version] Install and syntax checks passed.');
        return 0;
    }
    if (argv.length) {
        console.error('Usage: node scripts/sync-version.mjs [--check <version> | --preflight]');
        return 2;
    }
    const changed = syncVersion();
    console.log(changed.length
        ? `[version] ${appVersion()} written to ${changed.join(', ')}.`
        : `[version] ${appVersion()} was already everywhere.`);
    // Files staged in the npm "version" script are included in its commit.
    if (process.env.npm_lifecycle_event === 'version' && changed.length) {
        const add = spawnSync('git', ['add', '--', ...changed], { cwd: ROOT, stdio: 'inherit' });
        if (add.status !== 0) {
            report('error', `git add failed for ${changed.join(', ')}.`);
            return 1;
        }
    }
    return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
    try {
        process.exitCode = main(process.argv.slice(2));
    } catch (e) {
        report('error', e.message);
        process.exitCode = 1;
    }
}
