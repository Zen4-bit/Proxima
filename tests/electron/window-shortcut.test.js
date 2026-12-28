import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const {
    createWindowShortcut, createWindowToggle, fromKeyEvent, normalize, labelFor, HOLD_GAP_MS, PAUSE_MAX_MS,
} = require('../../electron/window-shortcut.cjs');

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

// A key press as the settings page reports it.
function press(keyCode, mods = {}, extra = {}) {
    const letter = keyCode >= 65 && keyCode <= 90 ? String.fromCharCode(keyCode).toLowerCase() : '';
    return {
        keyCode,
        code: letter ? `Key${letter.toUpperCase()}` : '',
        key: letter,
        base: letter,
        ctrlKey: false, altKey: false, shiftKey: false, metaKey: false, altGraph: false,
        ...mods,
        ...extra,
    };
}
const K = 75;

test('builds a shortcut from the keys pressed', () => {
    assert.deepEqual(fromKeyEvent(press(K, { ctrlKey: true, shiftKey: true }), 'win32'), { accelerator: 'Ctrl+Shift+K' });
    assert.deepEqual(fromKeyEvent(press(120), 'win32'), { accelerator: 'F9' }, 'an F-key works on its own');
    assert.deepEqual(fromKeyEvent(press(120, { shiftKey: true }), 'win32'), { accelerator: 'Shift+F9' });
    assert.deepEqual(fromKeyEvent(press(135, { ctrlKey: true }), 'win32'), { accelerator: 'Ctrl+F24' });
    assert.deepEqual(fromKeyEvent(press(32, { altKey: true }, { code: 'Space', key: ' ' }), 'win32'), { accelerator: 'Alt+Space' });
    assert.deepEqual(fromKeyEvent(press(K, { metaKey: true, shiftKey: true }), 'win32'), { accelerator: 'Shift+Super+K' });
    assert.deepEqual(fromKeyEvent(press(49, { ctrlKey: true, altKey: true }, { code: 'Digit1', key: '1', base: '1' }), 'win32'), { accelerator: 'Ctrl+Alt+1' });
    assert.deepEqual(fromKeyEvent(press(103, { ctrlKey: true }, { code: 'Numpad7', key: '7' }), 'win32'), { accelerator: 'Ctrl+num7' });
    assert.deepEqual(fromKeyEvent(press(191, { ctrlKey: true, shiftKey: true }, { code: 'Slash', key: '?' }), 'win32'), { accelerator: 'Ctrl+Shift+/' });
    assert.deepEqual(fromKeyEvent(press(33, { ctrlKey: true, shiftKey: true }, { code: 'PageUp', key: 'PageUp' }), 'win32'), { accelerator: 'Ctrl+Shift+PageUp' });
    assert.deepEqual(fromKeyEvent(press(38, { altKey: true }, { code: 'ArrowUp', key: 'ArrowUp' }), 'linux'), { accelerator: 'Alt+Up' });
});

test('follows the keyboard layout and still works while a typing tool (IME) is on', () => {
    // On a French keyboard the key labelled A sits where Q is on an English one.
    assert.deepEqual(fromKeyEvent(press(65, { ctrlKey: true, shiftKey: true }, { code: 'KeyQ', key: 'A', base: 'a' }), 'win32'), { accelerator: 'Ctrl+Shift+A' });
    assert.deepEqual(fromKeyEvent(press(229, { ctrlKey: true, shiftKey: true }, { code: 'KeyK', key: 'Process', base: 'k' }), 'win32'), { accelerator: 'Ctrl+Shift+K' });
    assert.deepEqual(fromKeyEvent(press(229, {}, { code: 'F8', key: 'Process' }), 'win32'), { accelerator: 'F8' });
});

test('explains what is wrong with a shortcut that cannot be used', () => {
    const err = (ev, platform = 'win32') => fromKeyEvent(ev, platform).error;
    assert.equal(err(press(K)), 'needs_modifier', 'a plain letter is just typing');
    assert.equal(err(press(K, { shiftKey: true })), 'needs_modifier', 'Shift + letter is a capital letter');
    assert.equal(err(press(32, {}, { code: 'Space', key: ' ' })), 'needs_modifier');
    assert.equal(err(press(K, { ctrlKey: true, altKey: true, shiftKey: true })), 'too_many', 'more than 3 keys');
    assert.equal(err(press(17, { ctrlKey: true }, { code: 'ControlLeft', key: 'Control' })), 'needs_key');
    assert.equal(err(press(20, {}, { code: 'CapsLock', key: 'CapsLock' })), 'unsupported_key');
    assert.equal(err(press(27, { ctrlKey: true }, { code: 'Escape', key: 'Escape' })), 'unsupported_key');
    assert.equal(err(press(0, { ctrlKey: true }, { code: 'AudioVolumeUp', key: 'AudioVolumeUp' })), 'unsupported_key');
    for (const bad of [null, undefined, 'Ctrl+K', 42, {}]) assert.equal(err(bad), 'unsupported_key');
});

