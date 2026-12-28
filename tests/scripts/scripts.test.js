import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const tmpDir = (name) => fs.mkdtempSync(path.join(os.tmpdir(), `proxima-test-${name}-`));
const write = (file, text) => { fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, text); };

// ── scripts/uninstall.sh ────────────────────────────────────────────────────

// Git Bash on Windows (WSL's bash sees different paths); bash elsewhere.
function findBash() {
    if (process.platform === 'win32') {
        const candidates = [process.env.ProgramFiles, process.env['ProgramFiles(x86)'], process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, 'Programs')]
            .filter(Boolean).map((base) => path.join(base, 'Git', 'bin', 'bash.exe'));
        return candidates.find((p) => fs.existsSync(p)) || null;
    }
    return spawnSync('bash', ['--version']).status === 0 ? 'bash' : null;
}
const BASH = findBash();
const NO_BASH = BASH ? false : 'bash is not available here';

function uninstallSandbox() {
    const sb = tmpDir('uninstall');
    const repo = path.join(sb, 'repo');
    const home = path.join(sb, 'home');
    write(path.join(repo, 'scripts', 'uninstall.sh'), fs.readFileSync(path.join(ROOT, 'scripts', 'uninstall.sh'), 'utf8'));
    for (const f of ['proxima-agent/.venv/x', 'build/wheels/proxima_agent.whl', 'build/offline/python/.gitkeep',
        'build/offline/python/python/python.exe', 'build/offline/wheels/.gitkeep', 'build/offline/wheels/mcp.whl']) {
        write(path.join(repo, f), 'x');
    }
    for (const f of ['.config/proxima/settings.json', '.config/proxima/bin/proxima', '.proxima-agent/memory.db',
        '.proxima-agent/chrome-profile/Cookies', '.proxima/skills.db', '.proxima/telemetry/t.json']) {
        write(path.join(home, f), 'x');
    }
    write(path.join(home, 'Proxima', 'notes.txt'), 'my own notes');
    write(path.join(home, '.bashrc'), `alias ll="ls -l"\nexport PATH="${home}/.config/proxima/bin:$PATH" # Proxima CLI\n`);
    write(path.join(home, '.bashrc.bak'), 'MY OWN OLD BACKUP');
    write(path.join(home, '.zshrc'), 'export EDITOR=vim\n');
    // Fake pgrep: reports Proxima as running only when PX_RUNNING=1.
    write(path.join(sb, 'bin', 'pgrep'), '#!/usr/bin/env bash\n[ "${PX_RUNNING:-}" = 1 ] && [[ "$*" == *mcp_server* ]] && exit 0\nexit 1\n');
    write(path.join(sb, 'run.sh'), [
        '#!/usr/bin/env bash',
        'conv() { if command -v cygpath >/dev/null 2>&1; then cygpath -u "$1"; else printf "%s" "$1"; fi; }',
        'H="$(conv "$1")"; B="$(conv "$2")"; S="$(conv "$3")"; shift 3',
        'chmod +x "$B/pgrep"',
        'HOME="$H" PATH="$B:$PATH" exec bash "$S" "$@"',
        '',
    ].join('\n'));
    const run = (args, extraEnv = {}, input = '') => {
        const env = { ...process.env, ...extraEnv };
        delete env.XDG_CONFIG_HOME;
        const r = spawnSync(BASH, [path.join(sb, 'run.sh'), home, path.join(sb, 'bin'), path.join(repo, 'scripts', 'uninstall.sh'), ...args],
            { env, input, encoding: 'utf8', timeout: 60000 });
        return { code: r.status, out: `${r.stdout || ''}${r.stderr || ''}` };
    };
    const has = (p) => fs.existsSync(path.join(sb, p));
    return { sb, run, has, read: (p) => fs.readFileSync(path.join(sb, p), 'utf8'), cleanup: () => fs.rmSync(sb, { recursive: true, force: true }) };
}

test('uninstall.sh --purge removes all Proxima and agent data but never your own files', { skip: NO_BASH }, () => {
    const s = uninstallSandbox();
    try {
        const r = s.run(['--purge']);
        assert.equal(r.code, 0, r.out);
        for (const gone of ['home/.config/proxima', 'home/.proxima-agent', 'home/.proxima', 'repo/proxima-agent/.venv',
            'repo/build/wheels', 'repo/build/offline/python/python', 'repo/build/offline/wheels/mcp.whl']) {
            assert.equal(s.has(gone), false, `${gone} should be removed`);
        }
        assert.equal(s.read('home/Proxima/notes.txt'), 'my own notes', 'the agent workspace is your content');
        assert.ok(s.has('repo/build/offline/python/.gitkeep') && s.has('repo/build/offline/wheels/.gitkeep'), 'tracked placeholders stay');
        assert.equal(s.read('home/.bashrc'), 'alias ll="ls -l"\n', 'only the Proxima line goes');
        assert.equal(s.read('home/.bashrc.bak'), 'MY OWN OLD BACKUP', 'your own backup file is not overwritten');
        assert.equal(s.has('home/.zshrc.bak'), false, 'no backup files are left behind');
    } finally {
        s.cleanup();
    }
});

