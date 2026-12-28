// Proxima — Remote Agent panel and permission prompts (renderer).

(function () {
    const MESSAGES = {
        link_unavailable: 'Proxima could not create your link right now. Press Try again.',
        no_internet: 'Proxima could not reach the internet. Check your connection, then press Try again.',
        setup_needed: 'The agent is still being installed. Wait a moment (see Diagnostics), then press Try again.',
        crashed: 'The agent stopped unexpectedly. Press Try again.',
        already_running: 'The agent is already running in another Proxima window on this PC. Close the other window, then press Try again.',
        unexpected: 'Something went wrong while creating your link. Press Try again. If it keeps happening, restart Proxima.',
    };
    const HOWTO = [
        ['ChatGPT', 'Open Plugins, press +, choose “Add custom MCP server”, paste your link, set sign-in to “None”, then Create.'],
        ['Claude', 'Open Settings → Connectors, choose “Add custom connector”, paste your link, then Add.'],
        ['Gemini', 'On gemini.google.com open Connected apps, add a custom app and paste your link. (Not available in every country yet.)'],
        ['Others', 'Any other app that can connect to an MCP server: add a remote / custom MCP server, paste your link, and set sign-in to “None” if asked.'],
    ];
    const ICONS = { running: '⏳', done: '✓', failed: '✗', blocked: '⛔' };

    let data = null;
    let queue = [];
    let restoreProvider = null;
    let notice = null;

    const $ = (id) => document.getElementById(id);

    function esc(text) {
        const d = document.createElement('div');
        d.textContent = text == null ? '' : String(text);
        return d.innerHTML;
    }

    function toast(message) {
        if (typeof showToast === 'function') showToast(message);
    }

    async function refresh() {
        if (!window.agentHub || !agentHub.remoteAgentStatus) return;
        data = await agentHub.remoteAgentStatus();
        queue = (data.pending || []).slice();
        render();
        renderApproval();
    }

    function stateOf() {
        if (!data) return 'off';
        const s = (data.status && data.status.state) || 'off';
        if (!data.config.enabled && s !== 'deleted') return 'off';
        return s;
    }

    function render() {
        if (!data || !$('ra-badge')) return;
        const state = stateOf();
        const st = data.status || {};
        const badge = $('ra-badge');
        const desc = $('ra-toggle-desc');
        const msg = $('ra-message');
        badge.className = 'status-badge ra-badge';
        $('ra-toggle').classList.toggle('active', !!data.config.enabled);

        let message = null;
        let tone = 'info';
        if (state === 'ready') {
            badge.textContent = 'On';
            badge.classList.add('on');
            desc.textContent = 'On. AI apps that have your link can use this PC while Proxima is open.';
        } else if (state === 'starting' || state === 'preparing') {
            badge.textContent = 'Setting up…';
            badge.classList.add('busy');
            desc.textContent = 'Getting your link ready. The first time can take a couple of minutes.';
        } else if (state === 'error') {
            badge.textContent = 'Needs attention';
            badge.classList.add('error');
            desc.textContent = 'The link is not working right now.';
            message = MESSAGES[st.error_code] || MESSAGES.unexpected;
            if (st.retry_in) {
                const mins = Math.max(1, Math.round(st.retry_in / 60));
                message += ` Proxima will also try again by itself in about ${mins} minute${mins === 1 ? '' : 's'}, or sooner if your network changes.`;
            }
            tone = 'error';
        } else {
            badge.textContent = 'Off';
            desc.textContent = 'Off. No AI app can reach this PC.';
        }
        if (!message && notice) {
            message = notice;
            tone = 'warn';
        }
        msg.hidden = !message;
        if (message) {
            msg.className = `ra-message ${tone}`;
            msg.textContent = message;
        }

        const url = state === 'ready' ? st.url : null;
        $('ra-link-box').hidden = !url;
        if (url) {
            $('ra-link').value = url;
            $('ra-link-note').textContent = 'Keep this link private: anyone with it can ask the agent to work on this PC. Risky actions, like deleting files, still ask you here first. The link can change when Proxima restarts; Proxima will tell you when it does.';
        }
        $('ra-retry').hidden = state !== 'error';
        $('ra-regenerate').disabled = state !== 'ready';
        $('ra-delete').disabled = !data.config.enabled && !url;

        $('ra-howto').innerHTML = HOWTO.map(([name, steps]) =>
            `<div class="ra-howto-item"><div class="ra-howto-name">${esc(name)}</div><div class="ra-howto-steps">${esc(steps)}</div></div>`
        ).join('');

        renderPermissions();
        renderActivity();
    }

    function renderPermissions() {
        const options = [['ask', 'Ask'], ['always', 'Always allow'], ['deny', 'Block']];
        $('ra-permissions').innerHTML = data.config.categoryList.map((c) => `
            <div class="ra-perm-row">
                <div><div class="ra-perm-label">${esc(c.label)}</div><div class="ra-perm-hint">${esc(c.hint)}</div></div>
                <div class="ra-seg">${options.map(([v, label]) =>
                    `<button class="${c.value === v ? 'sel-' + v : ''}" data-cat="${esc(c.id)}" data-val="${v}">${label}</button>`
                ).join('')}</div>
            </div>`).join('');
        $('ra-permissions').querySelectorAll('button').forEach((b) => {
            b.onclick = () => setPermission(b.dataset.cat, b.dataset.val);
        });
        $('ra-risks').innerHTML = data.config.riskList.map((r) => `
            <div class="ra-risk-row"><span>${esc(r.label)}</span>
                <div class="toggle-switch ${r.always ? 'active' : ''}" data-risk="${esc(r.id)}" title="Allow without asking"></div>
            </div>`).join('');
        $('ra-risks').querySelectorAll('.toggle-switch').forEach((t) => {
            t.onclick = () => setRisk(t.dataset.risk, !t.classList.contains('active'));
        });
    }

    function renderActivity() {
        const items = (data.activity || []).slice(0, 60);
        if (!items.length) {
            $('ra-activity').innerHTML = '<div class="ra-empty">Nothing yet. Actions the AI app takes on this PC show up here.</div>';
            return;
        }
        $('ra-activity').innerHTML = items.map((a) => {
            const time = a.time ? new Date(a.time * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '';
            const err = a.status === 'failed' && a.error ? `<div class="ra-act-err">${esc(a.error)}</div>` : '';
            const blocked = a.status === 'blocked' ? ' <span class="ra-act-err">(not allowed)</span>' : '';
            return `<div class="ra-act-row"><span class="ra-act-time">${esc(time)}</span>` +
                `<span class="ra-act-icon">${ICONS[a.status] || '•'}</span>` +
                `<div class="ra-act-text">${esc(a.summary || a.tool)}${blocked}${err}</div></div>`;
        }).join('');
    }

    function renderApproval() {
        const overlay = $('ra-approval-overlay');
        if (!overlay) return;
        const req = queue[0];
        if (!req) {
            if (overlay.classList.contains('active')) {
                overlay.classList.remove('active');
                if (restoreProvider) agentHub.showProvider(restoreProvider);
                restoreProvider = null;
            }
            return;
        }
        if (!overlay.classList.contains('active')) {
            if (typeof currentTab !== 'undefined' && currentTab && currentTab !== 'settings') {
                restoreProvider = currentTab;
                agentHub.hideBrowser();
            }
            overlay.classList.add('active');
        }
        $('ra-approval-queue').textContent = queue.length > 1 ? `1 of ${queue.length}` : '';
        $('ra-approval-cat').textContent = req.category_label || '';
        $('ra-approval-summary').textContent = req.summary || req.tool;
        const risks = req.risks || [];
        $('ra-approval-risks').innerHTML = risks.map((r) => `<span class="ra-risk-chip">⚠ ${esc(r.label)}</span>`).join('');
        $('ra-approval-details-wrap').hidden = !req.details;
        $('ra-approval-details').textContent = req.details || '';
        $('ra-approval-details-wrap').open = risks.length > 0;
        const riskText = risks.length ? ` and these risky actions: ${risks.map((r) => r.label.toLowerCase()).join(', ')}` : '';
        $('ra-always-note').textContent = `“Always allow” stops asking for ${req.category_label || 'this kind of action'}${riskText}. You can change it in Settings → Proxima Agent.`;
    }

    async function answer(decision) {
        const req = queue[0];
        if (!req) return;
        queue.shift();
        renderApproval();
        const res = await agentHub.remoteAgentAnswer(req.id, decision);
        if (res && !res.success && res.error) toast(res.error);
        if (decision === 'always') refresh();
    }

    async function toggle() {
        if (!data) await refresh();
        notice = null;
        const res = data.config.enabled ? await agentHub.remoteAgentDisable() : await agentHub.remoteAgentEnable();
        if (res && res.error === 'setup_needed') toast('The agent is still being installed. Please try again in a moment.');
        refresh();
    }

    async function copyLink() {
        const url = $('ra-link').value;
        if (!url) return;
        await agentHub.copyToClipboard(url);
        toast('Link copied');
    }

    async function regenerate() {
        if (!confirm('Create a new link? The current link will stop working, and you will need to paste the new one into your AI apps.')) return;
        const res = await agentHub.remoteAgentRegenerate();
        if (res && !res.success) toast(res.error || 'Could not create a new link');
    }

    async function deleteLink() {
        if (!confirm('Delete your link? The agent will turn off and AI apps will no longer reach this PC. You can turn it on again later to get a new link.')) return;
        notice = null;
        await agentHub.remoteAgentDelete();
        toast('Link deleted');
        refresh();
    }

    async function retry() {
        notice = null;
        await agentHub.remoteAgentRetry();
        refresh();
    }

    async function setPermission(category, value) {
        const res = await agentHub.remoteAgentSetPermission(category, value);
        if (res && res.success) {
            data.config = res.config;
            renderPermissions();
        }
    }

    async function setRisk(risk, allowed) {
        const res = await agentHub.remoteAgentSetRisk(risk, allowed);
        if (res && res.success) {
            data.config = res.config;
            renderPermissions();
        }
    }

    async function clearActivity() {
        await agentHub.remoteAgentClearActivity();
        if (data) data.activity = [];
        renderActivity();
    }

    function onEvent(ev) {
        if (!data) return refresh();
        switch (ev.kind) {
            case 'status':
                data.status = ev.status;
                if (ev.status.reason === 'address_changed') {
                    notice = 'Your link has changed. Copy the new link into your AI apps.';
                } else if (ev.status.reason === 'regenerated') {
                    notice = 'New link ready. The old link no longer works; paste this one into your AI apps.';
                }
                if (ev.status.state === 'off') agentHub.remoteAgentStatus().then((d) => { data = d; render(); });
                render();
                break;
            case 'activity': {
                const list = data.activity || (data.activity = []);
                const i = ev.entry.call !== undefined ? list.findIndex((a) => a.call === ev.entry.call) : -1;
                if (i >= 0) list[i] = ev.entry; else list.unshift(ev.entry);
                if (list.length > 100) list.length = 100;
                renderActivity();
                break;
            }
            case 'approval':
                if (!queue.some((q) => q.id === ev.request.id)) queue.push(ev.request);
                renderApproval();
                break;
            case 'approval-closed':
                queue = queue.filter((q) => q.id !== ev.id);
                renderApproval();
                break;
            case 'config':
                data.config = ev.config;
                renderPermissions();
                break;
            default:
                break;
        }
    }

    if (window.agentHub && agentHub.onRemoteAgentEvent) agentHub.onRemoteAgentEvent(onEvent);
    refresh();

    window.remoteAgentUI = {
        refresh, toggle, copyLink, regenerate, deleteLink, retry, answer, clearActivity,
    };
})();