test('keeps copy, paste and other everyday shortcuts working', () => {
    const err = (ev, platform = 'win32') => fromKeyEvent(ev, platform).error;
    assert.equal(err(press(67, { ctrlKey: true })), 'reserved', 'Ctrl+C');
    assert.equal(err(press(86, { ctrlKey: true })), 'reserved', 'Ctrl+V');
    assert.equal(err(press(83, { ctrlKey: true })), 'reserved', 'Ctrl+S');
    assert.equal(err(press(86, { ctrlKey: true, shiftKey: true }), 'linux'), 'reserved', 'terminal paste');
    assert.equal(err(press(9, { altKey: true }, { code: 'Tab', key: 'Tab' })), 'reserved', 'Alt+Tab');
    assert.equal(err(press(115, { altKey: true }, { code: 'F4', key: 'F4' })), 'reserved', 'Alt+F4');
    assert.equal(err(press(67, { metaKey: true }), 'darwin'), 'reserved', 'Command+C on a Mac');
    assert.equal(err(press(81, { metaKey: true }), 'darwin'), 'reserved', 'Command+Q on a Mac');
    assert.equal(fromKeyEvent(press(67, { ctrlKey: true }), 'darwin').accelerator, 'Ctrl+C', 'Control+C is free on a Mac');
    assert.equal(fromKeyEvent(press(67, { ctrlKey: true, altKey: true }), 'win32').accelerator, 'Ctrl+Alt+C');
});

test('does not take over a key combination that types a character', () => {
    const err = (ev, platform = 'win32') => fromKeyEvent(ev, platform).error;
    // German keyboard: Ctrl+Alt+Q (AltGr+Q) types @.
    assert.equal(err(press(81, { ctrlKey: true, altKey: true }, { key: '@', base: 'q' })), 'types_character');
    assert.equal(err(press(81, { altGraph: true }, { key: '@', base: 'q' })), 'types_character', 'the AltGr key itself');
    assert.equal(err(press(65, { ctrlKey: true, altKey: true, altGraph: true }, { key: 'ą', base: 'a' })), 'types_character');
    assert.equal(err(press(55, { ctrlKey: true, altKey: true }, { code: 'Digit7', key: '{', base: '7' })), 'types_character');
    assert.equal(fromKeyEvent(press(K, { ctrlKey: true, altKey: true }), 'win32').accelerator, 'Ctrl+Alt+K');
    assert.equal(fromKeyEvent(press(K, { altGraph: true }), 'win32').accelerator, 'Ctrl+Alt+K', 'AltGr is Ctrl+Alt on Windows');
    assert.equal(fromKeyEvent(press(65, { ctrlKey: true, altKey: true }, { key: 'ф', base: 'ф' }), 'win32').accelerator, 'Ctrl+Alt+A');
    // No layout map (empty base): only an ASCII result counts as a typed character.
    assert.equal(err(press(81, { ctrlKey: true, altKey: true }, { key: '@', base: '' })), 'types_character');
    assert.equal(fromKeyEvent(press(65, { ctrlKey: true, altKey: true }, { key: 'ф', base: '' }), 'win32').accelerator, 'Ctrl+Alt+A');
    // Windows: Alt + number pad digits types characters by code (Alt+0169 = ©).
    assert.equal(err(press(97, { altKey: true }, { code: 'Numpad1', key: '1' })), 'types_character');
    assert.equal(fromKeyEvent(press(97, { altKey: true }, { code: 'Numpad1', key: '1' }), 'linux').accelerator, 'Alt+num1');
    // Linux: AltGr is its own key and cannot be part of a shortcut.
    assert.equal(err(press(K, { altGraph: true }), 'linux'), 'altgr');
    // Mac: Option + letter types a special character; with Command or Control it does not.
    assert.equal(err(press(K, { altKey: true }, { key: '˚', base: 'k' }), 'darwin'), 'types_character');
    assert.equal(err(press(69, { altKey: true }, { key: 'Dead', base: 'e' }), 'darwin'), 'types_character', 'Option+E starts an accent');
    assert.equal(err(press(K, { altKey: true, shiftKey: true }, { key: '\uF8FF', base: 'k' }), 'darwin'), 'types_character', 'Option+Shift+K types the Apple logo');
    assert.equal(fromKeyEvent(press(32, { altKey: true }, { code: 'Space', key: ' ', base: ' ' }), 'darwin').accelerator, 'Alt+Space');
    assert.equal(fromKeyEvent(press(K, { altKey: true, metaKey: true }, { key: '˚' }), 'darwin').accelerator, 'Alt+Super+K');
    assert.equal(fromKeyEvent(press(K, { ctrlKey: true, altKey: true }, { key: 'k' }), 'darwin').accelerator, 'Ctrl+Alt+K');
});