test('uninstall.sh keeps data with --keep-data or a plain Enter, and still removes the command', { skip: NO_BASH }, () => {
    for (const [args, input] of [[['--keep-data'], ''], [[], '\n']]) {
        const s = uninstallSandbox();
        try {
            const r = s.run(args, {}, input);
            assert.equal(r.code, 0, r.out);
            assert.ok(s.has('home/.config/proxima/settings.json') && s.has('home/.proxima-agent/memory.db') && s.has('home/.proxima/skills.db'));
            assert.equal(s.has('home/.config/proxima/bin/proxima'), false);
            assert.doesNotMatch(s.read('home/.bashrc'), /Proxima CLI/);
        } finally {
            s.cleanup();
        }
    }
});

test('uninstall.sh leaves files you put in the old agent folder, refuses while Proxima runs, rejects unknown options', { skip: NO_BASH }, () => {
    const s = uninstallSandbox();
    try {
        write(path.join(s.sb, 'home', '.proxima', 'mine.txt'), 'keep me');
        const running = s.run(['--purge'], { PX_RUNNING: '1' });
        assert.equal(running.code, 1);
        assert.match(running.out, /still running/);
        assert.ok(s.has('home/.proxima-agent/memory.db') && s.has('repo/proxima-agent/.venv'), 'nothing is removed while it runs');

        assert.equal(s.run(['--wrong']).code, 2);

        assert.equal(s.run(['--purge']).code, 0);
        assert.equal(s.has('home/.proxima/skills.db'), false);
        assert.equal(s.read('home/.proxima/mine.txt'), 'keep me');
    } finally {
        s.cleanup();
    }
});

// ── build/installer.nsh (Windows uninstaller) ───────────────────────────────

const NSH = fs.readFileSync(path.join(ROOT, 'build', 'installer.nsh'), 'utf8');

test('Windows uninstaller: removing all data includes the agent folders, in the user\'s own profile', () => {
    const purge = NSH.slice(NSH.indexOf('proxima_purge:'), NSH.indexOf('proxima_keep:'));
    assert.match(purge, /RMDir \/r "\$PROFILE\\\.proxima-agent"/);
    assert.match(purge, /Delete "\$PROFILE\\\.proxima\\skills\.db"/);
    assert.match(purge, /RMDir "\$PROFILE\\\.proxima"\r?\n/, 'the old folder goes only when empty');
    assert.doesNotMatch(purge, /RMDir \/r "\$PROFILE\\\.proxima"/, 'never the whole old folder with whatever else is in it');
    assert.ok(purge.indexOf('SetShellVarContext current') < purge.indexOf('RMDir /r "$APPDATA\\Proxima"'),
        'an all-users install still deletes the user\'s folders, not ProgramData');
    assert.match(NSH.slice(0, NSH.indexOf('MessageBox')), /\$\{if\} \$\{isUpdated\}\s+Goto proxima_done/, 'an update never asks');
    assert.doesNotMatch(NSH, /\$PROFILE\\Proxima"/, 'the agent workspace is never deleted');
    assert.ok([...NSH].every((ch) => ch.charCodeAt(0) < 128), 'plain ASCII, as NSIS reads it');
});

function findMakensis() {
    const caches = [
        process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, 'electron-builder', 'Cache', 'nsis'),
        path.join(os.homedir(), '.cache', 'electron-builder', 'nsis'),
        path.join(os.homedir(), 'Library', 'Caches', 'electron-builder', 'nsis'),
    ].filter((p) => p && fs.existsSync(p));
    for (const cache of caches) {
        for (const dir of fs.readdirSync(cache).filter((d) => /^nsis-\d/.test(d))) {
            for (const exe of [path.join('Bin', 'makensis.exe'), 'makensis.exe', path.join('linux', 'makensis'), path.join('mac', 'makensis')]) {
                const p = path.join(cache, dir, exe);
                if (fs.existsSync(p)) return p;
            }
        }
    }
    return null;
}
const MAKENSIS = findMakensis();

