"""Action validation + execution. Windows input injection uses ctypes SendInput (no third-party deps).

On non-Windows systems input actions are logged instead of executed (handy for testing)."""
import json
import logging
import os
import re
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from . import keys

log = logging.getLogger("deck")
IS_WIN = sys.platform == "win32"
INPUT_LOCK = threading.Lock()  # serialises keyboard injection so macros don't interleave mid-chord

TYPES = ("hotkey", "text", "open", "url", "command", "media", "system", "delay", "http", "light", "audio", "sound", "obs")
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
AUDIO_OPS = {
    "out_mute_toggle": "Speakers: toggle mute", "out_mute": "Speakers: mute", "out_unmute": "Speakers: unmute",
    "out_volume_set": "Speakers: set volume %", "out_volume_up": "Speakers: volume up", "out_volume_down": "Speakers: volume down",
    "in_mute_toggle": "Microphone: toggle mute", "in_mute": "Microphone: mute", "in_unmute": "Microphone: unmute",
    "in_volume_set": "Microphone: set volume %", "in_volume_up": "Microphone: volume up", "in_volume_down": "Microphone: volume down",
    "set_output": "Switch speakers (device name)", "set_input": "Switch microphone (device name)"}
OBS_OPS = {
    "scene": "Switch scene", "record_toggle": "Recording: start/stop", "record_start": "Recording: start", "record_stop": "Recording: stop",
    "record_pause": "Recording: pause/resume", "stream_toggle": "Streaming: start/stop", "stream_start": "Streaming: start",
    "stream_stop": "Streaming: stop", "replay_toggle": "Replay buffer: start/stop", "replay_save": "Replay buffer: save clip",
    "virtualcam_toggle": "Virtual camera: toggle", "mute_toggle": "Audio input: toggle mute", "mute": "Audio input: mute",
    "unmute": "Audio input: unmute", "volume_set": "Audio input: set volume %", "source_toggle": "Source/camera: toggle",
    "source_show": "Source/camera: show", "source_hide": "Source/camera: hide"}
services = {}  # filled by app.py: "audio", "soundboard", "obs"
_gen = 0  # bumped by cancel_all(): running macros notice and stop
_tl = threading.local()


class Cancelled(Exception):
    pass


def cancel_all():
    global _gen
    _gen += 1


def _check():
    if getattr(_tl, "gen", _gen) != _gen:
        raise Cancelled("stopped")
MEDIA_LABELS = {"play_pause": "Play / Pause", "next": "Next track", "prev": "Previous track",
                "stop": "Stop", "volume_up": "Volume up", "volume_down": "Volume down", "volume_mute": "Mute"}
SYSTEM_LABELS = {"lock": "Lock PC", "monitor_off": "Turn monitors off"}
MAX_TOTAL_DELAY_MS = 60_000

# ---------------------------------------------------------------- low-level input
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _U(ctypes.Union):  # MOUSEINPUT is the largest member: keeps sizeof(INPUT) correct (40 on x64)
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = wintypes.UINT
    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    def _kb(vk, up=False, uni=False, scan=0):
        flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_UNICODE if uni else 0)
        if not uni and vk in keys.EXTENDED:
            flags |= KEYEVENTF_EXTENDEDKEY
        i = INPUT(type=1)  # INPUT_KEYBOARD
        i.u.ki = KEYBDINPUT(0 if uni else vk, scan if uni else 0, flags, 0, 0)
        return i

    def _send(events):
        arr = (INPUT * len(events))(*events)
        if user32.SendInput(len(events), arr, ctypes.sizeof(INPUT)) != len(events):
            raise OSError("Input was blocked (is the target window running as administrator?)")
else:
    def _kb(vk, up=False, uni=False, scan=0):
        return ("kb", vk, "up" if up else "down", "unicode" if uni else "vk", scan)

    def _send(events):
        log.info("[dry-run] input %s", events)

# ---------------------------------------------------------------- validation


