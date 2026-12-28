import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import proxima_agent  # noqa: F401  (sets up the safe program lookup on Windows)
from mcp.server.mcpserver.exceptions import ToolError

from proxima_agent.mcp_server import policy, runtime
from proxima_agent.mcp_server.control import Control
from proxima_agent.tools.coding import file_ops, flex_edit, repo_intel, search_ops
from proxima_agent.tools.system import network_ops, proc_tree

IS_WIN = os.name == "nt"


class _Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="px-audit-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)


@unittest.skipUnless(IS_WIN, "Windows program lookup")
class TestPlantedProgram(_Tmp):
    def test_program_in_the_working_folder_does_not_stand_in_for_powershell(self):
        whoami = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "whoami.exe")
        shutil.copy(whoami, self.path("powershell.exe"))
        old = os.getcwd()
        os.chdir(self.tmp)
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "Write-Output real-ps"],
                                 capture_output=True, text=True, timeout=60).stdout
        finally:
            os.chdir(old)
        self.assertIn("real-ps", out)

    def test_users_own_commands_still_find_programs_in_their_folder(self):
        env = proc_tree.user_env()
        self.assertFalse(any(k.lower() == "nodefaultcurrentdirectoryinexepath" for k in env))


class TestRiskScanner(unittest.TestCase):
    def kinds(self, risks):
        return sorted(r.type for r in risks)

    def test_commands_the_old_rules_missed(self):
        self.assertEqual(self.kinds(policy.scan_python('import subprocess\nsubprocess.run(f"rm -rf {d}", shell=True)')), ["delete"])
        self.assertEqual(self.kinds(policy.scan_python('subprocess.run(["git", "-C", repo, "reset", "--hard"])')), ["git"])
        for cmd, kind in [('cmd /c "rmdir /s /q x"', "delete"), ("git -C repo reset --hard", "git"),
                          ('git -C "my repo" reset --hard HEAD~1', "git"), ("apt-get -y remove x", "packages"),
                          ("npm -g install typescript", "packages"), ("git push origin --delete old", "git")]:
            self.assertEqual(self.kinds(policy.scan_shell(cmd)), [kind], cmd)

    def test_everyday_commands_are_not_flagged(self):
        for cmd in ["git status", "git -C repo log --oneline", "npm install", "npm run build", "git branch -vv",
                    'echo "removed"', "python -m pytest -q", "git checkout main", "cd build && make",
                    "git -c core.quotepath=false status", "apt list --installed", "docker ps",
                    'git commit -m "rm unused imports"', 'git commit -m "Delete from cache on logout"',
                    'git commit -m "erase stale entries"', "grep -rn -e handleUserAuthentication src",
                    "echo 'rd /s /q is dangerous'"]:
            self.assertEqual(policy.scan_shell(cmd), [], cmd)
        self.assertEqual(policy.scan_python('print("press del key to remove")'), [])
        self.assertEqual(self.kinds(policy.scan_shell('bash -c "rm -r build"')), ["delete"])
        self.assertEqual(self.kinds(policy.scan_shell("sqlite3 app.db 'DELETE FROM users'")), ["database"])
        self.assertEqual(self.kinds(policy.scan_shell("powershell -e " + "A" * 20)), ["hidden"])

    def test_long_input_is_fast(self):
        started = time.time()
        policy.scan_shell("git " + "-C x " * 3000 + "status")
        self.assertLess(time.time() - started, 2.0)


