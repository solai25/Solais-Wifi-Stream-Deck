"""OS helpers: LAN addresses, generated home-screen icon, Start Menu app list, run-at-login."""
import os
import socket
import struct
import sys
import zlib
from pathlib import Path

from . import store

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "WifiStreamDeck"


def ipv4_list():
    """Local IPv4 addresses, primary-route address first. Works offline (no packets are sent)."""
    found = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # UDP connect only selects a route
        found.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        found += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    out = []
    for ip in found:
        if ip not in out and not ip.startswith(("127.", "169.254.", "0.")):
            out.append(ip)
    return out


def make_icon(n=180):
    """Tiny 2x2 'deck' PNG for the iOS home-screen icon, built with zlib (no Pillow)."""
    cols = [(79, 140, 255), (16, 185, 129), (239, 68, 68), (139, 92, 246)]
    pad, gap = n // 7, n // 18
    cell = (n - 2 * pad - gap) // 2
    rects = [(pad + cx * (cell + gap), pad + cy * (cell + gap)) for cy in (0, 1) for cx in (0, 1)]
    raw = bytearray()
    for y in range(n):
        raw.append(0)  # PNG filter: none
        for x in range(n):
            c = (15, 17, 21)
            for (x0, y0), col in zip(rects, cols):
                if x0 <= x < x0 + cell and y0 <= y < y0 + cell:
                    c = col
            raw += bytes(c)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def list_apps():
    """Start Menu shortcuts -> [{'name', 'path'}] so the phone can pick programs by name."""
    if sys.platform != "win32":
        return []
    roots = [Path(os.environ.get("ProgramData", "")) / "Microsoft/Windows/Start Menu/Programs",
             Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"]
    apps = {}
    for r in roots:
        if r.is_dir():
            for p in r.rglob("*.lnk"):
                if "uninstall" not in p.stem.lower():
                    apps.setdefault(p.stem.lower(), {"name": p.stem, "path": str(p)})
    return sorted(apps.values(), key=lambda a: a["name"].lower())


def set_run_at_login(enabled):
    if sys.platform != "win32":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            exe = Path(sys.executable)
            if getattr(sys, "frozen", False):
                cmd = f'"{exe}" --minimized'
            else:
                w = exe.with_name("pythonw.exe")  # no console window
                cmd = f'"{w if w.exists() else exe}" "{store.ROOT / "app.py"}" --minimized'
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


def net_hint(ip):
    """Human label for well-known tethering / hotspot address ranges (shown in the PC app's address list)."""
    if ip.startswith("172.20.10."):
        return "iPhone hotspot / USB"
    if ip.startswith("192.168.42.") or ip.startswith("192.168.44."):
        return "Android USB tethering"
    if ip.startswith("192.168.137."):
        return "Windows hotspot"
    if ip.startswith("100."):
        return "Tailscale / VPN"
    return ""


def adb_reverse(port):
    """Android over USB: forward the phone's localhost:PORT to this PC (needs adb + USB debugging)."""
    import shutil
    import subprocess
    adb = shutil.which("adb")
    if not adb:
        return False, "adb not found. Install Android platform-tools and add it to PATH."
    try:
        r = subprocess.run([adb, "reverse", f"tcp:{port}", f"tcp:{port}"], capture_output=True, text=True, timeout=10,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    out = (r.stdout + r.stderr).strip()
    return r.returncode == 0, out or f"Done. On the phone open http://localhost:{port}/"