def validate(a):
    """Return a cleaned copy of an action dict or raise ValueError."""
    if not isinstance(a, dict) or a.get("type") not in TYPES:
        raise ValueError("unknown action type")
    t = a["type"]

    def s(k, n):
        return str(a.get(k) or "").strip()[:n]

    if t == "hotkey":
        return {"type": t, "keys": "+".join(keys.parse(a.get("keys")))}
    if t == "text":
        txt = str(a.get("text") or "")
        if not txt:
            raise ValueError("text is empty")
        return {"type": t, "text": txt[:2000], "enter": bool(a.get("enter"))}
    if t == "open":
        path = s("path", 500).strip('"')
        if not path:
            raise ValueError("program/file path is empty")
        return {"type": t, "path": path, "args": s("args", 500)}
    if t == "url":
        u = s("url", 2000)
        if not u:
            raise ValueError("URL is empty")
        if "://" not in u and not u.startswith("mailto:"):
            u = "https://" + u
        return {"type": t, "url": u}
    if t == "command":
        if not s("command", 1000):
            raise ValueError("command is empty")
        return {"type": t, "command": s("command", 1000), "hidden": a.get("hidden", True) is not False}
    if t == "media":
        if a.get("key") not in keys.MEDIA:
            raise ValueError("unknown media key")
        return {"type": t, "key": a["key"]}
    if t == "system":
        if a.get("op") not in SYSTEM_LABELS:
            raise ValueError("unknown system action")
        return {"type": t, "op": a["op"]}
    if t == "http":
        url = s("url", 2000)
        if not re.match(r"https?://", url, re.I):
            raise ValueError("URL must start with http:// or https://")
        method = str(a.get("method") or "GET").upper()
        if method not in HTTP_METHODS:
            raise ValueError("unknown HTTP method")
        return {"type": t, "method": method, "url": url, "headers": str(a.get("headers") or "")[:1000],
                "body": str(a.get("body") or "")[:4000]}
    if t == "light":  # Elgato Key Light local API; other lights: use the HTTP action
        host = s("host", 100)
        if not re.fullmatch(r"[A-Za-z0-9.\-]+(:\d{2,5})?", host):
            raise ValueError("light address must be an IP or host name")
        op = a.get("op") if a.get("op") in ("on", "off", "toggle", "set") else "toggle"
        return {"type": t, "host": host, "op": op, "brightness": max(1, min(100, int(a.get("brightness") or 50))),
                "temperature": max(143, min(344, int(a.get("temperature") or 200)))}
    if t == "audio":
        if a.get("op") not in AUDIO_OPS:
            raise ValueError("unknown audio action")
        return {"type": t, "op": a["op"], "value": s("value", 200)}
    if t == "sound":
        return {"type": t, "id": s("id", 32)}  # empty id = stop all sounds
    if t == "obs":
        if a.get("op") not in OBS_OPS:
            raise ValueError("unknown OBS action")
        return {"type": t, "op": a["op"], "scene": s("scene", 200), "source": s("source", 200), "input": s("input", 200),
                "value": s("value", 10)}
    try:
        ms = int(a.get("ms") or 0)
    except (TypeError, ValueError):
        raise ValueError("delay must be a number of milliseconds") from None
    return {"type": "delay", "ms": max(0, min(5000, ms))}


def _svc(name):
    svc = services.get(name)
    if svc is None:
        raise RuntimeError(f"{name} is not available")
    return svc


def meta():
    """Static lists the web UI needs to build its editors."""
    return {"keys": keys.NAMES,
            "media": [{"id": k, "label": MEDIA_LABELS[k]} for k in keys.MEDIA],
            "system": [{"id": k, "label": v} for k, v in SYSTEM_LABELS.items()],
            "audio": [{"id": k, "label": v} for k, v in AUDIO_OPS.items()],
            "obs": [{"id": k, "label": v} for k, v in OBS_OPS.items()]}

# ---------------------------------------------------------------- executors


def _hotkey(a):
    vks = [keys.vk(n) for n in keys.parse(a["keys"])]
    with INPUT_LOCK:
        _send([_kb(v) for v in vks])
        time.sleep(0.02)  # some apps drop chords whose down/up arrive in the same tick
        _send([_kb(v, up=True) for v in reversed(vks)])