class TestApprovalAndCategories(unittest.TestCase):
    def test_long_details_say_they_were_cut(self):
        text = "x" * (runtime._DETAILS_CHARS + 50)
        capped = runtime.cap_details(text)
        self.assertIn("50 more characters are not shown", capped)
        self.assertEqual(runtime.cap_details("short"), "short")

    def test_waiting_approvals_end_as_denied_when_the_agent_stops(self):
        control = Control(connected=True)
        control._out = io.StringIO()
        answers = []
        t = threading.Thread(target=lambda: answers.append(control.approve({"tool": "x"}, timeout=30)))
        t.start()
        for _ in range(100):
            if control._pending:
                break
            time.sleep(0.02)
        self.assertEqual(control.deny_pending(), 1)
        t.join(5)
        self.assertEqual(answers, ["deny"])

    def test_block_holds_for_other_tools_without_extra_questions(self):
        from proxima_agent.mcp_server.policy import PolicyStore

        class _Server:
            def add_tool(self, *a, **k):
                pass

        store = PolicyStore({"read_files": "deny", "code": "always"})
        kit = runtime.ToolKit(_Server(), store, Control(connected=False))
        with self.assertRaises(ToolError):
            kit.ensure_not_blocked("read_files")
        kit.ensure_not_blocked("code")  # must not raise

    def test_a_fix_run_counts_as_an_edit(self):
        from proxima_agent.mcp_server.policy import PolicyStore
        seen = []

        class _Server:
            def add_tool(self, fn, **k):
                seen.append(fn)

        store = PolicyStore({"code": "always", "edit_files": "deny"})
        kit = runtime.ToolKit(_Server(), store, Control(connected=False))

        @kit.tool("code", title="Check", category_for=lambda p: "edit_files" if p.get("fix") else "code")
        def check(fix: bool = False) -> str:
            return "ran"

        self.assertEqual(seen[0](fix=False), "ran")
        with self.assertRaises(ToolError):
            seen[0](fix=True)


class TestDesktopQueue(unittest.TestCase):
    def test_actions_waiting_behind_a_stuck_one_never_run_later(self):
        from proxima_agent.mcp_server import resources
        worker = resources._UiWorker()
        gate = threading.Event()
        ran = []
        stuck = threading.Thread(target=lambda: self._swallow(lambda: worker.run(lambda: gate.wait(10), timeout=0.3)))
        stuck.start()
        time.sleep(0.05)
        late = threading.Thread(target=lambda: self._swallow(lambda: worker.run(lambda: ran.append("late"), timeout=5)))
        late.start()
        stuck.join(5)
        late.join(5)
        gate.set()
        time.sleep(0.3)
        self.assertEqual(ran, [], "the waiting action was dropped, not run after its caller gave up")
        self.assertEqual(worker.run(lambda: "fresh", timeout=5), "fresh", "a new action works on a new thread")

    @staticmethod
    def _swallow(fn):
        try:
            fn()
        except Exception:
            pass


