// Runs window-shortcut-ui.js on a fake DOM backed by the real shortcut manager.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const { createWindowShortcut } = require('../../electron/window-shortcut.cjs');

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SCRIPT = fs.readFileSync(path.join(ROOT, 'electron', 'window-shortcut-ui.js'), 'utf8');
const settle = () => new Promise((resolve) => setImmediate(resolve));

function element(id, parent = null) {
    const classes = new Set();
    return {
        id, parent, textContent: '', hidden: false, disabled: false, className: '',
        classList: {
            toggle(name, force) {
                const on = force === undefined ? !classes.has(name) : !!force;
                if (on) classes.add(name); else classes.delete(name);
                return on;
            },
            contains: (name) => classes.has(name),
        },
        contains(node) {
            for (let n = node; n; n = n.parent) if (n === this) return true;
            return false;
        },
    };
}

function fakeShortcuts(taken = []) {
    const held = new Map();
    const blocked = new Set(taken);
    return {
        held,
        register(acc, cb) {
            if (blocked.has(acc) || held.has(acc)) return false;
            held.set(acc, cb);
            return true;
        },
        unregister(acc) { held.delete(acc); },
        isRegistered(acc) { return held.has(acc); },
    };
}

async function openPage({ saved = null, taken = [], hub = {}, noBridge = false } = {}) {
    const shortcuts = fakeShortcuts(taken);
    let stored = { toggleShortcut: saved };
    const manager = createWindowShortcut({
        globalShortcut: shortcuts,
        loadSettings: () => ({ ...stored }),
        saveSettings: (s) => { stored = { ...s }; },
        onPress: () => { },
        platform: 'win32',
    });
    manager.start();

    const calls = [];
    const real = {
        windowShortcutStatus: () => manager.refresh(),
        windowShortcutSet: (keys) => manager.setFromKeys(keys),
        windowShortcutClear: () => manager.clear(),
        windowShortcutPause: () => manager.pause(),
        windowShortcutResume: () => manager.resume(),
    };
    const agentHub = {};
    if (!noBridge) {
        for (const [name, impl] of Object.entries({ ...real, ...hub })) {
            agentHub[name] = async (...args) => {
                calls.push([name, ...args]);
                return impl(...args);
            };
        }
    }

    const els = {};
    const make = (id, parent) => (els[id] = element(id, parent));
    const section = make('ws-section');
    const row = make('ws-row', section);
    for (const id of ['ws-chip', 'ws-set', 'ws-remove', 'ws-cancel']) make(id, row);
    make('ws-message', section);
    // Initial state, as in the page markup.
    els['ws-chip'].textContent = 'Not set';
    els['ws-set'].textContent = 'Set shortcut';
    els['ws-remove'].hidden = true;
    els['ws-cancel'].hidden = true;
    els['ws-message'].hidden = true;
    const outside = element('somewhere-else');

    const listeners = { window: {}, document: {} };
    const on = (target) => (type, fn) => { (listeners[target][type] ||= []).push(fn); };
    const timers = new Map();
    let seq = 0;
    const toasts = [];
    const settings = { theme: 'dark', toggleShortcut: saved };
    const doc = { getElementById: (id) => els[id] || null, addEventListener: on('document'), hidden: false };
    const context = {
        document: doc,
        navigator: { keyboard: { getLayoutMap: async () => new Map([['KeyK', 'k'], ['KeyL', 'l'], ['KeyP', 'p']]) } },
        addEventListener: on('window'),
        setTimeout: (fn, ms) => { timers.set(++seq, { fn, ms }); return seq; },
        clearTimeout: (id) => { timers.delete(id); },
        showToast: (text) => toasts.push(text),
        settings,
        agentHub,
        console,
    };
    vm.createContext(context);
    context.window = context;
    vm.runInContext(SCRIPT, context);
    await settle();

    const fire = (target, type, event) => {
        for (const fn of listeners[target][type] || []) fn(event);
    };
    const key = (type, props) => {
        const event = {
            key: '', code: '', keyCode: 0, ctrlKey: false, altKey: false, shiftKey: false, metaKey: false, repeat: false,
            ...props,
            prevented: false,
            preventDefault() { this.prevented = true; },
            stopImmediatePropagation() { },
            getModifierState: (name) => name === 'AltGraph' && !!props.altGraph,
        };
        fire('window', type, event);
        return event;
    };
    return {
        els, outside, shortcuts, calls, toasts, settings, timers, doc, manager,
        ui: context.windowShortcutUI,
        stored: () => stored,
        keydown: (props) => key('keydown', props),
        keyup: (props) => key('keyup', props),
        fire,
        runTimers(ms) {
            for (const [id, t] of [...timers]) {
                if (t.ms === ms) { timers.delete(id); t.fn(); }
            }
        },
        message: () => ({ hidden: els['ws-message'].hidden, className: els['ws-message'].className, text: els['ws-message'].textContent }),
        recording: () => !els['ws-cancel'].hidden,
        close: () => manager.stop(),
    };
}