test('reads a saved shortcut and names its keys the way each system does', () => {
    assert.equal(normalize('ctrl+shift+k', 'win32'), 'Ctrl+Shift+K');
    assert.equal(normalize('Shift + Control + k', 'win32'), 'Ctrl+Shift+K');
    assert.equal(normalize('CommandOrControl+Shift+K', 'darwin'), 'Shift+Super+K');
    assert.equal(normalize('CmdOrCtrl+Shift+K', 'win32'), 'Ctrl+Shift+K');
    assert.equal(normalize('f9', 'linux'), 'F9');
    assert.equal(normalize('Alt+Return', 'win32'), 'Alt+Enter');
    for (const bad of ['Ctrl+C', 'K', 'Ctrl+Foo', 'Ctrl++', 'Ctrl+K+J', 'Ctrl+Alt+Shift+K', '', '   ', null, 42, 'x'.repeat(80)]) {
        assert.equal(normalize(bad, 'win32'), null, `rejects ${JSON.stringify(bad)}`);
    }
    assert.equal(labelFor('Shift+Super+K', 'win32'), 'Win + Shift + K');
    assert.equal(labelFor('Shift+Super+K', 'linux'), 'Super + Shift + K');
    assert.equal(labelFor('Shift+Super+K', 'darwin'), 'Shift + Command + K');
    assert.equal(labelFor('Alt+Super+K', 'darwin'), 'Option + Command + K');
    assert.equal(labelFor('Ctrl+Alt+K', 'darwin'), 'Control + Option + K');
    assert.equal(labelFor('Ctrl+Shift+PageUp', 'win32'), 'Ctrl + Shift + Page Up');
    assert.equal(labelFor('Super+Backspace', 'darwin'), 'Command + Delete');
    assert.equal(labelFor('Ctrl+num7', 'win32'), 'Ctrl + Num 7');
    assert.equal(labelFor('nonsense', 'win32'), '');
});

function fakeShortcuts({ taken = [] } = {}) {
    const held = new Map();
    const blocked = new Set(taken);
    return {
        held,
        blocked,
        register(acc, cb) {
            if (blocked.has(acc) || held.has(acc)) return false;
            held.set(acc, cb);
            return true;
        },
        unregister(acc) { held.delete(acc); },
        isRegistered(acc) { return held.has(acc); },
        press(acc) { held.get(acc)(); },
    };
}

function setup({ saved, taken, platform = 'win32', onPress } = {}) {
    const shortcuts = fakeShortcuts({ taken });
    let stored = { providers: {}, theme: 'dark', ...(saved !== undefined ? { toggleShortcut: saved } : {}) };
    const loaded = [];
    const presses = [];
    let clock = 0;
    const manager = createWindowShortcut({
        globalShortcut: shortcuts,
        loadSettings: () => { const copy = JSON.parse(JSON.stringify(stored)); loaded.push(copy); return copy; },
        saveSettings: (s) => { stored = JSON.parse(JSON.stringify(s)); },
        onPress: onPress || (() => presses.push(clock)),
        platform,
        now: () => clock,
    });
    return {
        manager, shortcuts, presses, loaded,
        stored: () => stored,
        setClock: (t) => { clock = t; },
    };
}
const ctrlShift = (keyCode) => press(keyCode, { ctrlKey: true, shiftKey: true });