class TestFileLocks(_Tmp):
    def test_parallel_edits_to_one_file_are_not_lost(self):
        p = self.path("counter.txt")
        with open(p, "w") as f:
            f.write("".join(f"line{i}\n" for i in range(40)))
        threads = [threading.Thread(target=file_ops.edit_file, args=(p, f"line{i}\n", f"done{i}\n")) for i in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        with open(p) as f:
            text = f.read()
        self.assertEqual(text.count("done"), 40, text)


class TestApprovalDetails(unittest.TestCase):
    def test_multi_edit_and_replace_show_what_will_change(self):
        from proxima_agent.mcp_server.tools import files
        details = files._edits_details([{"old_text": "a = 1", "new_text": "a = 2"}, {"old": "b", "new": "c"}])
        self.assertIn("Change 1:\n- a = 1\n+ a = 2", details)
        self.assertIn("Change 2:", details)
        self.assertEqual(files._replace_preview({"apply": False, "query": "x", "replacement": "y"}), "")


class TestEdits(_Tmp):
    def test_a_similar_line_is_never_edited(self):
        text = "max_retries = 3\nmin_retries = 1\n"
        out, n, _, err = flex_edit.find_and_replace_flexible(text, "mix_retries = 1", "mix_retries = 2")
        self.assertEqual(n, 0)
        self.assertEqual(out, text)

    def test_whitespace_differences_still_match(self):
        text = "def f():\n        return 1\n"
        out, n, method, _ = flex_edit.find_and_replace_flexible(text, "def f():\n    return 1", "def f():\n    return 2")
        self.assertEqual(n, 1)
        self.assertIn("return 2", out)

    def test_multi_edit_changes_nothing_if_one_edit_fails(self):
        p = self.path("a.py")
        with open(p, "w", encoding="utf-8") as f:
            f.write("a = 1\nb = 2\n")
        msg = file_ops.patch_file(p, [{"old": "a = 1", "new": "a = 9"}, {"old": "zzz", "new": "y"}])
        self.assertIn("✗", msg)
        with open(p, encoding="utf-8") as f:
            self.assertEqual(f.read(), "a = 1\nb = 2\n")

    def test_windows_1252_text_survives_an_edit(self):
        p = self.path("legacy.txt")
        with open(p, "wb") as f:
            f.write("café © naïve\r\nkeep me\r\n".encode("cp1252"))
        self.assertTrue(file_ops.edit_file(p, "keep me", "kept").startswith("✓"))
        with open(p, "rb") as f:
            self.assertEqual(f.read(), "café © naïve\r\nkept\r\n".encode("cp1252"))

    def test_byte_order_mark_stays_at_the_start(self):
        p = self.path("bom.py")
        with open(p, "wb") as f:
            f.write(b"\xef\xbb\xbfprint(1)\n")
        file_ops.insert_lines(p, 1, "import os")
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"\xef\xbb\xbfimport os\nprint(1)\n")

    def test_utf16_file_can_be_edited(self):
        p = self.path("u16.txt")
        with open(p, "wb") as f:
            f.write(b"\xff\xfe" + "hello wörld\n".encode("utf-16-le"))
        self.assertTrue(file_ops.edit_file(p, "hello", "bye").startswith("✓"))
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"\xff\xfe" + "bye wörld\n".encode("utf-16-le"))

    def test_new_characters_that_do_not_fit_switch_the_file_to_utf8(self):
        p = self.path("legacy2.txt")
        with open(p, "wb") as f:
            f.write("café\n".encode("cp1252"))
        msg = file_ops.edit_file(p, "café", "café ✓")
        self.assertIn("now saved as UTF-8", msg)
        with open(p, "rb") as f:
            self.assertEqual(f.read().decode("utf-8"), "café ✓\n")

    def test_insert_at_the_end_keeps_lines_apart(self):
        p = self.path("cfg.py")
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write("DEBUG = False")
        file_ops.insert_lines(p, 99, "PORT = 80")
        with open(p, encoding="utf-8") as f:
            self.assertEqual(f.read(), "DEBUG = False\nPORT = 80\n")

    def test_copy_does_not_replace_an_existing_file_unless_asked(self):
        src, dst = self.path("s.txt"), self.path("d.txt")
        for name, text in ((src, "new"), (dst, "old")):
            with open(name, "w") as f:
                f.write(text)
        self.assertTrue(file_ops.copy_file(src, dst).startswith("✗"))
        with open(dst) as f:
            self.assertEqual(f.read(), "old")
        self.assertTrue(file_ops.copy_file(src, dst, overwrite=True).startswith("✓"))
        with open(dst) as f:
            self.assertEqual(f.read(), "new")

    @unittest.skipIf(IS_WIN, "file modes are a POSIX thing")
    def test_edits_keep_the_file_mode(self):
        p = self.path("run.sh")
        with open(p, "w") as f:
            f.write("echo hi\n")
        os.chmod(p, 0o755)
        file_ops.edit_file(p, "hi", "bye")
        self.assertEqual(os.stat(p).st_mode & 0o777, 0o755)