const CTRL_SHIFT = { ctrlKey: true, shiftKey: true };
const letter = (ch, mods = {}) => ({ key: ch, code: `Key${ch}`, keyCode: ch.charCodeAt(0), ...mods });

test('shows the saved shortcut with Change and Remove', async () => {
    const page = await openPage({ saved: 'Ctrl+Shift+K' });
    assert.equal(page.calls[0][0], 'windowShortcutResume', 'never leaves a shortcut switched off after a reload');
    assert.equal(page.els['ws-chip'].textContent, 'Ctrl + Shift + K');
    assert.equal(page.els['ws-chip'].classList.contains('empty'), false);
    assert.equal(page.els['ws-set'].textContent, 'Change');
    assert.equal(page.els['ws-remove'].hidden, false);
    assert.equal(page.recording(), false);
    assert.equal(page.message().hidden, true);
    page.close();
});

test('with no shortcut yet it offers to set one', async () => {
    const page = await openPage();
    assert.equal(page.els['ws-chip'].textContent, 'Not set');
    assert.equal(page.els['ws-chip'].classList.contains('empty'), true);
    assert.equal(page.els['ws-set'].textContent, 'Set shortcut');
    assert.equal(page.els['ws-remove'].hidden, true);
    page.close();
});

test('records a new shortcut from the keys pressed', async () => {
    const page = await openPage({ saved: 'Ctrl+Shift+K' });
    await page.ui.record();
    assert.equal(page.recording(), true);
    assert.equal(page.els['ws-set'].hidden, true);
    assert.equal(page.els['ws-chip'].textContent, 'Press your keys…');
    assert.equal(page.els['ws-chip'].classList.contains('recording'), true);
    assert.deepEqual(page.message(), { hidden: false, className: 'ra-message info', text: page.manager.status().hint });
    assert.equal(page.shortcuts.held.size, 0, 'the old shortcut is off while listening');

    assert.equal(page.keydown({ key: 'Control', code: 'ControlLeft', keyCode: 17, ctrlKey: true }).prevented, true);
    assert.equal(page.els['ws-chip'].textContent, 'Ctrl + …');
    page.keydown({ key: 'Shift', code: 'ShiftLeft', keyCode: 16, ...CTRL_SHIFT });
    assert.equal(page.els['ws-chip'].textContent, 'Ctrl + Shift + …');
    page.keydown(letter('P', CTRL_SHIFT));
    await settle();

    const sent = page.calls.find(([name]) => name === 'windowShortcutSet')[1];
    assert.equal(sent.base, 'p', 'tells Proxima what the key types on this keyboard');
    assert.equal(sent.altGraph, false);
    assert.equal(page.recording(), false);
    assert.equal(page.els['ws-chip'].textContent, 'Ctrl + Shift + P');
    assert.deepEqual(page.toasts, ['Shortcut saved. Press Ctrl + Shift + P anywhere to hide or show Proxima.']);
    assert.equal(page.settings.toggleShortcut, 'Ctrl+Shift+P', 'the page copy of the settings stays current');
    assert.equal(page.stored().toggleShortcut, 'Ctrl+Shift+P');
    assert.deepEqual([...page.shortcuts.held.keys()], ['Ctrl+Shift+P']);
    assert.equal(page.message().hidden, true);
    page.close();
});

test('explains a shortcut that cannot be used and keeps listening for another', async () => {
    const page = await openPage({ saved: 'Ctrl+Shift+K', taken: ['Ctrl+Shift+L'] });
    await page.ui.record();
    page.keydown(letter('K'));
    await settle();
    assert.equal(page.recording(), true);
    assert.equal(page.message().className, 'ra-message error');
    assert.match(page.message().text, /Hold Ctrl, Alt or Win/);
    assert.equal(page.els['ws-chip'].textContent, 'Press your keys…');

    page.keydown(letter('L', CTRL_SHIFT));
    await settle();
    assert.equal(page.recording(), true);
    assert.equal(page.message().text, 'Another app is already using this shortcut. Try a different one.');

    page.keydown(letter('P', CTRL_SHIFT));
    await settle();
    assert.equal(page.recording(), false);
    assert.equal(page.els['ws-chip'].textContent, 'Ctrl + Shift + P');
    assert.equal(page.message().hidden, true);
    page.close();
});

