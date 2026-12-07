"""Solai's Wifi Stream Deck - PC control panel.

    python app.py              GUI (default)
    python app.py --headless   server only, prints URL + PIN
    python app.py --minimized  start hidden/minimised (used by "start with Windows")
"""
import argparse
import logging
import queue
import secrets
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler

from deck import actions, secret, store, sysutil
from deck.obs import ObsClient
from deck.server import APP_NAME, DeckServer
from deck.soundboard import SoundBoard, seed_starter_sounds
from deck.winaudio import AudioControl


def setup_logging():
    store.DATA.mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(store.DATA / "deck.log", maxBytes=512_000, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    lg = logging.getLogger("deck")
    lg.addHandler(h)
    lg.setLevel(logging.INFO)


def build():
    """Create stores + services and wire them together."""
    deck = store.JsonStore("deck.json", store.sanitize_deck)
    srv = store.JsonStore("server.json", store.sanitize_srv)
    audio, sb, obs = AudioControl(), SoundBoard(deck), ObsClient()
    seed_starter_sounds(deck)
    o = srv.data["obs"]
    obs.configure(o["enabled"], o["host"], o["port"], secret.unprotect(o["pw"]))
    actions.services.update(audio=audio, soundboard=sb, obs=obs)
    return deck, srv, DeckServer(deck, srv, audio, sb, obs), obs


def run_headless(srv, server):
    server.start()
    s = srv.data["server"]
    for ip in sysutil.ipv4_list():
        print(f"  http://{ip}:{s['port']}/")
    print("PIN:", s["pin"] if s["require_pin"] else "(not required)")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.stop()


class Panel:
    def __init__(self, root, srv, server, obs, minimized):
        import tkinter as tk
        from tkinter import messagebox, ttk
        self.tk, self.ttk, self.mb = tk, ttk, messagebox
        self.root, self.srv, self.server, self.obs = root, srv, server, obs
        self.events, self.cmds, self.tray = queue.Queue(), queue.Queue(), None
        server.on_event = self.events.put
        s, a, o = srv.data["server"], srv.data["app"], srv.data["obs"]
        try:
            import pystray  # noqa: F401
            from PIL import Image  # noqa: F401
            self.tray_ok = True
        except Exception:
            self.tray_ok = False

        self.v_pin, self.v_edit = tk.BooleanVar(value=s["require_pin"]), tk.BooleanVar(value=s["allow_edit"])
        self.v_auto, self.v_min = tk.BooleanVar(value=a["autostart_server"]), tk.BooleanVar(value=a["start_minimized"])
        self.v_login, self.v_tray = tk.BooleanVar(value=a["run_at_login"]), tk.BooleanVar(value=a["to_tray"] and self.tray_ok)
        self.v_ip, self.v_port = tk.StringVar(), tk.StringVar(value=str(s["port"]))
        self.v_url, self.v_pinshow = tk.StringVar(), tk.StringVar()
        self.v_obs_on, self.v_obs_host = tk.BooleanVar(value=o["enabled"]), tk.StringVar(value=o["host"])
        self.v_obs_port, self.v_obs_pw, self.v_obs_status = tk.StringVar(value=str(o["port"])), tk.StringVar(), tk.StringVar()
        self._dev_sig = None

        root.title(APP_NAME)
        root.geometry("500x780")
        root.minsize(460, 700)
        self.set_icon()
        head = ttk.Frame(root, padding=(12, 10, 12, 0))
        head.pack(fill="x")
        if getattr(root, "_logo", None):
            ttk.Label(head, image=root._logo).pack(side="left")
        ttk.Label(head, text=APP_NAME, font=("Segoe UI", 15, "bold")).pack(side="left", padx=10)
        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        t1, t2, t3, t4 = (ttk.Frame(nb, padding=10) for _ in range(4))
        for t, name in ((t1, "Connect"), (t2, "OBS"), (t3, "Devices"), (t4, "Activity")):
            nb.add(t, text=name)

        # ---- Connect tab
        self.status = ttk.Label(t1, font=("Segoe UI", 11, "bold"))
        self.status.pack(anchor="w")
        row = ttk.Frame(t1)
        row.pack(fill="x", pady=6)
        ttk.Label(row, text="Address").pack(side="left")
        self.ipbox = ttk.Combobox(row, textvariable=self.v_ip, state="readonly", width=30)
        self.ipbox.pack(side="left", padx=6)
        self.ipbox.bind("<<ComboboxSelected>>", lambda e: self.on_ip())
        ttk.Button(row, text="↻", width=3, command=self.refresh_ips).pack(side="left")
        row = ttk.Frame(t1)
        row.pack(fill="x")
        ttk.Label(row, text="Port").pack(side="left")
        ttk.Entry(row, textvariable=self.v_port, width=6).pack(side="left", padx=6)
        ttk.Button(row, text="Apply", command=self.apply_port).pack(side="left")
        self.qr = tk.Canvas(t1, width=230, height=230, bg="white", highlightthickness=1, highlightbackground="#bbb")
        self.qr.pack(pady=8)
        ttk.Label(t1, text="Scan with the phone camera, or type the address in the browser.").pack()
        ttk.Entry(t1, textvariable=self.v_url, state="readonly", justify="center").pack(fill="x", pady=6)
        row = ttk.Frame(t1)
        row.pack(fill="x")
        ttk.Button(row, text="Copy address", command=self.copy_url).pack(side="left")
        ttk.Button(row, text="Open editor on this PC", command=self.open_local).pack(side="left", padx=6)
        self.toggle = ttk.Button(row, text="Stop", command=self.toggle_server)
        self.toggle.pack(side="right")
        row = ttk.Frame(t1)
        row.pack(fill="x", pady=(10, 4))
        ttk.Label(row, text="PIN").pack(side="left")
        ttk.Label(row, textvariable=self.v_pinshow, font=("Consolas", 14, "bold")).pack(side="left", padx=8)
        ttk.Button(row, text="New PIN", command=self.new_pin).pack(side="left")
        row = ttk.Frame(t1)
        row.pack(fill="x", pady=(0, 6))
        ttk.Button(row, text="USB: Android (adb)", command=self.adb).pack(side="left")
        ttk.Label(row, text="iPhone: plug in, turn on Personal Hotspot,\nthen pick the 172.20.10.x address.", font=("Segoe UI", 8)).pack(side="left", padx=8)
        for text, var, st in (("Require PIN to connect", self.v_pin, "normal"),
                              ("Allow editing buttons from phones", self.v_edit, "normal"),
                              ("Minimise / close to the system tray" + ("" if self.tray_ok else "  (pip install pystray pillow)"), self.v_tray,
                               "normal" if self.tray_ok else "disabled"),
                              ("Start server when the app opens", self.v_auto, "normal"),
                              ("Start minimised", self.v_min, "normal"),
                              ("Start with Windows", self.v_login, "normal")):
            ttk.Checkbutton(t1, text=text, variable=var, command=self.save_flags, state=st).pack(anchor="w", pady=1)

        # ---- OBS tab
        ttk.Label(t2, wraplength=420, text="In OBS: Tools → WebSocket Server Settings → enable the server, note the port and password. "
                  "Then enter them here. The password is stored encrypted for your Windows account.").pack(anchor="w", pady=(0, 8))
        ttk.Checkbutton(t2, text="Enable OBS control", variable=self.v_obs_on).pack(anchor="w")
        for label, var, show in (("Host", self.v_obs_host, ""), ("Port", self.v_obs_port, ""), ("Password", self.v_obs_pw, "•")):
            r = ttk.Frame(t2)
            r.pack(fill="x", pady=3)
            ttk.Label(r, text=label, width=10).pack(side="left")
            ttk.Entry(r, textvariable=var, show=show).pack(side="left", fill="x", expand=True)
        ttk.Label(t2, text="Leave the password blank to keep the saved one.", font=("Segoe UI", 8)).pack(anchor="w")
        r = ttk.Frame(t2)
        r.pack(fill="x", pady=8)
        ttk.Button(r, text="Save & connect", command=self.apply_obs).pack(side="left")
        ttk.Button(r, text="Forget saved password", command=lambda: self.apply_obs(clear=True)).pack(side="left", padx=6)
        ttk.Label(t2, textvariable=self.v_obs_status, wraplength=420, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=8)

        # ---- Devices tab
        self.tree = ttk.Treeview(t3, columns=("name", "seen"), show="headings", height=10)
        self.tree.heading("name", text="Paired device")
        self.tree.heading("seen", text="Last seen")
        self.tree.column("seen", width=150, anchor="center")
        self.tree.pack(fill="both", expand=True)
        row = ttk.Frame(t3)
        row.pack(fill="x", pady=8)
        ttk.Button(row, text="Revoke selected", command=lambda: self.revoke(False)).pack(side="left")
        ttk.Button(row, text="Revoke all", command=lambda: self.revoke(True)).pack(side="left", padx=6)

        # ---- Activity tab
        self.log = tk.Text(t4, state="disabled", wrap="word", height=20, font=("Consolas", 9))
        self.log.pack(fill="both", expand=True)

        self.refresh_ips()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<Unmap>", self.on_unmap)
        if self.v_tray.get():
            self.start_tray()
        if minimized:
            self.hide_to_tray() if self.v_tray.get() else root.iconify()
        self.tick()
        self.poll_cmds()

    # ---- window / icon / tray
    def set_icon(self):
        tk, root = self.tk, self.root
        png = store.ASSETS / "dragon.png"
        try:
            root._icon = tk.PhotoImage(file=str(png))
            root._logo = root._icon.subsample(4)  # 256 -> 64 px header logo
        except tk.TclError:
            root._icon = root._logo = None
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Solai.WifiStreamDeck")  # own taskbar identity
                root.iconbitmap(default=str(store.ASSETS / "dragon.ico"))
                return
            except Exception:
                pass
        if root._icon:
            root.iconphoto(True, root._icon)

    def start_tray(self):
        if self.tray or not self.tray_ok:
            return
        import pystray
        from PIL import Image
        q = self.cmds.put
        menu = pystray.Menu(pystray.MenuItem("Open " + APP_NAME, lambda: q("show"), default=True),
                            pystray.MenuItem("Copy phone address", lambda: q("copy")),
                            pystray.Menu.SEPARATOR, pystray.MenuItem("Quit", lambda: q("quit")))
        self.tray = pystray.Icon("solai-wsd", Image.open(store.ASSETS / "dragon.png"), APP_NAME, menu)
        self.tray.run_detached()

    def stop_tray(self):
        if self.tray:
            self.tray.stop()
            self.tray = None

    def hide_to_tray(self):
        self.start_tray()
        self.root.withdraw()

    def show(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()

    def on_unmap(self, e):
        if e.widget is self.root and self.v_tray.get() and self.root.state() == "iconic":
            self.root.after(60, self.hide_to_tray)

    def on_close(self):
        self.hide_to_tray() if self.v_tray.get() else self.quit()

    def quit(self):
        self.stop_tray()
        self.server.stop()
        self.obs.stop()
        self.root.destroy()

    def poll_cmds(self):  # tray callbacks arrive on another thread: hand them to Tk via a queue
        try:
            while True:
                c = self.cmds.get_nowait()
                if c == "show":
                    self.show()
                elif c == "copy":
                    self.copy_url()
                elif c == "quit":
                    return self.quit()
        except queue.Empty:
            pass
        self.root.after(200, self.poll_cmds)

    # ---- state helpers
    def cfg(self):
        return self.srv.data["server"]

    def url(self):
        return f"http://{self.v_ip.get().split()[0] if self.v_ip.get() else '127.0.0.1'}:{self.cfg()['port']}/"

    def save(self):
        with self.srv.lock:
            self.srv.save()

    def refresh_ips(self):
        ips = sysutil.ipv4_list() or ["127.0.0.1"]
        labels = [f"{ip}  ({sysutil.net_hint(ip)})" if sysutil.net_hint(ip) else ip for ip in ips]
        self.ipbox["values"] = labels
        pref = self.cfg()["preferred_ip"]
        self.v_ip.set(next((lb for lb, ip in zip(labels, ips) if ip == pref), labels[0]))
        self.refresh_view()

    def on_ip(self):
        self.cfg()["preferred_ip"] = self.v_ip.get().split()[0]
        self.save()
        self.refresh_view()

    def refresh_view(self):
        c = self.cfg()
        self.v_url.set(self.url())
        self.v_pinshow.set(c["pin"] if c["require_pin"] else "off")
        self.draw_qr(self.url() + (f"#pin={c['pin']}" if c["require_pin"] else ""))
        run = self.server.running
        self.status.config(text="● Running" if run else "○ Stopped", foreground="#15803d" if run else "#b91c1c")
        self.toggle.config(text="Stop" if run else "Start")

    def draw_qr(self, text):
        c = self.qr
        c.delete("all")
        size = int(c["width"])
        try:
            import segno
        except ImportError:
            c.create_text(size // 2, size // 2, justify="center",
                          text="QR needs the 'segno' package\n(pip install segno)\n\nor type the address\non your phone.")
            return
        m = segno.make(text, error="m", micro=False).matrix  # micro=False: phones cannot scan Micro QR
        n = len(m)
        cell = size // (n + 8)
        off = (size - cell * n) // 2
        for y, r in enumerate(m):
            for x, v in enumerate(r):
                if v:
                    c.create_rectangle(off + x * cell, off + y * cell, off + (x + 1) * cell, off + (y + 1) * cell, fill="black", outline="")

    # ---- actions
    def start(self):
        try:
            self.server.start()
        except OSError as e:
            self.mb.showerror("Cannot start", f"{e}\n\nIs another copy running, or is the port in use? Try another port.")
        self.refresh_view()

    def toggle_server(self):
        if self.server.running:
            self.server.stop()
            self.refresh_view()
        else:
            self.start()

    def apply_port(self):
        try:
            port = int(self.v_port.get())
            assert 1024 <= port <= 65535
        except (ValueError, AssertionError):
            return self.mb.showerror("Port", "Enter a port between 1024 and 65535.")
        self.cfg()["port"] = port
        self.save()
        if self.server.running:
            self.server.stop()
            self.start()
        self.refresh_view()

    def save_flags(self):
        with self.srv.lock:
            d = self.srv.data
            d["server"].update(require_pin=self.v_pin.get(), allow_edit=self.v_edit.get())
            d["app"].update(autostart_server=self.v_auto.get(), start_minimized=self.v_min.get(),
                            run_at_login=self.v_login.get(), to_tray=self.v_tray.get())
            self.srv.save()
        if self.v_tray.get():
            self.start_tray()
        else:
            self.stop_tray()
        try:
            sysutil.set_run_at_login(self.v_login.get())
        except OSError as e:
            self.mb.showerror("Start with Windows", str(e))
        self.refresh_view()

    def apply_obs(self, clear=False):
        try:
            port = int(self.v_obs_port.get())
            assert 1 <= port <= 65535
        except (ValueError, AssertionError):
            return self.mb.showerror("OBS", "Enter a valid port (OBS default: 4455).")
        with self.srv.lock:
            o = self.srv.data["obs"]
            o.update(enabled=self.v_obs_on.get(), host=self.v_obs_host.get().strip() or "127.0.0.1", port=port)
            if clear:
                o["pw"] = ""
            elif self.v_obs_pw.get():
                try:
                    o["pw"] = secret.protect(self.v_obs_pw.get())
                except OSError as e:
                    return self.mb.showerror("OBS", f"Could not encrypt the password: {e}")
            self.srv.save()
        self.v_obs_pw.set("")
        self.obs.configure(o["enabled"], o["host"], o["port"], secret.unprotect(o["pw"]))

    def adb(self):
        ok, msg = sysutil.adb_reverse(self.cfg()["port"])
        (self.mb.showinfo if ok else self.mb.showerror)("Android USB", msg if not ok else
                                                        f"USB link ready.\n\nOn the phone open:  http://localhost:{self.cfg()['port']}/\nand enter the PIN.")

    def new_pin(self):
        self.cfg()["pin"] = f"{secrets.randbelow(10 ** 6):06d}"
        self.save()
        self.refresh_view()

    def copy_url(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.url())

    def open_local(self):
        c = self.cfg()
        webbrowser.open(f"http://127.0.0.1:{c['port']}/" + (f"#pin={c['pin']}" if c["require_pin"] else ""))

    def revoke(self, everything):
        ids = set(self.tree.get_children()) if everything else set(self.tree.selection())
        with self.srv.lock:
            self.srv.data["devices"] = [d for d in self.srv.data["devices"] if d["id"] not in ids]
            self.srv.save()
        self._dev_sig = None

    def tick(self):
        try:
            while True:
                self.log.config(state="normal")
                self.log.insert("end", self.events.get_nowait() + "\n")
                if int(self.log.index("end-1c").split(".")[0]) > 500:
                    self.log.delete("1.0", "101.0")
                self.log.see("end")
                self.log.config(state="disabled")
        except queue.Empty:
            self.log.config(state="disabled")
        snap = self.obs.snap
        self.v_obs_status.set("Disabled" if not snap.get("enabled") else
                              f"● Connected (OBS {snap.get('version', '')})" if snap.get("connected") else
                              "○ Connecting… " + snap.get("error", ""))
        devs = self.srv.data["devices"]
        sig = tuple((d["id"], d["last_seen"] // 60) for d in devs)
        if sig != self._dev_sig:
            self._dev_sig = sig
            sel = set(self.tree.selection())
            self.tree.delete(*self.tree.get_children())
            for d in devs:
                seen = time.strftime("%Y-%m-%d %H:%M", time.localtime(d["last_seen"])) if d["last_seen"] else "-"
                self.tree.insert("", "end", iid=d["id"], values=(d["name"], seen))
                if d["id"] in sel:
                    self.tree.selection_add(d["id"])
        self.root.after(1000, self.tick)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--minimized", action="store_true")
    args = ap.parse_args()
    setup_logging()
    deck, srv, server, obs = build()
    if args.headless:
        return run_headless(srv, server)

    import tkinter as tk
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # crisp text on high-DPI screens
        except Exception:
            pass
    root = tk.Tk()
    panel = Panel(root, srv, server, obs, args.minimized or srv.data["app"]["start_minimized"])
    if srv.data["app"]["autostart_server"]:
        panel.start()
    root.mainloop()


if __name__ == "__main__":
    main()