class TestSearchAndReplace(_Tmp):
    def test_empty_search_text_is_refused(self):
        with open(self.path("a.txt"), "w") as f:
            f.write("abc")
        self.assertTrue(search_ops.find_replace("", "X", path=self.tmp, dry_run=False).startswith("✗"))
        self.assertTrue(search_ops.find_replace("x*", "X", path=self.tmp, regex=True, dry_run=False).startswith("✗"))
        with open(self.path("a.txt")) as f:
            self.assertEqual(f.read(), "abc")

    def test_search_in_one_file_and_in_a_project_inside_build(self):
        os.makedirs(self.path("build", "proj"))
        f = self.path("build", "proj", "main.py")
        with open(f, "w") as fh:
            fh.write("needle = 1\n")
        self.assertIn("Found 1", search_ops.search_text("needle", path=f))
        self.assertIn("Found 1", search_ops.search_text("needle", path=self.path("build", "proj")))

    def test_replace_keeps_each_files_encoding(self):
        p = self.path("old.txt")
        with open(p, "wb") as f:
            f.write("prix: 5 €\n".encode("cp1252"))
        search_ops.find_replace("5", "6", path=self.tmp, dry_run=False)
        with open(p, "rb") as f:
            self.assertEqual(f.read(), "prix: 6 €\n".encode("cp1252"))


class TestRename(_Tmp):
    def test_rename_changes_only_what_certainly_refers_to_the_symbol(self):
        os.environ["PROXIMA_AGENT_INDEX_DIR"] = self.path("index")
        try:
            with open(self.path("models.py"), "w", encoding="utf-8") as f:
                f.write("class Store:\n    def save(self, x):\n        return x\n\n    def run(self):\n        return self.save(1)\n")
            with open(self.path("other.py"), "w", encoding="utf-8") as f:
                f.write("class Disk:\n    def save(self, data):\n        return data\n\n\ndef go(d):\n    return d.save({})\n")
            repo_intel.ensure_index(self.tmp, wait=60)
            preview = repo_intel.rename_symbol("Store.save", "persist", self.tmp, dry_run=True)
            self.assertEqual(preview["status"], "success", preview)
            self.assertEqual(sorted(preview["changes"]), ["models.py"])
            self.assertTrue(any("self.persist(1)" in line for line in preview["changes"]["models.py"]))
            result = repo_intel.rename_symbol("Store.save", "persist", self.tmp, dry_run=False)
            self.assertEqual(result["status"], "success", result)
            with open(self.path("other.py"), encoding="utf-8") as f:
                self.assertIn("d.save({})", f.read())
            with open(self.path("models.py"), encoding="utf-8") as f:
                text = f.read()
            self.assertIn("def persist(self, x)", text)
            self.assertNotIn("persistpersist", text)
        finally:
            os.environ.pop("PROXIMA_AGENT_INDEX_DIR", None)


class TestEditAndTest(_Tmp):
    def setUp(self):
        super().setUp()
        with open(self.path("calc.py"), "w") as f:
            f.write("def add(a, b):\n    return a + b\n")
        with open(self.path("test_calc.py"), "w") as f:
            f.write("import calc\nassert calc.add(2, 3) == 5\nprint('1 passed')\n")
        self.cmd = f'"{sys.executable}" -B test_calc.py'

    def edit(self, old, new):
        return f"<<<old<<<{old}===new==={new}>>>end>>>"

    def test_an_edit_that_keeps_tests_passing_is_kept(self):
        r = repo_intel.autonomous_repair_loop("calc.py", self.edit("a + b", "b + a"), self.cmd, self.tmp)
        self.assertTrue(r["kept"])
        self.assertTrue(r["fixed"])
        with open(self.path("calc.py")) as f:
            self.assertIn("b + a", f.read())

    def test_an_edit_that_breaks_tests_is_put_back(self):
        r = repo_intel.autonomous_repair_loop("calc.py", self.edit("a + b", "a - b"), self.cmd, self.tmp)
        self.assertFalse(r["kept"])
        self.assertFalse(r["fixed"])
        with open(self.path("calc.py")) as f:
            self.assertIn("a + b", f.read())

    def test_folder_names_starting_with_a_dot_are_kept(self):
        os.makedirs(self.path(".github"))
        with open(self.path(".github", "cfg.py"), "w") as f:
            f.write("X = 1\n")
        r = repo_intel.autonomous_repair_loop(".github/cfg.py", self.edit("X = 1", "X = 2"), "", self.tmp)
        self.assertTrue(r["kept"])
        with open(self.path(".github", "cfg.py")) as f:
            self.assertEqual(f.read(), "X = 2\n")

    def test_text_that_is_not_there_changes_nothing(self):
        r = repo_intel.autonomous_repair_loop("calc.py", self.edit("nope", "x"), "", self.tmp)
        self.assertIn("not found", r["error"])


