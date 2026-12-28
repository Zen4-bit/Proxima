import test from 'node:test';
import assert from 'node:assert';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

test('chats are not written to disk and the old enhanced-memory.json is deleted', async () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'proxima-mem-'));
    const dataDir = path.join(root, 'data');
    fs.mkdirSync(dataDir, { recursive: true });
    fs.writeFileSync(path.join(dataDir, 'enhanced-memory.json'), '{"sessions":{"x":{}}}');
    fs.writeFileSync(path.join(dataDir, 'enhanced-memory.json.corrupt-1'), 'old');
    fs.writeFileSync(path.join(dataDir, 'cost-log.json'), '[]');

    const saved = process.env.PROXIMA_DATA_DIR;
    process.env.PROXIMA_DATA_DIR = root;
    try {
        const mod = await import(`../../src/agentic/enhanced-memory.js?disk=${Date.now()}`);
        mod.removeLegacyMemoryFile();
        assert.deepEqual(fs.readdirSync(dataDir), ['cost-log.json']);

        const memory = new mod.EnhancedMemory();
        memory.addToSession('provider:claude', 'user', 'my secret plan', 'claude');
        await new Promise((r) => setTimeout(r, 1200));
        assert.deepEqual(fs.readdirSync(dataDir), ['cost-log.json']);
        assert.equal(memory.getStats().totalMessages, 1);
    } finally {
        if (saved === undefined) delete process.env.PROXIMA_DATA_DIR;
        else process.env.PROXIMA_DATA_DIR = saved;
        fs.rmSync(root, { recursive: true, force: true });
    }
});
