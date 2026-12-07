"""Key names <-> Windows virtual-key codes, and shortcut parsing ("ctrl+shift+m")."""

MODS = {"ctrl": 0xA2, "shift": 0xA0, "alt": 0xA4, "win": 0x5B}

VK = {}
VK.update({chr(97 + i): 0x41 + i for i in range(26)})            # a-z
VK.update({str(i): 0x30 + i for i in range(10)})                   # 0-9
VK.update({f"f{i}": 0x6F + i for i in range(1, 25)})               # f1-f24
VK.update({
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21,
    "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "printscreen": 0x2C, "pause": 0x13, "capslock": 0x14, "numlock": 0x90,
    "scrolllock": 0x91, "menu": 0x5D,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF,
    "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
})
VK.update({f"num{i}": 0x60 + i for i in range(10)})
VK.update({"nummul": 0x6A, "numadd": 0x6B, "numsub": 0x6D, "numdec": 0x6E, "numdiv": 0x6F})

MEDIA = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2,
         "volume_up": 0xAF, "volume_down": 0xAE, "volume_mute": 0xAD}

# Keys that need KEYEVENTF_EXTENDEDKEY to be recognised correctly.
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x6F, 0x90, 0x5B, 0x5C, 0x5D}

NAMES = list(VK)  # canonical, UI-ordered list of non-modifier keys

ALIASES = {
    "control": "ctrl", "ctl": "ctrl", "windows": "win", "cmd": "win", "super": "win", "meta": "win",
    "option": "alt", "return": "enter", "escape": "esc", "del": "delete", "ins": "insert",
    "pgup": "pageup", "pgdn": "pagedown", "spacebar": "space", "bksp": "backspace",
    "prtsc": "printscreen", "prtscn": "printscreen", "plus": "=", "equals": "=", "minus": "-",
    "comma": ",", "period": ".", "slash": "/", "backslash": "\\", "semicolon": ";",
    "quote": "'", "backtick": "`", "lbracket": "[", "rbracket": "]",
}


def parse(combo):
    """'Ctrl + Shift + M' -> ['ctrl', 'shift', 'm'] (modifiers first, deduplicated)."""
    out = []
    for p in str(combo or "").replace(" ", "").lower().split("+"):
        if not p:
            continue
        p = ALIASES.get(p, p)
        if p not in MODS and p not in VK:
            raise ValueError(f"unknown key '{p}'")
        if p not in out:
            out.append(p)
    if not out:
        raise ValueError("shortcut is empty")
    return sorted(out, key=lambda p: p not in MODS)  # stable: mods first


def vk(name):
    return MODS.get(name) or VK[name]