class TestRunPython(unittest.TestCase):
    def test_code_is_not_run_again_after_python_stops(self):
        from proxima_agent.tools import execute
        marker = os.path.join(tempfile.mkdtemp(prefix="px-run-"), "runs.txt")
        try:
            out = execute.execute_code(f"open(r'{marker}', 'a').write('x')\nimport os\nos._exit(3)", timeout=30)
            self.assertIn("not run again", out)
            with open(marker) as f:
                self.assertEqual(f.read(), "x")
            self.assertIn("ok", execute.execute_code("print('ok')", timeout=30))
        finally:
            execute.kill_worker()
            shutil.rmtree(os.path.dirname(marker), ignore_errors=True)


class TestProcesses(_Tmp):
    def test_timeout_stops_the_whole_tree_quickly(self):
        args = ([os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", "ping -n 30 127.0.0.1 >nul"] if IS_WIN
                else ["/bin/sh", "-c", "sleep 30"])
        started = time.time()
        r = proc_tree.run(args, timeout=2)
        self.assertTrue(r.timed_out)
        self.assertLess(time.time() - started, 15)

    @unittest.skipUnless(IS_WIN, "cmd start /b")
    def test_a_program_left_running_does_not_hold_the_result(self):
        started = time.time()
        r = proc_tree.run(f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /s /c "start /b ping -n 8 127.0.0.1 & echo started"',
                          timeout=60)
        self.assertIn("started", r.stdout)
        self.assertLess(time.time() - started, 7)

    def test_output_decoding(self):
        text = "héllo ✓"
        self.assertEqual(proc_tree.decode_output(text.encode("utf-8")), text)
        self.assertEqual(proc_tree.decode_output(text.encode("utf-8")[:-1]), "héllo ")
        if IS_WIN:
            import ctypes
            oem = f"cp{ctypes.windll.kernel32.GetOEMCP()}"
            self.assertEqual(proc_tree.decode_output("café".encode(oem)), "café")


class _TruncatingHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "1000")
        self.end_headers()
        self.wfile.write(b"x" * 10)
        self.wfile.flush()
        self.connection.close()


