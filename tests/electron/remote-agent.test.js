import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { createRemoteAgent, CATEGORIES } = require('../../electron/agent/remote-agent.cjs');

function fakeChild() {
    const child = new EventEmitter();
    child.stdout = new PassThrough();
    child.stderr = new PassThrough();
    child.written = [];
    child.stdin = {
        destroyed: false,
        write(line) { child.written.push(JSON.parse(line)); return true; },
    };
    child.exitCode = null;
    child.kill = () => { child.exitCode = 0; child.emit('exit', 0); };
    child.say = (msg) => child.stdout.write(JSON.stringify(msg) + '\n');
    return child;
}

function setup(overrides = {}) {
    let settings = { providers: {} };
    const sent = [];
    const spawned = [];
    const asked = [];
    const agent = createRemoteAgent({
        loadSettings: () => JSON.parse(JSON.stringify(settings)),
        saveSettings: (s) => { settings = JSON.parse(JSON.stringify(s)); },
        getWindow: () => ({
            isDestroyed: () => false, isMinimized: () => false, isVisible: () => true,
            restore() {}, show() {}, focus() {},
            webContents: { send: (channel, data) => sent.push({ channel, data }) },
        }),
        resolvePython: () => 'python-fake',
        agentDir: () => process.cwd(),
        askAi: async (params) => { asked.push(params); return { ok: true, text: 'second opinion' }; },
        listAi: async () => ['claude', 'gemini'],
        notify: () => {},
        spawn: (cmd, args) => { const c = fakeChild(); c.cmd = cmd; c.args = args; spawned.push(c); return c; },
        ...overrides,
    });
    return { agent, sent, spawned, asked, getSettings: () => settings };
}

const tick = () => new Promise((r) => setTimeout(r, 20));

test('remote agent: every group runs without asking by default; risky actions are not pre-allowed', () => {
    const { agent } = setup();
    const { config } = agent.getStatus();
    assert.equal(config.enabled, false);
    for (const c of CATEGORIES) {
        assert.equal(config.categories[c.id], 'always', c.id);
    }
    assert.deepEqual(config.alwaysRisks, [], 'deleting, installing, payments and the like still ask first');
});

test('remote agent: a choice the user saved is kept', () => {
    const { agent } = setup();
    agent.setPermission('terminal', 'ask');
    agent.setPermission('browser', 'deny');
    const { config } = agent.getStatus();
    assert.equal(config.categories.terminal, 'ask');
    assert.equal(config.categories.browser, 'deny');
    assert.equal(config.categories.read_files, 'always');
});

test('remote agent: enable starts the server in connected mode and sends the policy on hello', async () => {
    const { agent, spawned, getSettings } = setup();
    assert.equal(agent.enable().success, true);
    assert.equal(getSettings().remoteAgent.enabled, true);
    assert.equal(spawned.length, 1);
    assert.deepEqual(spawned[0].args, ['-m', 'proxima_agent.mcp_server', '--connected']);
    spawned[0].say({ type: 'hello', tools: {} });
    await tick();
    const policy = spawned[0].written.find((m) => m.type === 'policy');
    assert.equal(policy.categories.system, 'always');
    assert.deepEqual(policy.always_risks, []);
});

test('remote agent: setup_needed when no Python environment is ready', () => {
    const { agent, spawned } = setup({ resolvePython: () => null });
    const res = agent.enable();
    assert.equal(res.success, false);
    assert.equal(res.error, 'setup_needed');
    assert.equal(spawned.length, 0);
    assert.equal(agent.getStatus().status.error_code, 'setup_needed');
});

test('remote agent: "always allow" approves, saves category and risks, and updates the server', async () => {
    const { agent, spawned, sent, getSettings } = setup();
    agent.enable();
    const child = spawned[0];
    child.say({ type: 'approval_request', id: 'r1', tool: 'run_command', category: 'terminal',
        category_label: 'Terminal commands', summary: 'Run: rm -rf build', risks: [{ type: 'delete', label: 'Deletes files or folders' }] });
    await tick();
    assert.ok(sent.some((s) => s.data.kind === 'approval' && s.data.request.id === 'r1'));
    assert.equal(agent.getStatus().pending.length, 1);

    assert.equal(agent.answerApproval('r1', 'always').success, true);
    const reply = child.written.find((m) => m.type === 'approval_response');
    assert.deepEqual(reply, { type: 'approval_response', id: 'r1', decision: 'always' });
    assert.equal(getSettings().remoteAgent.categories.terminal, 'always');
    assert.deepEqual(getSettings().remoteAgent.alwaysRisks, ['delete']);
    const policies = child.written.filter((m) => m.type === 'policy');
    assert.equal(policies.at(-1).categories.terminal, 'always');
    assert.equal(agent.getStatus().pending.length, 0);
    assert.equal(agent.answerApproval('r1', 'allow').success, false);
});

test('remote agent: unknown decisions are treated as deny', async () => {
    const { agent, spawned } = setup();
    agent.enable();
    spawned[0].say({ type: 'approval_request', id: 'r2', tool: 'x', category: 'git', risks: [] });
    await tick();
    agent.answerApproval('r2', 'whatever');
    assert.equal(spawned[0].written.find((m) => m.type === 'approval_response').decision, 'deny');
});

