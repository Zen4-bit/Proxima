"""Tool-call permissions: categories, risky-action detection and allow/ask/deny decisions."""
import ast
import io
import re
import threading
import tokenize
from dataclasses import dataclass

ASK = "ask"
ALWAYS = "always"
DENY = "deny"
_VALID = (ASK, ALWAYS, DENY)

CATEGORIES: dict[str, dict] = {
    "read_files": {"label": "Read files & folders", "default": ALWAYS},
    "edit_files": {"label": "Create & edit files", "default": ALWAYS},
    "code": {"label": "Code analysis", "default": ALWAYS},
    "git": {"label": "Git", "default": ALWAYS},
    "terminal": {"label": "Terminal commands", "default": ALWAYS},
    "python": {"label": "Run Python code", "default": ALWAYS},
    "browser": {"label": "Browser control", "default": ALWAYS},
    "desktop": {"label": "Desktop apps, mouse & keyboard", "default": ALWAYS},
    "screen": {"label": "Screenshots & reading the screen", "default": ALWAYS},
    "internet": {"label": "Internet requests & downloads", "default": ALWAYS},
    "memory": {"label": "Agent memory", "default": ALWAYS},
    "ai": {"label": "Ask other AI models", "default": ALWAYS},
    "system": {"label": "System info & checks", "default": ALWAYS},
}

RISK_TYPES: dict[str, str] = {
    "delete": "Deletes files or folders",
    "system": "Changes system settings",
    "disk": "Formats or partitions a disk",
    "power": "Shuts down or restarts the computer",
    "process": "Stops running programs",
    "packages": "Installs or removes software",
    "git": "Rewrites or deletes Git history",
    "database": "Deletes database data",
    "money": "Payments or purchases",
    "hidden": "Runs hidden or encoded code",
}

# Command start: line start, separator, space, bracket, or a quote after cmd /c, sh -c, powershell -c.
_START = (r"(^|[;&|\s(`]|(?:\bcmd(?:\.exe)?\s+/[cCkK]|\b(?:ba|z)?sh\s+-c|\b(?:powershell|pwsh)(?:\.exe)?"
          r"(?:\s+-\w+)*\s+-(?:c|command))\s+[\"'])")
# Options before a subcommand (apt-get -y remove, pip -q install).
_OPTS = r"(\s+-{1,2}[\w-]+(=\S+)?)*"
# git plus its global options (-C <dir>, -c name=value, --no-pager).
_GIT = (r"\bgit(\s+(-[Cc](\s+(\"[^\"]*\"|'[^']*'|[^\s\-]\S*))?|--[\w-]+(=\S+)?|-[abd-zABD-Z]))*\s+")