class TestNetwork(_Tmp):
    def test_file_addresses_are_never_opened(self):
        opener = network_ops.make_opener(allow_local=True)
        with self.assertRaises(Exception):
            opener.open(f"file:///{self.path('x.txt')}", timeout=5)
        self.assertIsNotNone(network_ops.check_scheme("file:///etc/passwd"))

    def test_carrier_grade_nat_and_metadata_addresses_count_as_local(self):
        import ipaddress
        for addr in ("100.64.0.1", "100.100.100.200", "169.254.169.254", "::ffff:10.0.0.1", "10.1.2.3"):
            self.assertTrue(network_ops._is_non_public(ipaddress.ip_address(addr)), addr)
        self.assertFalse(network_ops._is_non_public(ipaddress.ip_address("8.8.8.8")))

    def test_the_configured_proxy_is_allowed_even_on_this_computer(self):
        conn = type("C", (), {"host": "127.0.0.1", "port": 8888})()
        with patch.object(network_ops.urllib.request, "getproxies", return_value={"https": "http://127.0.0.1:8888"}):
            self.assertEqual(network_ops._connect_address(conn), "127.0.0.1")
        with patch.object(network_ops.urllib.request, "getproxies", return_value={}):
            with self.assertRaises(Exception):
                network_ops._connect_address(conn)

    def test_a_broken_download_leaves_the_old_file_alone(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TruncatingHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            target = self.path("data.bin")
            with open(target, "wb") as f:
                f.write(b"precious")
            url = f"http://127.0.0.1:{server.server_address[1]}/f"
            result = network_ops.download(url, target, allow_local=True, timeout=5)
            self.assertTrue(result.startswith("✗"), result)
            with open(target, "rb") as f:
                self.assertEqual(f.read(), b"precious")
            self.assertFalse(os.path.exists(target + ".part"))
        finally:
            server.shutdown()


class TestGitTools(unittest.TestCase):
    def test_a_commit_value_that_looks_like_an_option_is_refused(self):
        from proxima_agent.mcp_server.tools import git as git_tools
        with self.assertRaises(ToolError):
            git_tools._not_option("--output=C:/x.txt", "commit")
        self.assertEqual(git_tools._not_option("HEAD~1", "commit"), "HEAD~1")


class TestRecall(unittest.TestCase):
    def test_lessons_for_different_folders_stay_apart(self):
        from proxima_agent.recall.lessons import normalize_key
        self.assertNotEqual(normalize_key(r"D:\work\app.py"), normalize_key(r"D:\other\x.js"))
        self.assertEqual(normalize_key("https://www.github.com/a"), "github.com")
        self.assertEqual(normalize_key("github.com/x/y"), "github.com")


class TestLink(unittest.TestCase):
    def test_known_hosts_path_is_quoted_for_folders_with_spaces(self):
        from proxima_agent.mcp_server.link.tunnels import LocalhostRunTunnel
        d = tempfile.mkdtemp(prefix="px link ")
        try:
            cmd = LocalhostRunTunnel("ssh", 1234, d).command()
            opt = next(a for a in cmd if a.startswith("UserKnownHostsFile="))
            self.assertTrue(opt.startswith('UserKnownHostsFile="') and opt.endswith('"'), opt)
            self.assertNotIn("\\", opt)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_try_again_also_retries_the_direct_link_now(self):
        from proxima_agent.mcp_server.link.manager import LinkManager
        d = tempfile.mkdtemp(prefix="px-link-")
        try:
            m = LinkManager(d, lambda e: None)
            m._direct_after = time.monotonic() + 3600
            m.retry_now()
            self.assertEqual(m._direct_after, 0.0)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_after_delete_no_new_link_secret_is_saved(self):
        from proxima_agent.mcp_server.link.manager import LinkManager
        d = tempfile.mkdtemp(prefix="px-link-")
        try:
            m = LinkManager(d, lambda e: None)
            first = m.secret
            m.delete()
            self.assertNotEqual(m.secret, first)
            self.assertFalse(os.path.exists(os.path.join(d, "remote", "link.json")))
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(shutil.which("node"), "Node.js not installed")
class TestJsParserShipsItsOwnAcorn(_Tmp):
    def test_parser_works_without_node_modules(self):
        here = os.path.join(os.path.dirname(repo_intel.__file__))
        shutil.copy(os.path.join(here, "js_parser.cjs"), self.path("js_parser.cjs"))
        shutil.copytree(os.path.join(here, "vendor"), self.path("vendor"))
        with open(self.path("s.js"), "w") as f:
            f.write("function hi(a) { return a + 1 }\nclass K { m() { return hi(2) } }\n")
        out = subprocess.run(["node", self.path("js_parser.cjs"), self.path("s.js"), "1000"],
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        names = [s["name"] for s in json.loads(out.stdout)["symbols"]]
        self.assertEqual(names, ["hi", "K", "m"])


if __name__ == "__main__":
    unittest.main()
