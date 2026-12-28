// Runs the Python SDK in a Python child process against a local HTTP server.

import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const pythonEnv = require('../../electron/python-env.cjs');
const PY = pythonEnv.resolveInterpreter() || (process.platform === 'win32' ? 'python' : 'python3');

const SCRIPT = String.raw`
import asyncio, importlib.util, json, os, socket, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

hits = []

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, status, payload):
        out = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        try:
            self.wfile.write(out)
        except OSError:
            pass

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        hits.append({"path": self.path, "body": body, "auth": self.headers.get("authorization")})
        msg = body.get("message")
        if msg == "slow":
            time.sleep(2.5)
        if msg == "deny":
            return self._reply(401, {"error": {"message": "Invalid or missing API key"}})
        if self.path.endswith("/conversations/new"):
            return self._reply(400, {"error": {"message": "Unknown or disabled provider: x"}})
        self._reply(200, {"id": "c1", "model": "claude", "choices": [{"message": {"content": "pong"}, "finish_reason": "stop"}], "proxima": {"provider": "claude", "responseTimeMs": 7}})

    def do_GET(self):
        hits.append({"path": self.path, "auth": self.headers.get("authorization")})
        self._reply(200, {"data": [{"id": "claude"}], "success": True})

srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

data_dir = tempfile.mkdtemp()
json.dump({"port": port}, open(os.path.join(data_dir, "rest-port.json"), "w"))
json.dump({"key": "sk-saved-proxima"}, open(os.path.join(data_dir, "api-key.json"), "w"))
os.environ["PROXIMA_DATA_DIR"] = data_dir
for k in ("PROXIMA_REST_PORT", "PROXIMA_PORT", "PROXIMA_API_KEY"):
    os.environ.pop(k, None)

sys.path.insert(0, os.path.join(sys.argv[1], "sdk", "python"))
from proxima import Proxima, AsyncProxima, ProximaResponse, ProximaAPIError, ProximaAuthError

def dead_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

# 1. discovery, answer type, stream dropped
ai = Proxima()
assert ai.base_url == f"http://127.0.0.1:{port}/v1", ai.base_url
r = ai.chat("hi", stream=True)
assert isinstance(r, str) and isinstance(r, ProximaResponse)
assert r == "pong" and r.text == "pong" and str(r) == "pong"
assert (r.model, r.provider, r.finish_reason, r.response_time_ms) == ("claude", "claude", "stop", 7)
assert r.to_dict()["id"] == "c1"
assert json.dumps({"a": r}) == '{"a": "pong"}'
assert hits[-1]["auth"] == "Bearer sk-saved-proxima"
assert "stream" not in hits[-1]["body"]
assert hits[-1]["body"]["model"] == "auto"

# 2. PROXIMA_API_KEY wins over the saved key; an explicit key wins over both
os.environ["PROXIMA_API_KEY"] = "sk-env"
Proxima().chat("hi"); assert hits[-1]["auth"] == "Bearer sk-env"
Proxima(api_key="sk-explicit").chat("hi"); assert hits[-1]["auth"] == "Bearer sk-explicit"
os.environ.pop("PROXIMA_API_KEY")

# 3. old single-file call styles still work
old = Proxima(f"http://127.0.0.1:{port}", "sk-old", "gemini")
assert (old.api_key, old.default_model) == ("sk-old", "gemini")
old.chat("hi", function="translate", to="Hindi", from_lang="en")
assert hits[-1]["body"] == {"model": "gemini", "message": "hi", "function": "translate", "to": "Hindi", "from": "en"}, hits[-1]["body"]
assert Proxima(default_model="claude").default_model == "claude"
assert Proxima().get_models() == [{"id": "claude"}]

# 4. functions: no fixed provider is forced; URLs are analyzed as pages
ai.code("make a function"); assert hits[-1]["body"]["model"] == "auto"
ai.security_audit("x=1"); assert hits[-1]["body"]["model"] == "auto"
ai.analyze("https://example.com", question="what is it?")
assert hits[-1]["body"]["url"] == "https://example.com" and "message" not in hits[-1]["body"]

# 5. error types
try:
    ai.chat("deny"); raise SystemExit("expected ProximaAuthError")
except ProximaAuthError as e:
    assert isinstance(e, PermissionError) and e.status == 401
try:
    ai.new_conversation("x"); raise SystemExit("expected ProximaAPIError")
except ProximaAPIError as e:
    assert isinstance(e, RuntimeError) and e.status == 400 and "Unknown or disabled provider" in str(e)

# 6. a timeout is not sent again
before = len(hits)
try:
    Proxima(timeout=1).chat("slow"); raise SystemExit("expected TimeoutError")
except TimeoutError:
    pass
time.sleep(2)
assert len(hits) - before == 1, f"timeout was resent ({len(hits) - before} posts)"

# 7. a refused connection is retried, then reported
t0 = time.time()
try:
    Proxima(base_url=f"http://127.0.0.1:{dead_port()}", max_retries=2).chat("hi"); raise SystemExit("expected ConnectionError")
except ConnectionError as e:
    assert "Cannot connect to Proxima" in str(e), e
assert time.time() - t0 >= 0.9, "a refused connection should be retried after a pause"

# 8. async client: same behavior
async def run_async():
    try:
        import aiohttp  # noqa: F401
    except ImportError:
        print("ASYNC_SKIPPED")
        return
    async with AsyncProxima() as aai:
        r = await aai.chat("hi", stream=True)
        assert r == "pong" and r.model == "claude"
        assert hits[-1]["auth"] == "Bearer sk-saved-proxima" and "stream" not in hits[-1]["body"]
        assert await aai.get_models() == [{"id": "claude"}]
        try:
            await aai.chat("deny"); raise SystemExit("expected ProximaAuthError (async)")
        except ProximaAuthError:
            pass
    before = len(hits)
    async with AsyncProxima(timeout=1) as slow:
        try:
            await slow.chat("slow"); raise SystemExit("expected TimeoutError (async)")
        except TimeoutError:
            pass
    await asyncio.sleep(2)
    assert len(hits) - before == 1, "async timeout was resent"
    async with AsyncProxima(base_url=f"http://127.0.0.1:{dead_port()}", max_retries=2) as gone:
        try:
            await gone.chat("hi"); raise SystemExit("expected ConnectionError (async)")
        except ConnectionError as e:
            assert "Cannot connect to Proxima" in str(e), e

asyncio.run(run_async())
srv.shutdown()
print("PYTHON_SDK_OK")
`;

test('Python SDK: discovery, answer type, old call styles, errors and no resend', () => {
    const res = spawnSync(PY, ['-c', SCRIPT, ROOT], { encoding: 'utf8', timeout: 120000 });
    if (res.error && res.error.code === 'ENOENT') return test.skip('Python is not installed');
    if (/No module named 'requests'/.test(res.stderr || '')) return test.skip('requests is not installed');
    assert.equal(res.status, 0, `Python SDK check failed:\n${res.stdout}\n${res.stderr}`);
    assert.match(res.stdout, /PYTHON_SDK_OK/);
});