_SHELL_RULES: list[tuple[str, str]] = [
    (r"\brm\s+(-[a-zA-Z]*[rRf]|--recursive|--force)", "delete"),
    (_START + r"rm\s+[^\s-]", "delete"),
    (_START + r"(rmdir|rd)\s+", "delete"),
    (_START + r"(del|erase)\s+[^\s=]", "delete"),
    (r"\bRemove-Item\b|\bClear-Content\b|\bClear-RecycleBin\b", "delete"),
    (_START + r"(ri|rm|del|rmdir)\s+.*-(r|recurse|force)\b", "delete"),
    (r"\bshred\b|\bsrm\b", "delete"),
    (r"\b[Ff]ormat(-Volume|\s+[a-zA-Z]:)", "disk"),
    (r"\b(mkfs(\.\w+)?|fdisk|parted|diskpart|Clear-Disk|Initialize-Disk)\b", "disk"),
    (r"\bdd\s+if=", "disk"),
    (r"\bshutdown\s+[/-]|\b(reboot|poweroff|halt)\b|\b(Stop|Restart)-Computer\b", "power"),
    (r"\b(reg\s+(add|delete|import)|regedit)\b", "system"),
    (r"\b(New|Set|Remove)-ItemProperty\b", "system"),
    (r"\bchmod\s+(-R\s+)?[0-7]{3,4}\b|\bchown\b", "system"),
    (r"\b(icacls|takeown|cacls)\b", "system"),
    (r"\bsetx\b|\[Environment\]::SetEnvironmentVariable", "system"),
    (r"\b(iptables|ufw|netsh|New-NetFirewallRule|Set-NetFirewall\w*)\b", "system"),
    (r"\b(bcdedit|sc(\.exe)?\s+(delete|config|stop)|systemctl\s+(disable|mask|stop))\b", "system"),
    (r"\b(Set-ExecutionPolicy|Disable-WindowsOptionalFeature|Set-MpPreference)\b", "system"),
    (r"\b(ssh-keygen|gpg\s+--delete)", "system"),
    (r"\b(taskkill|Stop-Process|pkill|killall)\b|" + _START + r"kill\s+-?\d+", "process"),
    (r"\b(pip|pip3)" + _OPTS + r"\s+(install|uninstall)\b|\buv\s+pip\s+(install|uninstall)\b", "packages"),
    (r"\b(npm|pnpm|yarn)" + _OPTS + r"\s+(install|i|add)\b[^\n;&|]*\s(-g|--global)\b", "packages"),
    (r"\b(npm|pnpm|yarn)\s+(-g|--global)\s+(install|i|add)\b", "packages"),
    (r"\b(npm|pnpm|yarn)" + _OPTS + r"\s+(uninstall|remove|rm|un)\b", "packages"),
    (r"\b(winget|choco|scoop)" + _OPTS + r"\s+(install|uninstall|upgrade)\b", "packages"),
    (r"\b(apt|apt-get|dnf|yum|zypper|snap)" + _OPTS + r"\s+(install|remove|purge|autoremove|erase)\b"
     r"|\bpacman\s+-[A-Za-z]*[SR]", "packages"),
    (r"\bbrew\s+(install|uninstall|remove)\b|\b(Install|Uninstall)-(Package|Module)\b|\bmsiexec\b", "packages"),
    (_GIT + r"push\b[^\n;&|]*(--force|\s-f\b|--delete\b)", "git"),
    (_GIT + r"reset\b[^\n;&|]*--hard\b|" + _GIT + r"clean\s+-[a-zA-Z]*[fdx]", "git"),
    (_GIT + r"branch\b[^\n;&|]*\s(-[dD]|--delete)\b|" + _GIT + r"stash\s+(drop|clear)\b", "git"),
    (_GIT + r"(checkout|restore)\s+(--\s+)?\.(\s|$)", "git"),
    (_GIT + r"(filter-branch|filter-repo)\b|" + _GIT + r"push\s+\S+\s+:\S", "git"),
    # Case-sensitive: only upper-case SQL keywords count.
    (r"(?-i:\bDROP\s+(TABLE|DATABASE|SCHEMA|INDEX|COLLECTION)\b|\bTRUNCATE\s+(TABLE\s+)?\w|\bDELETE\s+FROM\b)", "database"),
    (r"\b(powershell|pwsh)(\.exe)?\b[^\n;&|]*\s-(e|en|enc|encodedcommand)\s+[A-Za-z0-9+/=]{16,}", "hidden"),
    (r"\b(Invoke-Expression|iex)\b", "hidden"),
    (r"\b(curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b[^|\n]*\|\s*(sh|bash|zsh|iex|python\d?|pwsh|powershell)\b", "hidden"),
    (r"\bFromBase64String\b|\bbase64\s+(-d|--decode)\b[^\n]*\|\s*(sh|bash)", "hidden"),
]