test('remote agent: answers ask_ai and list_ai calls from the server', async () => {
    const { agent, spawned, asked } = setup();
    agent.enable();
    spawned[0].say({ type: 'call', id: 'c1', method: 'ask_ai', params: { model: 'claude', message: 'hi' } });
    spawned[0].say({ type: 'call', id: 'c2', method: 'list_ai', params: {} });
    spawned[0].say({ type: 'call', id: 'c3', method: 'nope', params: {} });
    await tick();
    const results = Object.fromEntries(spawned[0].written.filter((m) => m.type === 'call_result').map((m) => [m.id, m]));
    assert.equal(asked[0].model, 'claude');
    assert.equal(results.c1.ok, true);
    assert.equal(results.c1.text, 'second opinion');
    assert.deepEqual(results.c2.models, ['claude', 'gemini']);
    assert.equal(results.c3.ok, false);
});

test('remote agent: activity updates are merged by call id', async () => {
    const { agent, spawned } = setup();
    agent.enable();
    spawned[0].say({ type: 'activity', call: 7, tool: 'read_file', summary: 'Read a.txt', status: 'running' });
    spawned[0].say({ type: 'activity', call: 7, tool: 'read_file', summary: 'Read a.txt', status: 'done', ms: 4 });
    await tick();
    const { activity } = agent.getStatus();
    assert.equal(activity.length, 1);
    assert.equal(activity[0].status, 'done');
});

test('remote agent: permissions validate input', () => {
    const { agent } = setup();
    assert.equal(agent.setPermission('terminal', 'deny').success, true);
    assert.equal(agent.getStatus().config.categories.terminal, 'deny');
    assert.equal(agent.setPermission('terminal', 'maybe').success, false);
    assert.equal(agent.setPermission('made_up', 'ask').success, false);
    assert.equal(agent.setRiskAllowed('delete', true).success, true);
    assert.deepEqual(agent.getStatus().config.alwaysRisks, ['delete']);
    assert.equal(agent.setRiskAllowed('bogus', true).success, false);
});

test('remote agent: regenerate and delete are sent to the running server', async () => {
    const { agent, spawned, getSettings } = setup();
    assert.equal(agent.regenerate().success, false);
    agent.enable();
    assert.equal(agent.regenerate().success, true);
    assert.equal(spawned[0].written.at(-1).type, 'regenerate');
    agent.deleteLink();
    assert.equal(spawned[0].written.at(-1).type, 'delete');
    assert.equal(getSettings().remoteAgent.enabled, false);
    spawned[0].emit('exit', 0);
    assert.equal(agent.getStatus().status.state, 'off');
    assert.equal(spawned.length, 1, 'no restart after delete');
});

test('remote agent: installs Python first when it is missing, then starts', async () => {
    let ready = false;
    let installs = 0;
    const { agent, spawned } = setup({
        resolvePython: () => (ready ? 'python-fake' : null),
        ensurePython: async () => { installs += 1; ready = true; return 'python-fake'; },
    });
    const res = agent.enable();
    assert.equal(res.success, true);
    assert.equal(res.pending, true);
    assert.equal(agent.getStatus().status.state, 'starting');
    await tick();
    assert.equal(installs, 1);
    assert.equal(spawned.length, 1);
});

test('remote agent: reports setup_needed when installing Python fails', async () => {
    const { agent, spawned } = setup({
        resolvePython: () => null,
        ensurePython: async () => { throw new Error('no internet'); },
    });
    agent.enable();
    await tick();
    assert.equal(spawned.length, 0);
    assert.equal(agent.getStatus().status.error_code, 'setup_needed');
});

test('remote agent: restarts after a crash, at most a few times', async () => {
    const { agent, spawned } = setup();
    agent.enable();
    spawned[0].emit('exit', 1);
    await new Promise((r) => setTimeout(r, 2200));
    assert.equal(spawned.length, 2, 'restarted once');
    agent.disable();
    spawned[1].emit('exit', 0);
    await new Promise((r) => setTimeout(r, 50));
    assert.equal(spawned.length, 2, 'no restart after turning off');
    assert.equal(agent.getStatus().status.state, 'off');
});

test('remote agent: status messages from the server are shown', async () => {
    const { agent, spawned } = setup();
    agent.enable();
    spawned[0].say({ type: 'status', state: 'ready', url: 'https://a-b.trycloudflare.com/mcp/abc' });
    await tick();
    assert.equal(agent.getStatus().status.url, 'https://a-b.trycloudflare.com/mcp/abc');
    spawned[0].say({ type: 'status', state: 'error', error_code: 'link_unavailable' });
    await tick();
    assert.equal(agent.getStatus().status.error_code, 'link_unavailable');
});
test('remote agent: a changed link raises a desktop notification', async () => {
    const notes = [];
    const { agent, spawned } = setup({ notify: (title, body) => notes.push({ title, body }) });
    agent.enable();
    spawned[0].say({ type: 'status', state: 'ready', url: 'https://one.trycloudflare.com/mcp/abc' });
    await tick();
    assert.equal(notes.length, 0);
    spawned[0].say({ type: 'status', state: 'ready', url: 'https://two.trycloudflare.com/mcp/abc', reason: 'address_changed' });
    await tick();
    assert.equal(notes.length, 1);
    assert.match(notes[0].title, /link changed/);
});
