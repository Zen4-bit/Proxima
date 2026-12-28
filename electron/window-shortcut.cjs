// Proxima — Show/hide shortcut.

const MAX_KEYS = 3;
// Held keys auto-repeat the shortcut, so presses closer together than this count as one.
const HOLD_GAP_MS = 700;
const PAUSE_MAX_MS = 60 * 1000;

const MODIFIERS = ['Ctrl', 'Alt', 'Shift', 'Super'];
const EVENT_FLAG = { Ctrl: 'ctrlKey', Alt: 'altKey', Shift: 'shiftKey', Super: 'metaKey' };
const MOD_ALIASES = {
    ctrl: 'Ctrl', control: 'Ctrl', alt: 'Alt', option: 'Alt', shift: 'Shift',
    super: 'Super', meta: 'Super', cmd: 'Super', command: 'Super',
};

// Electron accelerator key names mapped to display labels.
const KEY_LABELS = (() => {
    const keys = {};
    for (const c of 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789') keys[c] = c;
    for (let i = 1; i <= 24; i++) keys[`F${i}`] = `F${i}`;
    for (let i = 0; i <= 9; i++) keys[`num${i}`] = `Num ${i}`;
    Object.assign(keys, {
        numdec: 'Num .', numadd: 'Num +', numsub: 'Num -', nummult: 'Num *', numdiv: 'Num /',
        Space: 'Space', Tab: 'Tab', Enter: 'Enter', Backspace: 'Backspace', Delete: 'Delete', Insert: 'Insert',
        Home: 'Home', End: 'End', PageUp: 'Page Up', PageDown: 'Page Down',
        Up: 'Up Arrow', Down: 'Down Arrow', Left: 'Left Arrow', Right: 'Right Arrow',
        '-': '-', '=': '=', '[': '[', ']': ']', '\\': '\\', ';': ';', "'": "'", ',': ',', '.': '.', '/': '/', '`': '`',
    });
    return keys;
})();
const MAC_KEY_LABELS = { Backspace: 'Delete', Delete: 'Forward Delete', Enter: 'Return' };
const KEY_BY_NAME = new Map(Object.keys(KEY_LABELS).map((k) => [k.toLowerCase(), k]));
const CHARACTER_KEY = /^[A-Z0-9\-=[\]\\;',.\/`]$/;

// keyCode follows the keyboard layout, like system shortcuts do.
const BY_KEY_CODE = {
    8: 'Backspace', 9: 'Tab', 13: 'Enter', 32: 'Space', 33: 'PageUp', 34: 'PageDown', 35: 'End', 36: 'Home',
    37: 'Left', 38: 'Up', 39: 'Right', 40: 'Down', 45: 'Insert', 46: 'Delete',
    106: 'nummult', 107: 'numadd', 109: 'numsub', 110: 'numdec', 111: 'numdiv',
    186: ';', 187: '=', 188: ',', 189: '-', 190: '.', 191: '/', 192: '`', 219: '[', 220: '\\', 221: ']', 222: "'",
};
// With an IME active keyCode is 229, so the key is named by its `code` instead.
const BY_CODE = {
    Backspace: 'Backspace', Tab: 'Tab', Enter: 'Enter', NumpadEnter: 'Enter', Space: 'Space',
    PageUp: 'PageUp', PageDown: 'PageDown', End: 'End', Home: 'Home', Insert: 'Insert', Delete: 'Delete',
    ArrowLeft: 'Left', ArrowUp: 'Up', ArrowRight: 'Right', ArrowDown: 'Down',
    NumpadMultiply: 'nummult', NumpadAdd: 'numadd', NumpadSubtract: 'numsub', NumpadDecimal: 'numdec', NumpadDivide: 'numdiv',
    Semicolon: ';', Equal: '=', Comma: ',', Minus: '-', Period: '.', Slash: '/', Backquote: '`',
    BracketLeft: '[', Backslash: '\\', BracketRight: ']', Quote: "'",
};
const MODIFIER_KEYS = new Set(['Control', 'Alt', 'Shift', 'Meta', 'AltGraph', 'OS', 'Super', 'Hyper']);
const MODIFIER_KEY_CODES = new Set([16, 17, 18, 91, 92, 93, 224, 225]);

const RESERVED = {
    default: [
        'Ctrl+A', 'Ctrl+C', 'Ctrl+V', 'Ctrl+X', 'Ctrl+Z', 'Ctrl+Y', 'Ctrl+S', 'Ctrl+F', 'Ctrl+P', 'Ctrl+N', 'Ctrl+O',
        'Ctrl+W', 'Ctrl+T', 'Ctrl+Tab', 'Ctrl+Shift+C', 'Ctrl+Shift+V', 'Ctrl+Shift+Z', 'Ctrl+Shift+T',
        'Alt+Tab', 'Alt+F4', 'Ctrl+Alt+Delete',
    ],
    darwin: [
        'Command+A', 'Command+C', 'Command+V', 'Command+X', 'Command+Z', 'Command+S', 'Command+F', 'Command+P',
        'Command+N', 'Command+O', 'Command+W', 'Command+T', 'Command+Q', 'Command+H', 'Command+M', 'Command+Tab',
        'Command+Shift+V', 'Command+Shift+Z', 'Command+Shift+T',
    ],
};

function names(platform) {
    if (platform === 'darwin') return { Ctrl: 'Control', Alt: 'Option', Shift: 'Shift', Super: 'Command' };
    return { Ctrl: 'Ctrl', Alt: 'Alt', Shift: 'Shift', Super: platform === 'win32' ? 'Win' : 'Super' };
}

function displayOrder(platform) {
    return platform === 'darwin' ? ['Ctrl', 'Alt', 'Shift', 'Super'] : ['Super', 'Ctrl', 'Alt', 'Shift'];
}

function messagesFor(platform) {
    const n = names(platform);
    const hold = platform === 'darwin' ? `${n.Super}, ${n.Ctrl} or ${n.Alt}` : `${n.Ctrl}, ${n.Alt} or ${n.Super}`;
    const example = platform === 'darwin' ? 'Command + Shift + P' : 'Ctrl + Shift + P';
    return {
        needs_key: 'Add a letter, number or F-key to your shortcut.',
        unsupported_key: 'This key cannot be used in a shortcut. Try a letter, number or F-key.',
        too_many: `Use up to 3 keys, for example ${example}.`,
        needs_modifier: `Hold ${hold} while you press the key, or use an F-key on its own (like F9).`,
        reserved: 'Your computer and most apps already use this shortcut for everyday things, like copy and paste. Try a different one.',
        types_character: 'This key combination types a character on your keyboard. Try a different one.',
        altgr: `The AltGr key cannot be part of a shortcut. Use ${n.Ctrl} or ${n.Alt} instead.`,
        taken: 'Another app is already using this shortcut. Try a different one.',
        hint: `Hold ${hold} and press a letter or number, or press an F-key on its own. Press Esc to cancel.`,
        inactive: (label) => `Another app is using ${label} right now, so it will not hide or show Proxima. Choose a different shortcut.`,
    };
}

function canonical({ mods, key }) {
    return [...MODIFIERS.filter((m) => mods.includes(m)), key].join('+');
}

function parse(accelerator, platform) {
    if (typeof accelerator !== 'string' || !accelerator.trim() || accelerator.length > 64) return null;
    const mods = new Set();
    let key = null;
    for (const part of accelerator.split('+')) {
        const token = part.trim().toLowerCase();
        if (!token) return null;
        if (token === 'commandorcontrol' || token === 'cmdorctrl') {
            mods.add(platform === 'darwin' ? 'Super' : 'Ctrl');
        } else if (MOD_ALIASES[token]) {
            mods.add(MOD_ALIASES[token]);
        } else {
            const found = token === 'return' ? 'Enter' : KEY_BY_NAME.get(token);
            if (!found || key) return null;
            key = found;
        }
    }
    return key ? { mods: MODIFIERS.filter((m) => mods.has(m)), key } : null;
}

const reservedCache = new Map();
function reservedFor(platform) {
    const group = platform === 'darwin' ? 'darwin' : 'default';
    if (!reservedCache.has(group)) {
        reservedCache.set(group, new Set(RESERVED[group].map((a) => canonical(parse(a, platform)))));
    }
    return reservedCache.get(group);
}

function ruleProblem(mods, key, platform) {
    if (mods.length + 1 > MAX_KEYS) return 'too_many';
    if (!/^F\d+$/.test(key) && !mods.some((m) => m !== 'Shift')) return 'needs_modifier';
    if (reservedFor(platform).has(canonical({ mods, key }))) return 'reserved';
    return null;
}

function keyFromEvent(ev) {
    const kc = Number(ev.keyCode) || 0;
    const code = typeof ev.code === 'string' ? ev.code : '';
    if (kc === 27 || code === 'Escape') return null;
    if ((kc >= 65 && kc <= 90) || (kc >= 48 && kc <= 57)) return String.fromCharCode(kc);
    if (kc >= 112 && kc <= 135) return `F${kc - 111}`;
    if (kc >= 96 && kc <= 105) return `num${kc - 96}`;
    if (BY_KEY_CODE[kc]) return BY_KEY_CODE[kc];
    let m;
    if ((m = /^Key([A-Z])$/.exec(code)) || (m = /^Digit([0-9])$/.exec(code))) return m[1];
    if ((m = /^Numpad([0-9])$/.exec(code))) return `num${m[1]}`;
    if ((m = /^F([1-9]|1[0-9]|2[0-4])$/.exec(code))) return `F${m[1]}`;
    return BY_CODE[code] || null;
}

function modifiersFromEvent(ev, platform) {
    let ctrl = !!ev.ctrlKey;
    let alt = !!ev.altKey;
    if (ev.altGraph) {
        if (platform === 'win32') {
            // Windows treats AltGr as Ctrl+Alt, and so does its shortcut system.
            ctrl = true;
            alt = true;
        } else if (platform === 'darwin') {
            alt = true;
        } else {
            return null;
        }
    }
    const held = { Ctrl: ctrl, Alt: alt, Shift: !!ev.shiftKey, Super: !!ev.metaKey };
    return MODIFIERS.filter((m) => held[m]);
}

// AltGr or Ctrl+Alt (Option on macOS) types characters like @ or € on many layouts.
function typesCharacter(ev, mods, key, platform) {
    const has = (m) => mods.includes(m);
    if (platform === 'win32' && mods.length === 1 && has('Alt') && /^num[0-9]$/.test(key)) return true;
    if (!CHARACTER_KEY.test(key)) return false;
    const characterKeys = platform === 'darwin'
        ? has('Alt') && !has('Ctrl') && !has('Super')
        : has('Ctrl') && has('Alt') && !has('Super');
    if (!characterKeys) return false;
    const produced = typeof ev.key === 'string' ? ev.key : '';
    if (produced === 'Dead') return true;
    if ([...produced].length !== 1) return false;
    const base = typeof ev.base === 'string' && [...ev.base].length === 1 ? ev.base : '';
    if (base) return produced.toLowerCase() !== base.toLowerCase();
    // Without a layout map, only a printable ASCII result can be compared with the key.
    return /^[\x21-\x7e]$/.test(produced) && produced.toUpperCase() !== key;
}

function fromKeyEvent(ev, platform = process.platform) {
    if (!ev || typeof ev !== 'object') return { error: 'unsupported_key' };
    const key = keyFromEvent(ev);
    if (!key) {
        const modifierOnly = MODIFIER_KEYS.has(ev.key) || MODIFIER_KEY_CODES.has(Number(ev.keyCode));
        return { error: modifierOnly ? 'needs_key' : 'unsupported_key' };
    }
    const mods = modifiersFromEvent(ev, platform);
    if (!mods) return { error: 'altgr' };
    const problem = ruleProblem(mods, key, platform) || (typesCharacter(ev, mods, key, platform) ? 'types_character' : null);
    if (problem) return { error: problem };
    return { accelerator: canonical({ mods, key }) };
}

function normalize(accelerator, platform = process.platform) {
    const parsed = parse(accelerator, platform);
    if (!parsed || ruleProblem(parsed.mods, parsed.key, platform)) return null;
    return canonical(parsed);
}

function labelFor(accelerator, platform = process.platform) {
    const parsed = parse(accelerator, platform);
    if (!parsed) return '';
    const n = names(platform);
    const keyLabel = (platform === 'darwin' && MAC_KEY_LABELS[parsed.key]) || KEY_LABELS[parsed.key];
    return [...displayOrder(platform).filter((m) => parsed.mods.includes(m)).map((m) => n[m]), keyLabel].join(' + ');
}

function createWindowToggle({ getWindow, app = null, platform = process.platform }) {
    const mac = platform === 'darwin';
    const appCall = (name, ...args) => {
        if (mac && app && typeof app[name] === 'function') app[name](...args);
    };

    function current() {
        const win = getWindow();
        if (!win || (typeof win.isDestroyed === 'function' && win.isDestroyed())) return null;
        return win;
    }

    function isShown() {
        const win = current();
        return !!win && win.isVisible() && !win.isMinimized();
    }

    function show({ focus = true } = {}) {
        const win = current();
        if (!win) return false;
        appCall('show'); // macOS: also undoes Command-H
        if (win.isMinimized()) win.restore();
        win.show();
        if (focus) {
            win.focus();
            appCall('focus', { steal: true });
        }
        return true;
    }

    function hide() {
        const win = current();
        if (!win) return false;
        win.hide();
        appCall('hide'); // macOS: gives focus back to the previous app
        return true;
    }

    // Returns whether the window is visible afterwards.
    function toggle() {
        if (!current()) return false;
        if (isShown()) {
            hide();
            return false;
        }
        return show();
    }

    return { show, hide, toggle, isShown };
}

function createWindowShortcut(deps) {
    const { globalShortcut, loadSettings, saveSettings, onPress } = deps;
    const platform = deps.platform || process.platform;
    const now = deps.now || Date.now;
    const text = messagesFor(platform);
    const n = names(platform);
    const modifiers = displayOrder(platform).map((m) => [EVENT_FLAG[m], n[m]]);
    let current = null; // the saved shortcut
    let active = false; // registered with globalShortcut
    let paused = false;
    let pauseTimer = null;
    let lastPress = -Infinity;

    function pressed() {
        const t = now();
        const held = t - lastPress < HOLD_GAP_MS;
        lastPress = t;
        if (held) return;
        try {
            onPress();
        } catch (e) {
            console.warn('[Shortcut] Could not show or hide Proxima:', e && e.message);
        }
    }

    function turnOn(accelerator) {
        try {
            return globalShortcut.register(accelerator, pressed) === true;
        } catch (e) {
            console.warn(`[Shortcut] Could not turn on ${accelerator}:`, e && e.message);
            return false;
        }
    }

    function turnOff() {
        if (current && active) {
            try { globalShortcut.unregister(current); } catch (e) { }
        }
        active = false;
    }

    function save(accelerator) {
        try {
            const settings = { ...(loadSettings() || {}) };
            settings.toggleShortcut = accelerator || null;
            saveSettings(settings);
        } catch (e) {
            console.warn('[Shortcut] Could not save the shortcut:', e && e.message);
        }
    }

    function stopPauseTimer() {
        if (pauseTimer) clearTimeout(pauseTimer);
        pauseTimer = null;
    }

    function armPauseTimer() {
        stopPauseTimer();
        pauseTimer = setTimeout(() => {
            pauseTimer = null;
            resume();
        }, PAUSE_MAX_MS);
        if (pauseTimer && typeof pauseTimer.unref === 'function') pauseTimer.unref();
    }

    function status() {
        const label = current ? labelFor(current, platform) : '';
        return {
            success: true,
            shortcut: current ? { accelerator: current, label } : null,
            active,
            paused,
            warning: current && !active && !paused ? text.inactive(label) : null,
            hint: text.hint,
            modifiers,
        };
    }

    function fail(code) {
        return { success: false, code, error: text[code] || text.taken };
    }

    function start() {
        stopPauseTimer();
        turnOff();
        paused = false;
        let saved = null;
        try { saved = (loadSettings() || {}).toggleShortcut; } catch (e) { }
        current = normalize(saved, platform);
        if (current) {
            active = turnOn(current);
            if (!active) console.warn(`[Shortcut] ${current} is in use by another app, so the show/hide shortcut is off for now.`);
        }
        return status();
    }

    function refresh() {
        if (current && !active && !paused) active = turnOn(current);
        return status();
    }

    function pause() {
        turnOff();
        paused = true;
        armPauseTimer();
        return status();
    }

    function resume() {
        stopPauseTimer();
        paused = false;
        return refresh();
    }

    function apply(accelerator) {
        const wasPaused = paused;
        const hadActive = active;
        turnOff();
        if (!turnOn(accelerator)) {
            if (!wasPaused && hadActive && current) active = turnOn(current);
            if (wasPaused) armPauseTimer();
            return fail('taken');
        }
        stopPauseTimer();
        paused = false;
        current = accelerator;
        active = true;
        save(accelerator);
        return status();
    }

    function setFromKeys(keys) {
        const built = fromKeyEvent(keys, platform);
        if (built.error) {
            if (paused) armPauseTimer();
            return fail(built.error);
        }
        return apply(built.accelerator);
    }

    function clear() {
        stopPauseTimer();
        turnOff();
        paused = false;
        current = null;
        save(null);
        return status();
    }

    function stop() {
        stopPauseTimer();
        turnOff();
    }

    return { start, status, refresh, pause, resume, setFromKeys, clear, stop };
}

module.exports = {
    createWindowShortcut,
    createWindowToggle,
    fromKeyEvent,
    normalize,
    labelFor,
    MAX_KEYS,
    HOLD_GAP_MS,
    PAUSE_MAX_MS,
};