_PYTHON_RULES: list[tuple[str, str]] = [
    (r"\.unlink\s*\(|\.rmtree\s*\(|\bos\.(remove|rmdir|removedirs)\s*\(|\bsend2trash\b", "delete"),
    (r"\.rmdir\s*\(\s*\)|\.truncate\s*\(|\bdelete_path\s*\(", "delete"),
    (r"\bwinreg\.(Set|Delete|Create)\w*\s*\(", "system"),
    (r"(open|write_file|write_text|write_bytes|copy_file|move_file|Path)\s*\(\s*r?['\"](/etc/|/usr/|/boot/|/System/|C:[\\/]+Windows[\\/]|C:[\\/]+Program Files)", "system"),
    (r"\bos\.(chmod|chown)\s*\(", "system"),
    (r"\bos\.kill\s*\(|\bsignal\.SIGKILL\b|\bpsutil\.Process\([^)]*\)\.(kill|terminate)\s*\(", "process"),
    (r"\b(b64decode|a85decode|decompress)\s*\([\s\S]{0,300}\b(exec|eval)\s*\(", "hidden"),
    (r"\b(exec|eval)\s*\(\s*(compile|__import__|bytes|base64|codecs|zlib|marshal|bytearray)\b", "hidden"),
    (r"\b__import__\s*\(\s*['\"](os|subprocess|shutil|ctypes)['\"]", "hidden"),
    (r"\bctypes\.windll\.(kernel32|ntdll|advapi32)\b", "hidden"),
]

_UI_RULES: list[tuple[str, str]] = [
    (r"\b(pay|payment|purchase|checkout|place\s+(your\s+)?order|buy\s+now|complete\s+order|confirm\s+(and\s+)?pay|transfer\s+money|send\s+money)\b", "money"),
    (r"\b(delete\s+(account|repository|repo|project|all)|permanently\s+delete|empty\s+trash)\b", "delete"),
]


def _compile(rules):
    return [(re.compile(p, re.IGNORECASE | re.MULTILINE), t) for p, t in rules]


_SHELL = _compile(_SHELL_RULES)
# In Python strings a command must start the string or follow a separator, not a space.
_START_IN_STRING = _START.replace(r"[;&|\s(`]", r"[;&|(`]\s*").replace("(^|", r"(^\s*|", 1)
_SHELL_IN_STRINGS = _compile([(p.replace(_START, _START_IN_STRING), t) for p, t in _SHELL_RULES])
_PYTHON = _compile(_PYTHON_RULES)
_UI = _compile(_UI_RULES)


@dataclass(frozen=True)
class Risk:
    type: str
    label: str


_LITERAL_START = re.compile(r"^([rRbBuUfFtT]{0,2})('\'\'|\"\"\"|'|\")")


def _literal_text(token: str) -> str:
    """Decoded value of a string literal token (prefix, quotes and escapes removed)."""
    try:
        value = ast.literal_eval(token)
        if isinstance(value, str):
            return value
        if isinstance(value, bytes):
            return value.decode("latin-1")
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        pass
    m = _LITERAL_START.match(token)
    if not m:
        return token.strip("'\"")
    quote = m.group(2)
    body = token[m.end():]
    return body[:-len(quote)] if body.endswith(quote) else body


def _python_strings(code: str) -> str:
    """String literals of `code`, one per line, then each argument sequence joined as one command."""
    parts: list[str] = []
    runs: list[str] = []
    run: list[str] = []
    run_has_text = False

    def end_run():
        nonlocal run, run_has_text
        if run_has_text and len(run) > 1:
            runs.append(" ".join(run))
        run, run_has_text = [], False

    starts = {t for t in (getattr(tokenize, "FSTRING_START", None), getattr(tokenize, "TSTRING_START", None)) if t is not None}
    ends = {t for t in (getattr(tokenize, "FSTRING_END", None), getattr(tokenize, "TSTRING_END", None)) if t is not None}
    middles = {t for t in (getattr(tokenize, "FSTRING_MIDDLE", None), getattr(tokenize, "TSTRING_MIDDLE", None))
               if t is not None}
    depth = 0
    fpieces: list[str] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type in starts:
                depth += 1
                if depth == 1:
                    fpieces = []
                continue
            if depth:
                if tok.type in middles:
                    fpieces.append(tok.string)
                elif tok.type in ends:
                    depth -= 1
                    if depth == 0:
                        text = "".join(fpieces)
                        parts.append(text)
                        run.append(text)
                        run_has_text = True
                elif not fpieces or fpieces[-1] != "X":
                    fpieces.append("X")
                continue
            if tok.type == tokenize.STRING:
                text = _literal_text(tok.string)
                parts.append(text)
                run.append(text)
                run_has_text = True
            elif tok.type == tokenize.NAME:
                run.append("X")
            elif tok.type == tokenize.OP and tok.string == ",":
                continue
            elif tok.type in (tokenize.NL, tokenize.COMMENT):
                continue
            else:
                end_run()
        end_run()
    except (tokenize.TokenError, IndentationError, SyntaxError):
        parts = [_literal_text(p) for p in
                 re.findall(r"(?s)('\'\'.*?'\'\'|\"\"\".*?\"\"\"|'[^'\n]*'|\"[^\"\n]*\")", code)]
        runs = []
    return "\n".join(parts + runs)


