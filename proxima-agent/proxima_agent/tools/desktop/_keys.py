"""Parses key combinations like "ctrl+s" or "tab tab enter" for the desktop backends."""
import re

MODIFIERS = {
    "ctrl": "ctrl", "control": "ctrl", "ctl": "ctrl",
    "alt": "alt", "option": "alt", "opt": "alt", "altgr": "alt",
    "shift": "shift",
    "win": "win", "windows": "win", "super": "win", "meta": "win",
    "cmd": "cmd", "command": "cmd",
}

NAMED_KEYS = {
    "enter": "enter", "return": "enter", "esc": "esc", "escape": "esc", "tab": "tab",
    "space": "space", "spacebar": "space", "backspace": "backspace", "bksp": "backspace",
    "delete": "delete", "del": "delete", "insert": "insert", "ins": "insert",
    "home": "home", "end": "end", "pageup": "pageup", "pgup": "pageup",
    "pagedown": "pagedown", "pgdn": "pagedown",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
    "printscreen": "printscreen", "prtsc": "printscreen", "menu": "menu", "apps": "menu",
    "capslock": "capslock", "numlock": "numlock", "scrolllock": "scrolllock", "pause": "pause",
}

_FKEY = re.compile(r"f([1-9]|1[0-9]|2[0-4])")
_COMBO = re.compile(r"((?:[A-Za-z]+\s*\+\s*)*)(.+)")


def _one(text: str):
    """("ctrl", "shift"), "s" for "ctrl+shift+s"; None when text is not a key combination."""
    m = _COMBO.fullmatch(text.strip())
    if not m:
        return None
    mods = [w.strip().lower() for w in m.group(1).split("+") if w.strip()]
    if any(w not in MODIFIERS for w in mods):
        return None
    raw = m.group(2).strip()
    low = raw.lower()
    if low in NAMED_KEYS:
        key = NAMED_KEYS[low]
    elif _FKEY.fullmatch(low):
        key = low
    elif len(raw) == 1 and mods:
        key = low if raw.isalpha() else raw
    else:
        return None
    return tuple(dict.fromkeys(MODIFIERS[w] for w in mods)), key


def parse_keys(text):
    """List of (modifiers, key) presses, or None when the text is not key presses."""
    if not isinstance(text, str) or not text.strip():
        return None
    single = _one(text)
    if single:
        return [single]
    tokens = [t for t in re.split(r"[\s,]+", text.strip()) if t]
    if len(tokens) > 1:
        presses = [_one(t) for t in tokens]
        if all(presses):
            return presses
    return None


_PYWINAUTO = {
    "enter": "{ENTER}", "esc": "{ESC}", "tab": "{TAB}", "space": "{SPACE}", "backspace": "{BACKSPACE}",
    "delete": "{DELETE}", "insert": "{INSERT}", "home": "{HOME}", "end": "{END}",
    "pageup": "{PGUP}", "pagedown": "{PGDN}", "up": "{UP}", "down": "{DOWN}", "left": "{LEFT}",
    "right": "{RIGHT}", "printscreen": "{PRTSC}", "menu": "{APPS}", "capslock": "{CAPSLOCK}",
    "numlock": "{NUMLOCK}", "scrolllock": "{SCROLLLOCK}", "pause": "{BREAK}",
}
_PYWINAUTO_SPECIAL = set("{}()+^%~[]")


def to_pywinauto(presses) -> str:
    out = []
    for mods, key in presses:
        if key in _PYWINAUTO:
            k = _PYWINAUTO[key]
        elif _FKEY.fullmatch(key):
            k = "{" + key.upper() + "}"
        elif key in _PYWINAUTO_SPECIAL:
            k = "{" + key + "}"
        else:
            k = key
        prefix = "".join({"ctrl": "^", "alt": "%", "shift": "+"}.get(m, "") for m in mods)
        seq = prefix + k
        if "win" in mods or "cmd" in mods:
            seq = "{VK_LWIN down}" + seq + "{VK_LWIN up}"
        out.append(seq)
    return "".join(out)


_XDOTOOL = {
    "enter": "Return", "esc": "Escape", "tab": "Tab", "space": "space", "backspace": "BackSpace",
    "delete": "Delete", "insert": "Insert", "home": "Home", "end": "End", "pageup": "Prior",
    "pagedown": "Next", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "printscreen": "Print", "menu": "Menu", "capslock": "Caps_Lock", "numlock": "Num_Lock",
    "scrolllock": "Scroll_Lock", "pause": "Pause",
}
_XDOTOOL_CHARS = {
    "+": "plus", "-": "minus", "=": "equal", ",": "comma", ".": "period", "/": "slash",
    ";": "semicolon", "'": "apostrophe", "[": "bracketleft", "]": "bracketright",
    "\\": "backslash", "`": "grave",
}


def to_xdotool(press) -> str:
    mods, key = press
    if key in _XDOTOOL:
        k = _XDOTOOL[key]
    elif _FKEY.fullmatch(key):
        k = key.upper()
    else:
        k = _XDOTOOL_CHARS.get(key, key)
    names = {"ctrl": "ctrl", "alt": "alt", "shift": "shift", "win": "super", "cmd": "super"}
    return "+".join([names[m] for m in mods] + [k])


# AppleScript key codes for keys "keystroke" cannot express.
MAC_KEY_CODES = {
    "enter": 36, "tab": 48, "space": 49, "backspace": 51, "esc": 53, "delete": 117,
    "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}


def to_applescript(press):
    """(kind, value, modifiers); kind is "code" or "char", and ctrl maps to Command."""
    mods, key = press
    names = {"ctrl": "command down", "cmd": "command down", "win": "command down",
             "alt": "option down", "shift": "shift down"}
    using = list(dict.fromkeys(names[m] for m in mods))
    if key in MAC_KEY_CODES:
        return "code", MAC_KEY_CODES[key], using
    if len(key) == 1:
        return "char", key, using
    return None