test('turns on the saved shortcut when Proxima starts', () => {
    const { manager, shortcuts } = setup({ saved: 'Ctrl+Shift+K' });
    const s = manager.start();
    assert.equal(s.success, true);
    assert.deepEqual(s.shortcut, { accelerator: 'Ctrl+Shift+K', label: 'Ctrl + Shift + K' });
    assert.equal(s.active, true);
    assert.equal(s.warning, null);
    assert.ok(shortcuts.held.has('Ctrl+Shift+K'));
    assert.match(s.hint, /Ctrl, Alt or Win/);
    assert.deepEqual(s.modifiers.map(([, label]) => label), ['Win', 'Ctrl', 'Alt', 'Shift']);
    manager.start();
    assert.equal(manager.status().active, true, 'starting again keeps it on');
});

test('ignores a missing or broken saved shortcut', () => {
    for (const saved of [undefined, null, '', 'Ctrl+C', 'garbage', 7]) {
        const { manager, shortcuts } = setup({ saved });
        const s = manager.start();
        assert.equal(s.shortcut, null);
        assert.equal(s.active, false);
        assert.equal(s.warning, null);
        assert.equal(shortcuts.held.size, 0);
    }
});

test('says so when another app holds the saved shortcut, and tries again later', () => {
    const { manager, shortcuts } = setup({ saved: 'Ctrl+Shift+K', taken: ['Ctrl+Shift+K'] });
    const s = manager.start();
    assert.equal(s.active, false);
    assert.match(s.warning, /Another app is using Ctrl \+ Shift \+ K right now/);
    assert.equal(manager.refresh().active, false);
    shortcuts.blocked.clear();
    const again = manager.refresh();
    assert.equal(again.active, true);
    assert.equal(again.warning, null);
});

test('records a new shortcut: the old one is off while listening and replaced on success', () => {
    const { manager, shortcuts, stored, loaded } = setup({ saved: 'Ctrl+Shift+K' });
    manager.start();
    const paused = manager.pause();
    assert.equal(paused.paused, true);
    assert.equal(paused.warning, null, 'no warning while recording');
    assert.equal(shortcuts.held.size, 0, 'pressing the old shortcut now does not hide Proxima');

    const res = manager.setFromKeys(ctrlShift(80));
    assert.equal(res.success, true);
    assert.deepEqual(res.shortcut, { accelerator: 'Ctrl+Shift+P', label: 'Ctrl + Shift + P' });
    assert.equal(res.paused, false);
    assert.deepEqual([...shortcuts.held.keys()], ['Ctrl+Shift+P']);
    assert.equal(stored().toggleShortcut, 'Ctrl+Shift+P');
    assert.equal(stored().theme, 'dark', 'other settings are kept');
    assert.ok(loaded.every((s) => s.toggleShortcut !== 'Ctrl+Shift+P'), 'the loaded settings object is not changed in place');
});

test('keeps listening after a shortcut that cannot be used, and Cancel brings the old one back', () => {
    const { manager, shortcuts, stored } = setup({ saved: 'Ctrl+Shift+K', taken: ['Ctrl+Shift+L'] });
    manager.start();
    manager.pause();
    const bad = manager.setFromKeys(press(K));
    assert.deepEqual(bad, { success: false, code: 'needs_modifier', error: bad.error });
    assert.match(bad.error, /Hold Ctrl, Alt or Win/);
    const taken = manager.setFromKeys(ctrlShift(76));
    assert.equal(taken.success, false);
    assert.equal(taken.code, 'taken');
    assert.equal(taken.error, 'Another app is already using this shortcut. Try a different one.');
    assert.equal(manager.status().paused, true, 'still listening');
    assert.equal(shortcuts.held.size, 0);
    const back = manager.resume();
    assert.equal(back.paused, false);
    assert.equal(back.active, true);
    assert.deepEqual([...shortcuts.held.keys()], ['Ctrl+Shift+K']);
    assert.equal(stored().toggleShortcut, 'Ctrl+Shift+K', 'nothing was saved');
});

test('the same shortcut can be recorded again', () => {
    const { manager, shortcuts } = setup({ saved: 'Ctrl+Shift+K' });
    manager.start();
    manager.pause();
    assert.equal(manager.setFromKeys(ctrlShift(K)).success, true);
    assert.deepEqual([...shortcuts.held.keys()], ['Ctrl+Shift+K']);
    // And without pausing first.
    assert.equal(manager.setFromKeys(ctrlShift(K)).success, true);
    assert.deepEqual([...shortcuts.held.keys()], ['Ctrl+Shift+K']);
});

