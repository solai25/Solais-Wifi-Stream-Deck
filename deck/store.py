"""Persistence: atomic JSON stores with backup + corruption recovery, and schema sanitising.

Two files, deliberately separate:
  data/deck.json    buttons, sounds, appearance   (shareable / exportable)
  data/server.json  port, PIN, OBS login, paired devices (secrets, never exported)
Uploaded images/sounds live in data/media and data/sounds (content-addressed, see media.py).
"""
import ipaddress
import json
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

from . import actions

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("WSD_DATA", ROOT / "data"))  # portable: lives in the project folder
WEB = ROOT / "web"
ASSETS = ROOT / "assets"
MEDIA, SOUNDS = DATA / "media", DATA / "sounds"
MAX_BUTTONS, MAX_SOUNDS = 20, 30
IMG_RE = re.compile(r"^[0-9a-f]{20}\.png$")
SND_RE = re.compile(r"^[0-9a-f]{20}\.(wav|mp3|ogg|flac)$")

DEFAULT_BUTTONS = [
    {"label": "Play / Pause", "icon": "⏯", "color": "#3b82f6", "actions": [{"type": "media", "key": "play_pause"}]},
    {"label": "Mute", "icon": "🔇", "color": "#ef4444", "actions": [{"type": "media", "key": "volume_mute"}]},
    {"label": "Screenshot", "icon": "📸", "color": "#10b981", "actions": [{"type": "hotkey", "keys": "win+shift+s"}]},
    {"label": "Desktop", "icon": "🖥", "color": "#8b5cf6", "actions": [{"type": "hotkey", "keys": "win+d"}]},
]


def _int(v, lo, hi, d):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return d


def _color(v, d):
    return v if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) else d


def _dict(v):
    return v if isinstance(v, dict) else {}


def sanitize_deck(raw, strict=False):
    """Normalise deck config. strict=True (client input) raises ValueError with a helpful message;
    strict=False (disk) silently drops what it cannot understand so a bad file never bricks the app."""
    raw, ui = _dict(raw), _dict(_dict(raw).get("ui"))
    out_ui = {
        "columns": _int(ui.get("columns"), 0, 6, 0),  # 0 = auto
        "theme": ui.get("theme") if ui.get("theme") in ("dark", "light", "auto") else "dark",
        "accent": _color(ui.get("accent"), "#4f8cff"),
        "show_labels": bool(ui.get("show_labels", True)),
        "button_height": _int(ui.get("button_height"), 70, 200, 110),
        "gap": _int(ui.get("gap"), 4, 24, 12),
        "radius": _int(ui.get("radius"), 0, 40, 18),
        "haptics": bool(ui.get("haptics", True)),
    }
    src = raw.get("buttons")
    if src is None:
        src = DEFAULT_BUTTONS
    elif not isinstance(src, list):
        if strict:
            raise ValueError("buttons must be a list")
        src = DEFAULT_BUTTONS
    if strict and len(src) > MAX_BUTTONS:
        raise ValueError(f"maximum is {MAX_BUTTONS} buttons")
    buttons, seen = [], set()
    for bi, b in enumerate(src[:MAX_BUTTONS]):
        if not isinstance(b, dict):
            continue
        bid = str(b.get("id") or "")
        if not bid or bid in seen:
            bid = secrets.token_hex(4)
        seen.add(bid)
        acts = []
        for si, a in enumerate((b.get("actions") or [])[:30]):
            try:
                acts.append(actions.validate(a))
            except (ValueError, TypeError) as e:
                if strict:
                    raise ValueError(f"Button {bi + 1}, step {si + 1}: {e}") from None
        buttons.append({**_face(b, bid), "confirm": bool(b.get("confirm")),
                        "mode": "step" if b.get("mode") == "step" else "all",  # all = run every step, step = one step per tap
                        "repeat": _int(b.get("repeat"), 1, 99, 1), "actions": acts[:30]})
    sounds, seen = [], set()
    src = raw.get("sounds")
    if strict and isinstance(src, list) and len(src) > MAX_SOUNDS:
        raise ValueError(f"maximum is {MAX_SOUNDS} sounds")
    for sd in (src if isinstance(src, list) else [])[:MAX_SOUNDS]:
        if not isinstance(sd, dict) or not SND_RE.match(str(sd.get("file") or "")):
            continue
        sid = str(sd.get("id") or "")
        if not sid or sid in seen:
            sid = secrets.token_hex(4)
        seen.add(sid)
        sounds.append({**_face(sd, sid), "file": sd["file"], "fname": str(sd.get("fname") or "")[:60],
                       "volume": _int(sd.get("volume"), 0, 100, 100),
                       "mode": sd.get("mode") if sd.get("mode") in ("overlap", "restart", "toggle") else "overlap"})
    sb = _dict(raw.get("soundboard"))
    return {"version": 2, "seeded": bool(raw.get("seeded")), "ui": out_ui, "buttons": buttons, "sounds": sounds,
            "soundboard": {"volume": _int(sb.get("volume"), 0, 100, 100), "device": str(sb.get("device") or "")[:200]}}


