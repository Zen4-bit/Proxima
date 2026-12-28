import test from 'node:test';
import assert from 'node:assert';
import { redactSecrets, findSecrets, HIDDEN } from '../../src/utils/secrets.js';

const fake = (prefix, n, ch = 'a') => prefix + ch.repeat(n);

test('hides known token formats and keeps the surrounding code', () => {
    const input = [
        'const aws = "AKIAIOSFODNN7EXAMPLE";',
        `const gh = "${fake('ghp_', 36)}";`,
        `const oa = "${fake('sk-proj-', 40, 'b')}";`,
        `const an = "${fake('sk-ant-api03-', 40, 'c')}";`,
        `const st = "${fake('sk_live_', 24, 'd')}";`,
        'const g = "AIza' + 'e'.repeat(35) + '";',
    ].join('\n');
    const { text, found, count } = redactSecrets(input);
    assert.equal(count, 6);
    for (const kind of ['AWS Access Key', 'GitHub Token', 'OpenAI Key', 'Anthropic Key', 'Stripe Key', 'Google API Key']) {
        assert.ok(found.includes(kind), kind);
    }
    assert.ok(!/AKIAIOSFODNN7EXAMPLE|ghp_a|sk-proj-b|sk-ant-|sk_live_d|AIzae/.test(text), text);
    assert.match(text, /const aws = "\[REDACTED\]";/);
});

test('hides values of password and key settings but keeps their names', () => {
    const env = 'DATABASE_PASSWORD=hunter2hunter2\nexport STRIPE_SECRET_KEY="abcdef123456"\nPORT=3000\n';
    const json = '{ "password": "correct horse battery", "user": "ravi" }';
    const url = 'postgres://admin:s3cretpass@db.example.com:5432/app';
    const { text } = redactSecrets([env, json, url].join('\n'));
    assert.match(text, /DATABASE_PASSWORD=\[REDACTED\]/);
    assert.match(text, /STRIPE_SECRET_KEY="\[REDACTED\]"/);
    assert.match(text, /PORT=3000/);
    assert.match(text, /"password": "\[REDACTED\]"/);
    assert.match(text, /"user": "ravi"/);
    assert.match(text, /postgres:\/\/admin:\[REDACTED\]@db\.example\.com/);
});

test('hides a whole private key block', () => {
    const key = '-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAx' + 'A'.repeat(60) + '\n' + 'B'.repeat(64) + '\n-----END RSA PRIVATE KEY-----';
    const { text, found } = redactSecrets(`before\n${key}\nafter`);
    assert.ok(found.includes('Private Key'));
    assert.ok(!text.includes('MIIEow'));
    assert.match(text, /before\n-----BEGIN PRIVATE KEY-----\n\[REDACTED\]\n-----END PRIVATE KEY-----\nafter/);
});

test('ordinary code is left alone', () => {
    const code = [
        'function add(a, b) { return a + b; }',
        'const id = "3f2504e0-4f89-11d3-9a0c-0305e82c3301";',
        'const tokenCount = estimateTokens(text);',
        'const password = getPassword();',
        'TIMEOUT_MS=5000',
    ].join('\n');
    const { text, count } = redactSecrets(code);
    assert.equal(count, 0);
    assert.equal(text, code);
    assert.deepEqual(findSecrets(code), []);
    assert.equal(HIDDEN, '[REDACTED]');
});
