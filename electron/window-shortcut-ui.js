// Proxima — Show/hide shortcut settings (renderer).

(function () {
    const MODIFIER_KEYS = new Set(['Control', 'Alt', 'Shift', 'Meta', 'AltGraph', 'OS', 'Super', 'Hyper']);
    const LISTEN_MS = 45 * 1000;
    const RETRY_MS = 1500;
    const WAITING = 'Press your keys…';
    const FALLBACK_MODIFIERS = [['ctrlKey', 'Ctrl'], ['altKey', 'Alt'], ['shiftKey', 'Shift'], ['metaKey', 'Win']];

    let status = null;
    let recording = false;
    let busy = false;
    let layout = null;
    let message = null;
    let listenTimer = null;

    const $ = (id) => document.getElementById(id);

    function toast(text) {
        if (typeof showToast === 'function') showToast(text);
    }

    async function call(name, ...args) {
        const hub = window.agentHub;
        if (!hub || typeof hub[name] !== 'function') return null;
        try {
            return await hub[name](...args);
        } catch (e) {
            return null;
        }
    }

    function update(res) {
        if (!res || !res.success) return false;
        status = res;
        // index-v2.html saves its own settings object; keep toggleShortcut in it current.
        if (typeof settings === 'object' && settings) {
            settings.toggleShortcut = status.shortcut ? status.shortcut.accelerator : null;
        }
        return true;
    }

    function setMessage(text, tone) {
        message = text ? { text, tone } : null;
    }

    function render() {
        const chip = $('ws-chip');
        if (!chip) return;
        const shortcut = status && status.shortcut;
        chip.classList.toggle('recording', recording);
        chip.classList.toggle('empty', !recording && !shortcut);
        chip.classList.toggle('inactive', !recording && !!shortcut && !!status.warning);
        if (!recording) chip.textContent = shortcut ? shortcut.label : 'Not set';

        const setBtn = $('ws-set');
        setBtn.hidden = recording;
        setBtn.textContent = shortcut ? 'Change' : 'Set shortcut';
        setBtn.disabled = busy;
        $('ws-remove').hidden = recording || !shortcut;
        $('ws-remove').disabled = busy;
        $('ws-cancel').hidden = !recording;
        $('ws-cancel').disabled = busy;

        let note = message;
        if (!note && recording && status && status.hint) note = { text: status.hint, tone: 'info' };
        if (!note && !recording && status && status.warning) note = { text: status.warning, tone: 'warn' };
        const box = $('ws-message');
        box.hidden = !note;
        box.className = note ? `ra-message ${note.tone}` : 'ra-message';
        box.textContent = note ? note.text : '';
    }

    function preview(e) {
        if (!recording || busy) return;
        const order = (status && status.modifiers) || FALLBACK_MODIFIERS;
        const held = order.filter(([flag]) => e[flag]).map(([, label]) => label);
        $('ws-chip').textContent = held.length ? `${held.join(' + ')} + …` : WAITING;
    }

    function armListenTimer() {
        clearTimeout(listenTimer);
        listenTimer = setTimeout(() => { if (recording) cancel(); }, LISTEN_MS);
    }

    async function record() {
        if (recording || busy) return;
        busy = true;
        setMessage(null);
        render();
        const res = await call('windowShortcutPause');
        busy = false;
        if (!update(res)) {
            setMessage('Proxima could not start listening for your keys. Please try again.', 'error');
            render();
            return;
        }
        layout = null;
        try {
            if (navigator.keyboard && typeof navigator.keyboard.getLayoutMap === 'function') {
                layout = await navigator.keyboard.getLayoutMap();
            }
        } catch (e) {
            layout = null;
        }
        recording = true;
        $('ws-chip').textContent = WAITING;
        armListenTimer();
        render();
    }

    async function cancel() {
        if (!recording) return;
        recording = false;
        clearTimeout(listenTimer);
        setMessage(null);
        render();
        update(await call('windowShortcutResume'));
        render();
    }

    async function submit(e) {
        const keys = {
            key: e.key,
            code: e.code,
            keyCode: e.keyCode,
            ctrlKey: e.ctrlKey,
            altKey: e.altKey,
            shiftKey: e.shiftKey,
            metaKey: e.metaKey,
            altGraph: typeof e.getModifierState === 'function' && e.getModifierState('AltGraph'),
            // Unmodified character of this key on the current keyboard layout.
            base: (layout && e.code && layout.get(e.code)) || '',
        };
        busy = true;
        render();
        const res = await call('windowShortcutSet', keys);
        busy = false;
        if (!recording) {
            render();
            return;
        }
        if (update(res)) {
            recording = false;
            clearTimeout(listenTimer);
            setMessage(null);
            render();
            toast(`Shortcut saved. Press ${status.shortcut.label} anywhere to hide or show Proxima.`);
            return;
        }
        setMessage((res && res.error) || 'Proxima could not save this shortcut. Please try again.', 'error');
        armListenTimer();
        $('ws-chip').textContent = WAITING;
        render();
    }

    async function remove() {
        if (recording || busy) return;
        busy = true;
        setMessage(null);
        render();
        const res = await call('windowShortcutClear');
        busy = false;
        if (update(res)) {
            toast('Shortcut removed');
        } else {
            setMessage('Proxima could not remove the shortcut. Please try again.', 'error');
        }
        render();
    }

    function onKeyDown(e) {
        if (!recording) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        if (busy || e.repeat) return;
        armListenTimer();
        if (e.key === 'Escape' || e.code === 'Escape') {
            cancel();
            return;
        }
        if (MODIFIER_KEYS.has(e.key)) {
            preview(e);
            return;
        }
        submit(e);
    }

    function onKeyUp(e) {
        if (!recording) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        preview(e);
    }

    async function load() {
        const section = $('ws-section');
        if (!section) return;
        if (!window.agentHub || typeof agentHub.windowShortcutResume !== 'function') {
            section.hidden = true;
            return;
        }
        // Resume, not status: a reload during recording must not leave the shortcut paused.
        let res = await call('windowShortcutResume');
        if (!res || !res.success) {
            await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
            res = await call('windowShortcutResume');
        }
        if (!recording) update(res);
        render();
    }

    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('keyup', onKeyUp, true);
    window.addEventListener('blur', () => { if (recording) cancel(); });
    document.addEventListener('visibilitychange', () => { if (recording && document.hidden) cancel(); });
    document.addEventListener('mousedown', (e) => {
        const row = $('ws-row');
        if (recording && row && !row.contains(e.target)) cancel();
    }, true);

    window.windowShortcutUI = { record, cancel, remove, refresh: load };
    load();
})();