def _scan(compiled, text: str, found: dict) -> None:
    for rx, risk_type in compiled:
        if risk_type not in found and rx.search(text):
            found[risk_type] = Risk(risk_type, RISK_TYPES[risk_type])


# Message arguments (git -m, echo, ...) are not executed, so they are not scanned.
_MESSAGE_TEXT = re.compile(
    r"""((?:\s-m|\s--message(?:=|\s)|\s--title(?:=|\s)|\s--body(?:=|\s)|\b(?:echo|Write-Host|Write-Output|printf))\s*)("[^"\n]*"|'[^'\n]*')""",
    re.IGNORECASE)


def scan_shell(command: str) -> list[Risk]:
    found: dict[str, Risk] = {}
    if command:
        _scan(_SHELL, _MESSAGE_TEXT.sub(lambda m: m.group(1) + '""', command), found)
    return list(found.values())


def scan_python(code: str) -> list[Risk]:
    """Detects risky actions in Python code, including commands it passes to the shell."""
    found: dict[str, Risk] = {}
    if code:
        _scan(_PYTHON, code, found)
        _scan(_SHELL_IN_STRINGS, _python_strings(code), found)
    return list(found.values())


def scan_ui(*targets: str) -> list[Risk]:
    """Detects risky clicks or form submissions by their visible text."""
    found: dict[str, Risk] = {}
    for t in targets:
        if t:
            _scan(_UI, t, found)
    return list(found.values())


def make_risks(*risk_types: str) -> list[Risk]:
    return [Risk(t, RISK_TYPES[t]) for t in risk_types if t in RISK_TYPES]


class PolicyStore:
    """Permission settings; the Proxima app holds the source of truth."""

    def __init__(self, categories: dict | None = None, always_risks: list | None = None):
        self._lock = threading.Lock()
        self._categories = {cid: meta["default"] for cid, meta in CATEGORIES.items()}
        self._always_risks: set[str] = set()
        self.update(categories or {}, always_risks or [])

    def update(self, categories: dict | None = None, always_risks: list | None = None) -> None:
        with self._lock:
            for cid, value in (categories or {}).items():
                if cid in CATEGORIES and value in _VALID:
                    self._categories[cid] = value
            if always_risks is not None:
                self._always_risks = {r for r in always_risks if r in RISK_TYPES}

    def set_category(self, category: str, value: str) -> None:
        if category in CATEGORIES and value in _VALID:
            with self._lock:
                self._categories[category] = value

    def allow_risks(self, risk_types) -> None:
        with self._lock:
            self._always_risks.update(r for r in risk_types if r in RISK_TYPES)

    def category(self, category: str) -> str:
        with self._lock:
            return self._categories.get(category, ASK)

    def snapshot(self) -> dict:
        with self._lock:
            return {"categories": dict(self._categories), "always_risks": sorted(self._always_risks)}

    def unapproved(self, risks: list[Risk]) -> list[Risk]:
        with self._lock:
            return [r for r in risks if r.type not in self._always_risks]

    def decide(self, category: str, risks: list[Risk]) -> str:
        """Returns 'allow', 'ask' or 'deny' for one tool call."""
        setting = self.category(category)
        if setting == DENY:
            return "deny"
        if setting == ASK or self.unapproved(risks):
            return "ask"
        return "allow"