test('Esc or Cancel stops listening and turns the old shortcut back on', async () => {
    const page = await openPage({ saved: 'Ctrl+Shift+K' });
    await page.ui.record();
    page.keydown({ key: 'Escape', code: 'Escape', keyCode: 27 });
    await settle();
    assert.equal(page.recording(), false);
    assert.equal(page.els['ws-chip'].textContent, 'Ctrl + Shift + K');
    assert.deepEqual([...page.shortcuts.held.keys()], ['Ctrl+Shift+K']);
    assert.equal(page.calls.filter(([name]) => name === 'windowShortcutSet').length, 0);

    await page.ui.record();
    await page.ui.cancel();
    assert.equal(page.recording(), false);
    assert.deepEqual([...page.shortcuts.held.keys()], ['Ctrl+Shift+K']);
    page.close();
});

test('clicking somewhere else, leaving the window or waiting too long stops listening', async () => {
    const page = await openPage({ saved: 'Ctrl+Shift+K' });
    await page.ui.record();
    page.fire('document', 'mousedown', { target: page.els['ws-chip'] });
    assert.equal(page.recording(), true, 'a click inside the setting is fine');
    page.fire('document', 'mousedown', { target: page.outside });
    await settle();
    assert.equal(page.recording(), false);

    await page.ui.record();
    page.fire('window', 'blur', {});
    await settle();
    assert.equal(page.recording(), false);

    await page.ui.record();
    page.doc.hidden = true;
    page.fire('document', 'visibilitychange', {});
    await settle();
    assert.equal(page.recording(), false);
    page.doc.hidden = false;

    await page.ui.record();
    page.runTimers(45 * 1000);
    await settle();
    assert.equal(page.recording(), false);
    assert.deepEqual([...page.shortcuts.held.keys()], ['Ctrl+Shift+K']);
    page.close();
});

test('leaves keys alone when not recording, and ignores held-down repeats', async () => {
    const page = await openPage();
    assert.equal(page.keydown(letter('K', CTRL_SHIFT)).prevented, false);
    await page.ui.record();
    page.keydown({ ...letter('K', CTRL_SHIFT), repeat: true });
    await settle();
    assert.equal(page.calls.filter(([name]) => name === 'windowShortcutSet').length, 0);
    assert.equal(page.recording(), true);
    page.close();
});

test('removes the shortcut', async () => {
    const page = await openPage({ saved: 'Ctrl+Shift+K' });
    await page.ui.remove();
    assert.equal(page.els['ws-chip'].textContent, 'Not set');
    assert.equal(page.els['ws-remove'].hidden, true);
    assert.deepEqual(page.toasts, ['Shortcut removed']);
    assert.equal(page.settings.toggleShortcut, null);
    assert.equal(page.stored().toggleShortcut, null);
    assert.equal(page.shortcuts.held.size, 0);
    page.close();
});

test('warns when another app holds the saved shortcut', async () => {
    const page = await openPage({ saved: 'Ctrl+Shift+K', taken: ['Ctrl+Shift+K'] });
    assert.equal(page.els['ws-chip'].classList.contains('inactive'), true);
    assert.equal(page.message().className, 'ra-message warn');
    assert.match(page.message().text, /Another app is using Ctrl \+ Shift \+ K right now/);
    page.close();
});

test('recovers from errors talking to Proxima', async () => {
    let resumeCalls = 0;
    const page = await openPage({
        saved: 'Ctrl+Shift+K',
        hub: {
            windowShortcutResume: () => {
                resumeCalls++;
                if (resumeCalls === 1) throw new Error('not ready yet');
                return { success: true, shortcut: { accelerator: 'Ctrl+Shift+K', label: 'Ctrl + Shift + K' }, active: true, paused: false, warning: null, hint: 'hint', modifiers: [] };
            },
        },
    });
    assert.equal(page.els['ws-chip'].textContent, 'Not set', 'nothing to show yet');
    page.runTimers(1500);
    await settle();
    assert.equal(page.els['ws-chip'].textContent, 'Ctrl + Shift + K', 'tried again');
    page.close();

    const stuck = await openPage({ hub: { windowShortcutPause: () => null } });
    await stuck.ui.record();
    assert.equal(stuck.recording(), false);
    assert.equal(stuck.message().text, 'Proxima could not start listening for your keys. Please try again.');
    stuck.close();

    const broken = await openPage({ saved: 'Ctrl+Shift+K', hub: { windowShortcutClear: () => { throw new Error('boom'); } } });
    await broken.ui.remove();
    assert.equal(broken.els['ws-chip'].textContent, 'Ctrl + Shift + K');
    assert.equal(broken.message().text, 'Proxima could not remove the shortcut. Please try again.');
    broken.close();
});

test('hides the setting when this copy of Proxima cannot provide it', async () => {
    const page = await openPage({ noBridge: true });
    assert.equal(page.els['ws-section'].hidden, true);
    page.close();
});