def _text(a):
    ev = []
    for ch in a["text"].replace("\r\n", "\n").replace("\r", "\n"):
        if ch in "\n\t":
            vk = 0x0D if ch == "\n" else 0x09
            ev += [_kb(vk), _kb(vk, up=True)]
            continue
        b = ch.encode("utf-16-le")  # emoji / non-BMP chars become surrogate pairs
        for u in struct.unpack(f"<{len(b) // 2}H", b):
            ev += [_kb(0, uni=True, scan=u), _kb(0, up=True, uni=True, scan=u)]
    if a.get("enter"):
        ev += [_kb(0x0D), _kb(0x0D, up=True)]
    with INPUT_LOCK:
        for i in range(0, len(ev), 200):
            _send(ev[i:i + 200])
            time.sleep(0.005)


def _media(a):
    vk = keys.MEDIA[a["key"]]
    with INPUT_LOCK:
        _send([_kb(vk), _kb(vk, up=True)])


def _open(a):
    path, args = os.path.expandvars(a["path"]), a.get("args", "").strip()
    if not args:
        if IS_WIN:
            os.startfile(path)  # exe, lnk, folder, document: whatever Windows would open
        else:
            subprocess.Popen(["xdg-open", path])
        return
    flags = 0x00000008 | 0x00000200 if IS_WIN else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(subprocess.list2cmdline([path]) + " " + args, cwd=os.path.dirname(path) or None,
                     creationflags=flags, close_fds=True)


def _url(a):
    if not webbrowser.open(a["url"]):
        raise RuntimeError("could not open a browser")


def _command(a):
    flags = 0
    if IS_WIN:
        flags = 0x08000000 if a.get("hidden", True) else 0x00000010  # CREATE_NO_WINDOW / CREATE_NEW_CONSOLE
    subprocess.Popen(a["command"], shell=True, creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _system(a):
    if not IS_WIN:
        return log.info("[dry-run] system %s", a["op"])
    if a["op"] == "lock":
        user32.LockWorkStation()
    else:  # monitor_off: WM_SYSCOMMAND / SC_MONITORPOWER / off
        user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)


def _delay(a):
    end = time.time() + a["ms"] / 1000
    while end - time.time() > 0:
        _check()
        time.sleep(min(0.05, max(0, end - time.time())))


def _http(a):
    headers = {}
    for line in a["headers"].splitlines():
        k, _, v = line.partition(":")
        if k.strip() and v.strip():
            headers[k.strip()] = v.strip()
    body = a["body"].encode() if a["body"] else None
    if body and not any(k.lower() == "content-type" for k in headers):
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(a["url"], data=body, method=a["method"], headers=headers)
    with urllib.request.urlopen(req, timeout=6) as r:  # raises HTTPError for 4xx/5xx
        r.read(65536)


def _light(a):
    host = a["host"] if ":" in a["host"] else a["host"] + ":9123"
    url = f"http://{host}/elgato/lights"
    if a["op"] == "toggle":
        with urllib.request.urlopen(url, timeout=4) as r:
            on = 0 if json.load(r)["lights"][0]["on"] else 1
    else:
        on = 0 if a["op"] == "off" else 1
    light = {"on": on}
    if a["op"] == "set":
        light.update(brightness=a["brightness"], temperature=a["temperature"])
    req = urllib.request.Request(url, data=json.dumps({"numberOfLights": 1, "lights": [light]}).encode(), method="PUT",
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=4).close()


def _audio(a):
    _svc("audio").do(a["op"], a["value"])


def _sound(a):
    sb = _svc("soundboard")
    sb.play_id(a["id"]) if a["id"] else sb.stop_all()


def _obs(a):
    _svc("obs").do(a)


_EXEC = {"hotkey": _hotkey, "text": _text, "open": _open, "url": _url, "command": _command, "media": _media,
         "system": _system, "delay": _delay, "http": _http, "light": _light, "audio": _audio, "sound": _sound, "obs": _obs}


def run(actions):
    """Run validated actions sequentially. Raises on the first failure or when cancel_all() is called."""
    if sum(a["ms"] for a in actions if a["type"] == "delay") > MAX_TOTAL_DELAY_MS:
        raise ValueError("total wait time exceeds 60 s")
    _tl.gen = _gen
    for a in actions:
        _check()
        _EXEC[a["type"]](a)