test('Windows uninstaller steps compile with NSIS the way electron-builder includes them', { skip: MAKENSIS ? false : 'NSIS is not installed here' }, () => {
    const dir = tmpDir('nsis');
    try {
        const script = [
            'Unicode true', '!include "LogicLib.nsh"', 'Name "check"', 'OutFile "check.exe"', 'RequestExecutionLevel user',
            'Var installMode',
            // Same isUpdated macro that electron-builder generates for --updated.
            '!macro _isUpdated _a _b _t _f', '  StrCmp "$R9" "true" `${_t}` `${_f}`', '!macroend', '!define isUpdated `"" isUpdated ""`',
            `!include "${path.join(ROOT, 'build', 'installer.nsh')}"`,
            'Section', '  !insertmacro customUnInstall', 'SectionEnd', '',
        ].join('\r\n');
        fs.writeFileSync(path.join(dir, 'check.nsi'), script);
        const r = spawnSync(MAKENSIS, ['/V2', 'check.nsi'], { cwd: dir, encoding: 'utf8', timeout: 60000 });
        assert.equal(r.status, 0, `${r.stdout}\n${r.stderr}`);
    } finally {
        fs.rmSync(dir, { recursive: true, force: true });
    }
});

// ── scripts/ensure-deps.mjs (runs before npm start) ─────────────────────────

function depsSandbox(installerSource) {
    const sb = tmpDir('deps');
    write(path.join(sb, 'scripts', 'ensure-deps.mjs'), fs.readFileSync(path.join(ROOT, 'scripts', 'ensure-deps.mjs'), 'utf8'));
    write(path.join(sb, 'package.json'), JSON.stringify({ name: 't', dependencies: {} }));
    write(path.join(sb, 'node_modules', 'electron', 'install.js'), installerSource);
    const run = () => {
        const env = { ...process.env };
        delete env.ELECTRON_OVERRIDE_DIST_PATH;
        delete env.ELECTRON_SKIP_BINARY_DOWNLOAD;
        delete env.npm_execpath;
        const r = spawnSync(process.execPath, [path.join(sb, 'scripts', 'ensure-deps.mjs')], { cwd: sb, env, encoding: 'utf8', timeout: 60000 });
        return { code: r.status, out: `${r.stdout || ''}${r.stderr || ''}` };
    };
    return { sb, run, cleanup: () => fs.rmSync(sb, { recursive: true, force: true }) };
}
const GOOD_INSTALLER = "const fs=require('fs'),p=require('path');fs.mkdirSync(p.join(__dirname,'dist'),{recursive:true});" +
    "fs.writeFileSync(p.join(__dirname,'dist','electron.exe'),'x');fs.writeFileSync(p.join(__dirname,'path.txt'),'electron.exe');";

test('npm start fetches missing Electron app files once, then starts without doing anything', () => {
    const s = depsSandbox(GOOD_INSTALLER);
    try {
        const first = s.run();
        assert.equal(first.code, 0, first.out);
        assert.match(first.out, /downloading them/);
        assert.ok(fs.existsSync(path.join(s.sb, 'node_modules', 'electron', 'path.txt')));
        const second = s.run();
        assert.equal(second.code, 0);
        assert.equal(second.out.trim(), '', 'nothing to do the second time');
    } finally {
        s.cleanup();
    }
});

test('npm start explains what to do when the Electron app files cannot be downloaded', () => {
    const s = depsSandbox("console.error('network error'); process.exit(1);");
    try {
        const r = s.run();
        assert.equal(r.code, 1);
        assert.match(r.out, /Electron could not be downloaded/);
        assert.match(r.out, /npm install/);
    } finally {
        s.cleanup();
    }
});

// ── scripts/prepare-offline-python.mjs ──────────────────────────────────────

test('offline bundle: picks the newest matching standalone Python and needs its checksum list', async () => {
    const { pickBuild, targetTriple } = await import(pathToFileURL(path.join(ROOT, 'scripts', 'prepare-offline-python.mjs')).href);
    const triple = 'x86_64-pc-windows-msvc';
    const asset = (name) => ({ name, size: 1, browser_download_url: `https://example.invalid/${name}` });
    const releases = [
        { tag_name: '20990101', assets: [asset('cpython-3.13.20+20990101-x86_64-pc-windows-msvc-install_only.tar.gz')] },
        {
            tag_name: '20261215',
            assets: [
                asset('cpython-3.13.17+20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'),
                asset('cpython-3.13.18+20261215-x86_64-pc-windows-msvc-install_only.tar.gz'),
                asset('cpython-3.13.18+20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'),
                asset('cpython-3.13.18+20261215-aarch64-pc-windows-msvc-install_only_stripped.tar.gz'),
                asset('cpython-3.14.2+20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'),
                asset('SHA256SUMS'),
            ],
        },
    ];
    const picked = pickBuild(releases, triple);
    assert.equal(picked.release, '20261215', 'a release without checksums is skipped');
    assert.equal(picked.asset.name, 'cpython-3.13.18+20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz');
    assert.equal(picked.sums.name, 'SHA256SUMS');
    assert.equal(pickBuild(releases, 'x86_64-apple-darwin'), null);
    assert.match(targetTriple(), /^(x86_64|aarch64)-(pc-windows-msvc|apple-darwin|unknown-linux-gnu)$/);
});