def _face(d, did):
    """Shared look of deck buttons and sound buttons: label, emoji icon, optional PNG image, colour."""
    img = str(d.get("image") or "")
    clean = lambda v, n: re.sub(r"[\x00-\x1f\x7f]", " ", str(v or ""))[:n]  # noqa: E731
    return {"id": did, "label": clean(d.get("label"), 24), "icon": clean(d.get("icon"), 8),
            "image": img if IMG_RE.match(img) else "", "fit": "cover" if d.get("fit") == "cover" else "contain",
            "color": _color(d.get("color"), "#2b3140")}


def sanitize_srv(raw):
    raw = _dict(raw)
    s, a = _dict(raw.get("server")), _dict(raw.get("app"))
    pin = str(s.get("pin") or "")
    if not re.fullmatch(r"\d{4,8}", pin):
        pin = f"{secrets.randbelow(10 ** 6):06d}"
    host = str(s.get("host") or "0.0.0.0")
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        host = "0.0.0.0"
    devices = []
    for d in raw.get("devices") or []:
        if isinstance(d, dict) and d.get("hash"):
            devices.append({"id": str(d.get("id") or secrets.token_hex(4)), "name": str(d.get("name") or "Device")[:32],
                            "hash": str(d["hash"]), "created": _int(d.get("created"), 0, 2 ** 40, 0),
                            "last_seen": _int(d.get("last_seen"), 0, 2 ** 40, 0)})
    o = _dict(raw.get("obs"))
    return {"version": 1,
            "obs": {"enabled": bool(o.get("enabled", False)), "host": str(o.get("host") or "127.0.0.1")[:100],
                    "port": _int(o.get("port"), 1, 65535, 4455), "pw": str(o.get("pw") or "")[:2000]},
            "server": {"port": _int(s.get("port"), 1024, 65535, 8765), "host": host,
                       "require_pin": bool(s.get("require_pin", True)), "pin": pin,
                       "allow_edit": bool(s.get("allow_edit", True)), "preferred_ip": str(s.get("preferred_ip") or "")},
            "app": {"autostart_server": bool(a.get("autostart_server", True)),
                    "start_minimized": bool(a.get("start_minimized", False)),
                    "run_at_login": bool(a.get("run_at_login", False)),
                    "to_tray": bool(a.get("to_tray", False))},
            "devices": devices[-20:]}


class JsonStore:
    """Thread-safe JSON file. save() is atomic (tmp + os.replace) and keeps one .bak; load() falls back
    to the .bak and quarantines unreadable files instead of crashing. `rev` bumps on every save."""

    def __init__(self, name, sanitize):
        self.path, self.sanitize = DATA / name, sanitize
        self.lock = threading.RLock()
        self.rev = int(time.time())
        self.data = self._load()
        if not self.path.exists():
            self.save()

    def _load(self):
        DATA.mkdir(parents=True, exist_ok=True)
        for p in (self.path, self.path.with_name(self.path.name + ".bak")):
            try:
                return self.sanitize(json.loads(p.read_text("utf-8")))
            except FileNotFoundError:
                continue
            except Exception:
                shutil.copy2(p, p.with_name(f"{p.name}.corrupt-{int(time.time())}"))
        return self.sanitize({})

    def save(self):
        with self.lock:
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), "utf-8")
            if self.path.exists():
                shutil.copy2(self.path, self.path.with_name(self.path.name + ".bak"))
            os.replace(tmp, self.path)
            self.rev += 1

    def replace(self, data):
        with self.lock:
            self.data = data
            self.save()
