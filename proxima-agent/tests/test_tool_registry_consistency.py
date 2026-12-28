"""Drift-protection tests for the agent's tool registry."""
import importlib
import inspect
import unittest


class TestRegistryCatalog(unittest.TestCase):
    """Every module/class/function/method in TOOL_REGISTRY must exist."""

    def test_every_registered_symbol_exists(self):
        from proxima_agent.tools import registry as R
        problems = []
        for cat, info in R.TOOL_REGISTRY.items():
            try:
                mod = importlib.import_module(info["module"])
            except Exception as e:  # pragma: no cover - reported as failure
                problems.append(f"{cat}: module {info['module']} import fail: {e}")
                continue
            cls = info.get("class")
            inst = info.get("instance")
            if cls and not hasattr(mod, cls):
                problems.append(f"{cat}: class {cls} missing in {info['module']}")
            if inst and not hasattr(mod, inst):
                problems.append(f"{cat}: instance {inst} missing in {info['module']}")
            for fn in info.get("functions", []):
                if not hasattr(mod, fn):
                    problems.append(f"{cat}: function {fn}() missing in {info['module']}")
            if cls and hasattr(mod, cls):
                klass = getattr(mod, cls)
                # Some "class" entries are actually FACTORY FUNCTIONS (e.g.
                # Desktop() returns a per-OS backend instance). Their methods
                # live on the returned object, not the factory symbol — so only
                # assert method existence for genuine classes; for a factory we
                # just confirm it's callable.
                if inspect.isclass(klass):
                    for m in info.get("key_methods", []):
                        if not hasattr(klass, m):
                            problems.append(f"{cat}: {cls}.{m}() missing")
                elif not callable(klass):
                    problems.append(f"{cat}: {cls} is neither a class nor callable")
        self.assertEqual(problems, [], "registry catalog drift:\n" + "\n".join(problems))


class TestDiscovery(unittest.TestCase):
    """Discovery helpers available inside run_python."""

    def test_every_category_import_line_runs(self):
        from proxima_agent.tools import registry as R
        problems = []
        for cat in R.TOOL_REGISTRY:
            try:
                exec(R.import_for(cat), {})
            except Exception as e:
                problems.append(f"{cat}: {R.import_for(cat)!r}: {e}")
        self.assertEqual(problems, [], "import drift:\n" + "\n".join(problems))

    def test_code_env_exposes_registry_discovery(self):
        from proxima_agent.tools import registry as R
        import proxima_agent.tools.code_env as CE
        self.assertIs(CE.list_tools, R.list_tools)
        self.assertIs(CE.describe_tool, R.describe_tool)
        self.assertIn("browser", CE.list_tools())
        out = CE.describe_tool("definitely_not_a_real_category")
        self.assertIsInstance(out, str)
        self.assertIn("Unknown category", out)

    def test_describe_tool_includes_import_line(self):
        from proxima_agent.tools import registry as R
        self.assertIn("ChromeBrowser", R.describe_tool("browser"))

class TestDesktopBackends(unittest.TestCase):
    """Desktop() is a factory; verify each OS backend class actually implements
    the methods the registry advertises, and that all three backends agree."""

    def test_backends_implement_registry_methods(self):
        from proxima_agent.tools import registry as R
        from proxima_agent.tools.desktop._windows import WindowsDesktop
        from proxima_agent.tools.desktop._mac import MacDesktop
        from proxima_agent.tools.desktop._linux import LinuxDesktop

        key_methods = R.TOOL_REGISTRY["desktop"]["key_methods"]
        problems = []
        for backend in (WindowsDesktop, MacDesktop, LinuxDesktop):
            for m in key_methods:
                if not hasattr(backend, m):
                    problems.append(f"{backend.__name__}.{m}() missing")
        self.assertEqual(problems, [], "desktop backend drift:\n" + "\n".join(problems))

    def test_backends_implement_documented_core_api(self):
        # Every OS backend must implement the DOCUMENTED core API (the methods
        # the factory docstring + tool_docs advertise to the agent), so the same
        # agent code works on Windows, macOS and Linux. Backends MAY add extra
        # forgiving aliases beyond this set; we only enforce the documented core.
        from proxima_agent.tools.desktop._windows import WindowsDesktop
        from proxima_agent.tools.desktop._mac import MacDesktop
        from proxima_agent.tools.desktop._linux import LinuxDesktop

        documented_core = {
            "windows", "connect", "is_connected", "elements", "ui_tree",
            "read_text", "click", "write_text", "select", "toggle_check",
            "click_menu", "type_keys", "focus", "screenshot", "close",
        }
        problems = []
        for backend in (WindowsDesktop, MacDesktop, LinuxDesktop):
            missing = {m for m in documented_core if not hasattr(backend, m)}
            if missing:
                problems.append(f"{backend.__name__} missing: {sorted(missing)}")
        self.assertEqual(problems, [], "desktop core-API drift:\n" + "\n".join(problems))

    def test_backends_have_identical_public_api(self):
        # All three OS backends MUST expose the exact same public method set
        # (core + forgiving aliases), so identical agent code runs on every OS.
        # If a method/alias is added to one backend, it must be added to all.
        from proxima_agent.tools.desktop._windows import WindowsDesktop
        from proxima_agent.tools.desktop._mac import MacDesktop
        from proxima_agent.tools.desktop._linux import LinuxDesktop

        def public(cls):
            return {n for n in dir(cls)
                    if not n.startswith("_") and callable(getattr(cls, n))}

        win, mac, lin = public(WindowsDesktop), public(MacDesktop), public(LinuxDesktop)
        self.assertEqual(win, mac, f"Windows/macOS public API differ: {sorted(win ^ mac)}")
        self.assertEqual(win, lin, f"Windows/Linux public API differ: {sorted(win ^ lin)}")


if __name__ == "__main__":
    unittest.main()