// ── scripts/sync-version.mjs (npm version) and the release workflow ──────────

const VERSION_FILES = ['package.json', 'package-lock.json', 'CHANGELOG.md', 'README.md', 'docs/architecture.md',
    'docs/openapi.json', 'electron/package.json', 'sdk/package.json', 'proxima-agent/pyproject.toml',
    'proxima-agent/proxima_agent/__init__.py', 'proxima-agent/uv.lock'];

function versionSandbox(extra = []) {
    const root = tmpDir('version');
    for (const f of [...VERSION_FILES, ...extra]) {
        write(path.join(root, f), fs.readFileSync(path.join(ROOT, f), 'utf8'));
    }
    return root;
}

function setAppVersion(root, version) {
    for (const f of ['package.json', 'package-lock.json']) {
        const file = path.join(root, f);
        const json = JSON.parse(fs.readFileSync(file, 'utf8'));
        json.version = version;
        if (json.packages && json.packages['']) json.packages[''].version = version;
        fs.writeFileSync(file, JSON.stringify(json, null, 4));
    }
}

test('npm version writes the new version everywhere the current version is named, and the CHANGELOG heading', async () => {
    const { syncVersion, checkVersion, readVersions, TARGETS } = await import(pathToFileURL(path.join(ROOT, 'scripts', 'sync-version.mjs')).href);
    const root = versionSandbox();
    try {
        assert.deepEqual(checkVersion(root).warnings, [], 'the repo itself is consistent');
        const log = path.join(root, 'CHANGELOG.md');
        const before = fs.readFileSync(log, 'utf8');
        const eol = before.includes('\r\n') ? '\r\n' : '\n';
        fs.writeFileSync(log, before.replace(/^## \[/m, `## [Unreleased]${eol}${eol}### Fixed${eol}- Something.${eol}${eol}## [`));

        setAppVersion(root, '5.6.0-beta.1');
        const changed = syncVersion(root, undefined, new Date('2026-12-28T10:00:00Z'));
        assert.deepEqual(changed.sort(), VERSION_FILES.filter((f) => !f.startsWith('package')).sort());
        const { files } = readVersions(root);
        assert.equal(files.length, TARGETS.length);
        for (const { file, value } of files) assert.equal(value, '5.6.0-beta.1', file);
        assert.match(fs.readFileSync(path.join(root, 'README.md'), 'utf8'), /badge\/Version-v5\.6\.0--beta\.1-555555/,
            'a "-" in a shields.io badge is written "--"');
        const toml = fs.readFileSync(path.join(root, 'proxima-agent', 'pyproject.toml'), 'utf8');
        assert.match(toml, /requires = \["setuptools>=61\.0"\]/, 'only the [project] version changes');
        const lock = fs.readFileSync(path.join(root, 'proxima-agent', 'uv.lock'), 'utf8');
        assert.equal((lock.match(/version = "5\.6\.0-beta\.1"/g) || []).length, 1, 'only the agent\'s own uv.lock entry');
        const api = JSON.parse(fs.readFileSync(path.join(root, 'docs', 'openapi.json'), 'utf8'));
        assert.equal(api.info.version, '5.6.0-beta.1');
        assert.equal(api.openapi, JSON.parse(fs.readFileSync(path.join(ROOT, 'docs', 'openapi.json'), 'utf8')).openapi,
            'the OpenAPI format version is left alone');
        const notes = fs.readFileSync(log, 'utf8');
        assert.match(notes, /## \[Unreleased\]\r?\n\r?\n## \[5\.6\.0-beta\.1\] - 2026-12-28\r?\n\r?\n### Fixed/,
            'the Unreleased notes become this version\'s notes, under a new empty Unreleased heading');
        assert.equal(notes.includes('\r\n'), eol === '\r\n', 'line endings stay as they were');
        assert.deepEqual(syncVersion(root), [], 'a second run changes nothing');
        assert.deepEqual(checkVersion(root, 'v5.6.0-beta.1'), { problems: [], warnings: [] });
    } finally {
        fs.rmSync(root, { recursive: true, force: true });
    }
});

test('the release build stops when the tag and the app version differ, and only warns about the other files', async () => {
    const { checkVersion, TARGETS } = await import(pathToFileURL(path.join(ROOT, 'scripts', 'sync-version.mjs')).href);
    const root = versionSandbox();
    try {
        setAppVersion(root, '5.6.0');
        const { problems, warnings } = checkVersion(root, 'v5.7.0');
        assert.equal(problems.length, 1);
        assert.match(problems[0], /tag says 5\.7\.0 but package\.json says 5\.6\.0/);
        assert.match(problems[0], /npm version 5\.7\.0/, 'the message says how to do it right');
        assert.equal(warnings.length, TARGETS.length, 'every other place still says the old version');
        assert.deepEqual(checkVersion(root, 'v5.6.0').problems, []);
        const cli = spawnSync(process.execPath, [path.join(ROOT, 'scripts', 'sync-version.mjs'), '--check', 'v0.0.1'],
            { encoding: 'utf8', env: { ...process.env, GITHUB_ACTIONS: 'true' } });
        assert.equal(cli.status, 1);
        assert.match(cli.stdout, /^::error::The tag says 0\.0\.1/m, 'shown as an error note on the GitHub run');
    } finally {
        fs.rmSync(root, { recursive: true, force: true });
    }
});

test('the release workflow builds all three systems without self-publishing, and releases only after every build', () => {
    const wf = fs.readFileSync(path.join(ROOT, '.github', 'workflows', 'release.yml'), 'utf8');
    for (const target of ['--win --x64', '--mac --x64 --arm64', '--linux --x64']) {
        assert.ok(wf.includes(`targets: ${target}`), `builds ${target}`);
    }
    assert.match(wf, /electron-builder \$\{\{ matrix\.targets \}\} --publish never/,
        'electron-builder must not try to publish by itself when it sees a tag');
    assert.match(wf, /release:\s*\n\s*name: Publish release\s*\n\s*needs: build\s*\n\s*if: github\.ref_type == 'tag'/);
    assert.match(wf, /sync-version\.mjs --check "\$GITHUB_REF_NAME"/);
    const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
    assert.match(pkg.scripts.version, /sync-version\.mjs/);
    assert.match(pkg.scripts.preversion, /sync-version\.mjs --preflight/);
    assert.ok(pkg.homepage, 'the Linux .deb needs a homepage');
});

const HAS_GIT = spawnSync('git', ['--version']).status === 0 ? false : 'git is not installed here';

test('as the npm version step the changed files go into its commit; run by hand nothing is staged', { skip: HAS_GIT }, () => {
    const root = versionSandbox(['scripts/sync-version.mjs']);
    const git = (...args) => spawnSync('git', args, { cwd: root, encoding: 'utf8' });
    try {
        git('init', '-q');
        git('add', '-A');
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-q', '-m', 'start');
        const run = (env) => spawnSync(process.execPath, [path.join(root, 'scripts', 'sync-version.mjs')],
            { cwd: root, encoding: 'utf8', env: { ...process.env, ...env } });

        setAppVersion(root, '7.0.0');
        assert.equal(run({ npm_lifecycle_event: '' }).status, 0);
        assert.equal(git('diff', '--cached', '--name-only').stdout.trim(), '', 'nothing is staged by hand');
        git('checkout', '-q', '--', '.');

        setAppVersion(root, '7.0.0');
        assert.equal(run({ npm_lifecycle_event: 'version' }).status, 0);
        const list = (out) => out.trim().split(/\r?\n/).filter(Boolean).sort();
        const staged = list(git('diff', '--cached', '--name-only').stdout);
        // npm stages package.json and package-lock.json itself.
        const changed = list(git('diff', 'HEAD', '--name-only').stdout).filter((f) => !f.startsWith('package'));
        assert.deepEqual(staged, changed, 'every file it changed, and only those');
        for (const file of VERSION_FILES.filter((f) => !f.startsWith('package') && f !== 'CHANGELOG.md')) {
            assert.ok(staged.includes(file), `${file} gets the new version`);
        }
    } finally {
        fs.rmSync(root, { recursive: true, force: true });
    }
});

test('the offline bundle script the build notes point to exists', () => {
    const notes = fs.readFileSync(path.join(ROOT, 'build', 'offline', 'README.md'), 'utf8');
    for (const [, script] of notes.matchAll(/node (scripts\/[\w.-]+)/g)) {
        assert.ok(fs.existsSync(path.join(ROOT, script)), `${script} is missing`);
    }
});