test('a failed change without pausing leaves the old shortcut working', () => {
    const { manager, shortcuts } = setup({ saved: 'Ctrl+Shift+K', taken: ['Ctrl+Shift+L'] });
    manager.start();
    assert.equal(manager.setFromKeys(ctrlShift(76)).code, 'taken');
    assert.deepEqual([...shortcuts.held.keys()], ['Ctrl+Shift+K']);
    assert.equal(manager.status().active, true);
});

test('turns the old shortcut back on by itself if recording never finishes', (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const { manager, shortcuts } = setup({ saved: 'Ctrl+Shift+K' });
    manager.start();
    manager.pause();
    t.mock.timers.tick(PAUSE_MAX_MS - 1000);
    manager.setFromKeys(press(K)); // a failed attempt restarts the pause timer
    t.mock.timers.tick(PAUSE_MAX_MS - 1000);
    assert.equal(shortcuts.held.size, 0, 'still off while the person keeps trying');
    t.mock.timers.tick(1000);
    assert.equal(manager.status().paused, false);
    assert.deepEqual([...shortcuts.held.keys()], ['Ctrl+Shift+K']);
});

test('removes the shortcut', () => {
    const { manager, shortcuts, stored } = setup({ saved: 'Ctrl+Shift+K' });
    manager.start();
    const s = manager.clear();
    assert.equal(s.success, true);
    assert.equal(s.shortcut, null);
    assert.equal(s.active, false);
    assert.equal(shortcuts.held.size, 0);
    assert.equal(stored().toggleShortcut, null);
    assert.equal(manager.resume().shortcut, null);
});

test('one press shows or hides once, even while the keys are held down', () => {
    const { manager, shortcuts, presses, setClock } = setup({ saved: 'Ctrl+Shift+K' });
    manager.start();
    const at = (t) => { setClock(t); shortcuts.press('Ctrl+Shift+K'); };
    at(0);
    // Auto-repeat sends the shortcut every ~33 ms after a short delay.
    for (let t = 500; t <= 2000; t += 33) at(t);
    assert.deepEqual(presses, [0]);
    at(2000 + HOLD_GAP_MS + 1);
    assert.equal(presses.length, 2, 'a new press after letting go works');
    at(2000 + HOLD_GAP_MS + 300);
    assert.equal(presses.length, 2);
});

test('a problem while showing or hiding does not break the shortcut', () => {
    let calls = 0;
    const { manager, shortcuts, setClock } = setup({ saved: 'Ctrl+Shift+K', onPress: () => { calls++; throw new Error('window gone'); } });
    manager.start();
    const warn = console.warn;
    console.warn = () => { };
    try {
        shortcuts.press('Ctrl+Shift+K');
        setClock(5000);
        shortcuts.press('Ctrl+Shift+K');
    } finally {
        console.warn = warn;
    }
    assert.equal(calls, 2);
    assert.equal(manager.status().active, true);
});

test('stop() hands the shortcut back to the system', () => {
    const { manager, shortcuts } = setup({ saved: 'Ctrl+Shift+K' });
    manager.start();
    manager.stop();
    assert.equal(shortcuts.held.size, 0);
});

test('register throwing is treated as "cannot use this shortcut"', () => {
    const throwing = {
        register() { throw new Error('conversion failure'); },
        unregister() { },
        isRegistered() { return false; },
    };
    const warn = console.warn;
    console.warn = () => { };
    try {
        const manager = createWindowShortcut({
            globalShortcut: throwing, loadSettings: () => ({}), saveSettings: () => { }, onPress: () => { }, platform: 'win32',
        });
        const res = manager.setFromKeys(ctrlShift(K));
        assert.equal(res.success, false);
        assert.equal(res.code, 'taken');
    } finally {
        console.warn = warn;
    }
});

function fakeWindow({ visible = true, minimized = false, destroyed = false } = {}) {
    const calls = [];
    return {
        calls,
        state: { visible, minimized, destroyed },
        isDestroyed() { return this.state.destroyed; },
        isVisible() { return this.state.visible; },
        isMinimized() { return this.state.minimized; },
        show() { calls.push('show'); this.state.visible = true; },
        hide() { calls.push('hide'); this.state.visible = false; },
        focus() { calls.push('focus'); },
        restore() { calls.push('restore'); this.state.minimized = false; },
    };
}

test('toggle hides a visible window and brings a hidden or minimized one back', () => {
    const win = fakeWindow();
    const toggle = createWindowToggle({ getWindow: () => win, platform: 'win32' });
    assert.equal(toggle.toggle(), false);
    assert.deepEqual(win.calls, ['hide']);
    assert.equal(toggle.toggle(), true);
    assert.deepEqual(win.calls, ['hide', 'show', 'focus']);

    const small = fakeWindow({ minimized: true });
    const t2 = createWindowToggle({ getWindow: () => small, platform: 'win32' });
    assert.equal(t2.isShown(), false);
    assert.equal(t2.toggle(), true);
    assert.deepEqual(small.calls, ['restore', 'show', 'focus']);

    assert.equal(createWindowToggle({ getWindow: () => null }).toggle(), false);
    const gone = fakeWindow({ destroyed: true });
    assert.equal(createWindowToggle({ getWindow: () => gone }).toggle(), false);
    assert.deepEqual(gone.calls, []);
    assert.equal(createWindowToggle({ getWindow: () => null }).show(), false);
    assert.equal(createWindowToggle({ getWindow: () => null }).hide(), false);
});

test('on a Mac, hiding also gives the keyboard back to the previous app, and showing brings Proxima forward', () => {
    const appCalls = [];
    const app = {
        hide: () => appCalls.push('app.hide'),
        show: () => appCalls.push('app.show'),
        focus: (o) => appCalls.push(`app.focus:${JSON.stringify(o)}`),
    };
    const win = fakeWindow();
    const toggle = createWindowToggle({ getWindow: () => win, app, platform: 'darwin' });
    toggle.toggle();
    assert.deepEqual(appCalls, ['app.hide']);
    toggle.toggle();
    assert.deepEqual(appCalls, ['app.hide', 'app.show', 'app.focus:{"steal":true}']);
    toggle.show({ focus: false });
    assert.deepEqual(appCalls.slice(3), ['app.show'], 'no focus when not asked');

    const winCalls = [];
    const other = createWindowToggle({ getWindow: () => fakeWindow(), app: { hide: () => winCalls.push('x'), show: () => winCalls.push('x') }, platform: 'win32' });
    other.toggle();
    other.toggle();
    assert.deepEqual(winCalls, [], 'Windows and Linux only use the window');
});

test('Proxima wires the shortcut into the app, the MCP window tools and the settings page', () => {
    const main = fs.readFileSync(path.join(ROOT, 'electron', 'main-v2.cjs'), 'utf8');
    assert.match(main, /case 'toggleWindow':\s*return \{ success: true, visible: windowToggle\.toggle\(\) \};/);
    assert.match(main, /case 'showWindow':\s*windowToggle\.show\(\);/);
    assert.match(main, /case 'hideWindow':\s*windowToggle\.hide\(\);/);
    assert.match(main, /onPress: \(\) => windowToggle\.toggle\(\)/);
    assert.match(main, /windowShortcut\.start\(\);/);
    assert.match(main, /app\.on\('will-quit'[\s\S]*globalShortcut\.unregisterAll\(\)/);
    assert.match(main, /toggleShortcut: null/);

    const preload = fs.readFileSync(path.join(ROOT, 'electron', 'preload.cjs'), 'utf8');
    for (const [method, channel] of [['windowShortcutStatus', 'status'], ['windowShortcutSet', 'set'], ['windowShortcutClear', 'clear'],
        ['windowShortcutPause', 'pause'], ['windowShortcutResume', 'resume']]) {
        assert.match(preload, new RegExp(`${method}: \\([^)]*\\) => ipcRenderer\\.invoke\\('window-shortcut-${channel}'`));
    }
    const ipc = fs.readFileSync(path.join(ROOT, 'electron', 'ipc', 'window-shortcut.cjs'), 'utf8');
    for (const channel of ['status', 'set', 'clear', 'pause', 'resume']) assert.ok(ipc.includes(`'window-shortcut-${channel}'`));

    const page = fs.readFileSync(path.join(ROOT, 'electron', 'index-v2.html'), 'utf8');
    const general = page.slice(page.indexOf('id="subpanel-general"'), page.indexOf('id="subpanel-providers"'));
    for (const id of ['ws-section', 'ws-row', 'ws-chip', 'ws-set', 'ws-remove', 'ws-cancel', 'ws-message']) {
        assert.ok(general.includes(`id="${id}"`), `${id} is in Settings → General`);
    }
    assert.ok(page.includes('<script src="window-shortcut-ui.js"></script>'));
});
