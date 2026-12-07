"""HTTP server: static web UI + JSON API. Standard library only.

Security model (the app can type keys and launch programs, so treat it like a remote control):
  * only private / loopback / link-local / CGNAT (Tailscale) client addresses are served
  * Host header must be an IP, localhost or this PC's name (blocks DNS-rebinding); Origin must match Host
  * every API call except /api/pair needs an X-Token header from a PIN-paired device (custom header +
    no CORS headers = other websites cannot call the API from your browser)
  * PIN brute force: 5 wrong tries -> 60 s lockout per IP, plus a global cap; tokens stored hashed
  * uploads are type-sniffed, size-capped and stored under content hashes (no user-controlled paths)
  * strict CSP and hardening headers; connection cap; request-size caps; read timeouts
  * editing buttons can be limited to the PC itself (setting: allow editing from phones)
"""
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import socket
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from . import actions, media, store, sysutil

log = logging.getLogger("deck")
APP_NAME = "Solai's Wifi Stream Deck"
MAX_JSON = 1_000_000
RAW_LIMITS = {"/api/media": 600_000, "/api/sound-file": media.SND_MAX + 4096}
CTYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
          ".js": "text/javascript; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
          ".json": "application/json"}  # explicit: Windows' registry-based mimetypes is unreliable for .js
CSP = ("default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
       "connect-src 'self'; media-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Explicit allow-list (stricter than ipaddress.is_private, which also covers documentation/reserved ranges):
# loopback, RFC 1918 LAN, link-local (hotspot/USB tethering), CGNAT (Tailscale)
_NETS = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10")]
ICONS = {"/icon.png": "dragon-180.png", "/icon-192.png": "dragon-192.png", "/icon-512.png": "dragon-512.png"}


def allowed_ip(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and any(a in n for n in _NETS)


class _Srv(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"  # on Windows SO_REUSEADDR would let another process share the port
    max_conn = 64

    def __init__(self, *a, **k):
        self._n, self._nl = 0, threading.Lock()
        super().__init__(*a, **k)

    def verify_request(self, request, client_address):  # cap simultaneous connections (thread exhaustion DoS)
        with self._nl:
            if self._n >= self.max_conn:
                return False
            self._n += 1
            return True

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._nl:
                self._n -= 1

    def handle_error(self, request, client_address):
        log.debug("connection error from %s", client_address, exc_info=True)


class DeckServer:
    def __init__(self, deck, srv, audio=None, sb=None, obs=None):
        self.deck, self.srv, self.audio, self.sb, self.obs = deck, srv, audio, sb, obs
        self.httpd = self.thread = None
        self.on_event = None  # optional callback(str) -> GUI log
        self._lock = threading.Lock()
        self._fails, self._gfails, self._glock_until = {}, deque(), 0.0
        self._ips, self._apps = (0.0, set()), (0.0, [])
        self._steps, self._running = {}, 0
        self._hostname = socket.gethostname().lower()
        self._icons = {}
        self._routes = {
            ("GET", "/api/state"): self._r_state, ("GET", "/api/rev"): self._r_rev,
            ("POST", "/api/press"): self._r_press, ("POST", "/api/stop"): self._r_stop, ("POST", "/api/logout"): self._r_logout,
            ("PUT", "/api/config"): self._r_config, ("POST", "/api/reset"): self._r_reset, ("GET", "/api/apps"): self._r_apps,
            ("POST", "/api/media"): self._r_media, ("POST", "/api/sound-file"): self._r_sound_file,
            ("POST", "/api/sound/play"): self._r_sound_play, ("PUT", "/api/soundboard"): self._r_soundboard,
            ("GET", "/api/audio"): self._r_audio_get, ("POST", "/api/audio"): self._r_audio_post,
            ("GET", "/api/obs"): self._r_obs_get, ("POST", "/api/obs"): self._r_obs_post}

    # ------------------------------------------------------------ lifecycle
    @property
    def running(self):
        return self.httpd is not None

    def start(self):
        s = self.srv.data["server"]
        self.httpd = _Srv((s["host"], s["port"]), self._handler())  # raises OSError if the port is taken
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="deck-http")
        self.thread.start()
        log.info("server listening on %s:%s", s["host"], s["port"])

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
            log.info("server stopped")

    def emit(self, msg):
        log.info(msg)
        if self.on_event:
            self.on_event(f"{time.strftime('%H:%M:%S')}  {msg}")

    # ------------------------------------------------------------ helpers
    def is_local(self, ip):
        if ip.startswith("127."):
            return True
        t, ips = self._ips
        if time.time() - t > 30:
            ips = set(sysutil.ipv4_list())
            self._ips = (time.time(), ips)
        return ip in ips

    def host_ok(self, host):
        h = host.lower().strip()
        if not h or h.startswith("["):
            return False
        h = h.rsplit(":", 1)[0]
        if h in ("localhost", self._hostname, self._hostname + ".local"):
            return True
        try:
            ipaddress.IPv4Address(h)
            return True
        except ValueError:
            return False

    def _device(self, headers):
        d = self.srv.data
        tok = headers.get("X-Token", "")
        if tok:
            h = hashlib.sha256(tok.encode()).hexdigest()
            with self.srv.lock:
                for dev in d["devices"]:
                    if hmac.compare_digest(dev["hash"], h):
                        dev["last_seen"] = int(time.time())  # in memory; persisted on the next save
                        return dev
        if not d["server"]["require_pin"]:
            return {"id": "guest", "name": "Guest"}
        return None

    def static(self, path):
        if path in ICONS:
            if path not in self._icons:
                f = store.ASSETS / ICONS[path]
                self._icons[path] = f.read_bytes() if f.is_file() else sysutil.make_icon()
            return 200, self._icons[path], "image/png"
        if path == "/manifest.webmanifest":
            m = {"name": APP_NAME, "short_name": "Solai Deck", "start_url": "/", "display": "standalone", "orientation": "any",
                 "background_color": "#0f1115", "theme_color": "#0f1115",
                 "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                           {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}]}
            return 200, json.dumps(m).encode(), "application/manifest+json"
        name = "index.html" if path == "/" else path[8:] if path.startswith("/static/") else None
        if name:
            f = (store.WEB / name).resolve()
            if store.WEB.resolve() in f.parents and f.is_file():
                return 200, f.read_bytes(), CTYPES.get(f.suffix, "application/octet-stream")
        return 404, b"Not found", "text/plain"

    # ------------------------------------------------------------ API dispatch
    def api(self, method, path, headers, ip, body, query):
        if (method, path) == ("POST", "/api/pair"):
            return self._pair(ip, body)
        dev = self._device(headers)
        if dev is None:
            return 401, {"error": "Not paired"}
        c = SimpleNamespace(dev=dev, edit=self.is_local(ip) or self.srv.data["server"]["allow_edit"], body=body, q=query)
        if method == "GET" and path.startswith("/api/media/"):
            name = path[len("/api/media/"):]
            f = store.MEDIA / name
            if not store.IMG_RE.match(name) or not f.is_file():
                return 404, {"error": "Not found"}
            return 200, f.read_bytes(), "image/png", "private, max-age=31536000, immutable"
        fn = self._routes.get((method, path))
        return fn(c) if fn else (404, {"error": "Not found"})

    @staticmethod
    def _denied():
        return 403, {"error": "Editing from phones is turned off in the PC app"}

    def _r_state(self, c):
        d = self.deck.data
        return 200, {"ui": d["ui"], "buttons": d["buttons"], "sounds": d["sounds"], "soundboard": d["soundboard"], "rev": self.deck.rev,
                     "edit": c.edit, "device": c.dev["name"], "guest": c.dev["id"] == "guest", "host": socket.gethostname(),
                     "max_buttons": store.MAX_BUTTONS, "max_sounds": store.MAX_SOUNDS, "meta": actions.meta(),
                     "sb": self.sb.info() if self.sb else None, "audio_ok": bool(self.audio and self.audio.available)}

    def _r_rev(self, c):
        return 200, {"rev": self.deck.rev, "edit": c.edit, "audio": self.audio.light() if self.audio else None,
                     "obs": self.obs.light() if self.obs else None, "steps": dict(self._steps), "running": self._running}

    def _r_press(self, c):
        body, info = c.body, {}
        if body.get("id"):
            btn = next((b for b in self.deck.data["buttons"] if b["id"] == body["id"]), None)
            if btn is None:
                return 404, {"error": "Button no longer exists"}
            acts, label = list(btn["actions"]), btn["label"] or "button"
            if btn["mode"] == "step" and acts:  # step-by-step: one step per tap, then wrap around
                n = len(acts)
                i = self._steps.get(btn["id"], 0) % n
                self._steps[btn["id"]] = (i + 1) % n
                info, acts = {"step": i + 1, "of": n}, [acts[i]]
            else:
                acts = acts * btn["repeat"]
        else:  # inline actions = the editor's Test button; needs edit rights
            if not c.edit:
                return self._denied()
            acts, label = [actions.validate(a) for a in (body.get("actions") or [])], "(test)"
        with self._lock:
            self._running += 1
        try:
            actions.run(acts)
        except actions.Cancelled:
            self.emit(f"{c.dev['name']}: {label} stopped")
            return 200, {"ok": False, "error": "Stopped"}
        except Exception as e:  # report to the phone instead of failing the request
            log.warning("action failed (%s): %s", label, e)
            self.emit(f"{c.dev['name']}: {label} FAILED - {e}")
            return 200, {"ok": False, "error": str(e), **info}
        finally:
            with self._lock:
                self._running -= 1
        self.emit(f"{c.dev['name']}: {label}" + (f" (step {info['step']}/{info['of']})" if info else ""))
        return 200, {"ok": True, **info}

    def _r_stop(self, c):
        actions.cancel_all()
        if self.sb:
            self.sb.stop_all()
        return 200, {"ok": True}

    def _r_logout(self, c):
        with self.srv.lock:
            self.srv.data["devices"] = [d for d in self.srv.data["devices"] if d["id"] != c.dev["id"]]
            self.srv.save()
        return 200, {"ok": True}

    def _r_config(self, c):
        if not c.edit:
            return self._denied()
        cur, body = self.deck.data, c.body
        ui = body.get("ui") or {}
        if not isinstance(ui, dict):
            raise ValueError("ui must be an object")
        new = store.sanitize_deck({"ui": {**cur["ui"], **ui}, "buttons": body.get("buttons", cur["buttons"]),
                                   "sounds": body.get("sounds", cur["sounds"]), "soundboard": cur["soundboard"],
                                   "seeded": True}, strict=True)
        self.deck.replace(new)
        self._steps = {k: v for k, v in self._steps.items() if any(b["id"] == k for b in new["buttons"])}
        try:
            media.gc(new)
        except OSError:
            log.debug("media gc failed", exc_info=True)
        return 200, {"rev": self.deck.rev}

    def _r_reset(self, c):
        if not c.edit:
            return self._denied()
        cur = self.deck.data
        self.deck.replace(store.sanitize_deck({"sounds": cur["sounds"], "soundboard": cur["soundboard"], "seeded": True}))
        self._steps = {}
        return 200, {"rev": self.deck.rev}

    def _r_apps(self, c):
        if not c.edit:
            return self._denied()
        t, apps = self._apps
        if time.time() - t > 60:
            apps = sysutil.list_apps()
            self._apps = (time.time(), apps)
        return 200, {"apps": apps}

    def _r_media(self, c):
        if not c.edit:
            return self._denied()
        return 200, {"id": media.save_image(c.body["_raw"])}

    def _r_sound_file(self, c):
        if not c.edit:
            return self._denied()
        return 200, {"file": media.save_sound(c.body["_raw"])}

    def _r_sound_play(self, c):
        if not self.sb:
            return 503, {"error": "Soundboard not available"}
        try:
            self.sb.play_id(str(c.body.get("id", "")))
        except Exception as e:
            log.warning("sound failed: %s", e)
            return 200, {"ok": False, "error": str(e)}
        return 200, {"ok": True}

    def _r_soundboard(self, c):  # master volume / output device: operational, any paired device may change it
        cur = self.deck.data
        sb = {**cur["soundboard"], **{k: c.body[k] for k in ("volume", "device") if k in c.body}}
        self.deck.replace(store.sanitize_deck({**cur, "soundboard": sb}))
        return 200, {"soundboard": self.deck.data["soundboard"], "rev": self.deck.rev}

    def _r_audio_get(self, c):
        if not self.audio:
            return 503, {"error": "Audio control not available"}
        try:
            return 200, {**self.audio.full(), "sb": self.sb.info() if self.sb else None}
        except Exception as e:
            return 200, {"available": False, "error": str(e), "state": None}

    def _r_audio_post(self, c):
        op = c.body.get("op")
        if not self.audio or op not in actions.AUDIO_OPS:
            return 400, {"error": "Unknown audio action"}
        try:
            self.audio.do(op, str(c.body.get("value", "")))
        except Exception as e:
            log.warning("audio %s failed: %s", op, e)
            return 200, {"ok": False, "error": str(e)}
        return 200, {"ok": True, "state": self.audio.light()}

    def _r_obs_get(self, c):
        return (200, dict(self.obs.snap)) if self.obs else (503, {"error": "OBS not available"})

    def _r_obs_post(self, c):
        if not self.obs:
            return 503, {"error": "OBS not available"}
        a = actions.validate({"type": "obs", **{k: c.body.get(k) for k in ("op", "scene", "source", "input", "value")}})
        try:
            self.obs.do(a)
        except Exception as e:
            return 200, {"ok": False, "error": str(e)}
        return 200, {"ok": True}

    def _pair(self, ip, body):
        s, now = self.srv.data["server"], time.time()
        with self._lock:
            cnt, until = self._fails.get(ip, (0, 0))
            if until > now or self._glock_until > now:
                return 429, {"error": f"Too many attempts - wait {int(max(until, self._glock_until) - now) + 1}s"}
        pin = str(body.get("pin", "")).strip()
        if s["require_pin"] and not hmac.compare_digest(pin.encode(), s["pin"].encode()):
            with self._lock:
                cnt += 1
                self._fails[ip] = (0, now + 60) if cnt >= 5 else (cnt, 0)
                self._gfails.append(now)
                while self._gfails and now - self._gfails[0] > 600:
                    self._gfails.popleft()
                if len(self._gfails) >= 30:  # spread-out guessing from many addresses: lock pairing for everyone briefly
                    self._glock_until, _ = now + 600, self._gfails.clear()
            self.emit(f"Wrong PIN from {ip}")
            return 403, {"error": "Wrong PIN"}
        with self._lock:
            self._fails.pop(ip, None)
        token = secrets.token_urlsafe(24)
        name = re.sub(r"[^\w .()\-]", "", str(body.get("name") or "Device"))[:32].strip() or "Device"
        dev = {"id": secrets.token_hex(4), "name": name, "hash": hashlib.sha256(token.encode()).hexdigest(),
               "created": int(now), "last_seen": int(now)}
        with self.srv.lock:
            self.srv.data["devices"] = (self.srv.data["devices"] + [dev])[-20:]
            self.srv.save()
        self.emit(f"Paired: {name} ({ip})")
        return 200, {"token": token, "name": name}

    # ------------------------------------------------------------ HTTP plumbing
    def _handler(self):
        app = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "SolaiDeck"
            timeout = 30  # reap idle / slow connections

            def log_message(self, fmt, *args):
                log.debug("%s " + fmt, self.client_address[0], *args)

            def _reply(self, code, body, ctype, cache="no-store"):
                self.send_response(code)
                for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", cache),
                             ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                             ("Cross-Origin-Resource-Policy", "same-origin"), ("Content-Security-Policy", CSP),
                             ("Permissions-Policy", "camera=(), microphone=(), geolocation=()")):
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code, obj):
                self._reply(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

            def _fail(self, code, msg):
                self.close_connection = True  # request body may be unread: do not reuse the connection
                self._json(code, {"error": msg})

            def _handle(self, method):
                ip = self.client_address[0]
                try:
                    if not allowed_ip(ip):
                        return self._fail(403, "Network not allowed")
                    if not app.host_ok(self.headers.get("Host", "")):
                        return self._fail(400, "Bad Host header (use the IP address shown in the PC app)")
                    url = urlparse(self.path)
                    path = url.path
                    if method != "GET" and (o := self.headers.get("Origin")) and urlparse(o).netloc != self.headers.get("Host"):
                        return self._fail(403, "Cross-origin request blocked")
                    if not path.startswith("/api/"):
                        if method != "GET":
                            return self._fail(405, "Method not allowed")
                        code, data, ctype = app.static(path)
                        return self._reply(code, data, ctype)
                    body = {}
                    if method in ("POST", "PUT"):
                        n = int(self.headers.get("Content-Length") or 0)
                        ctype = self.headers.get("Content-Type", "")
                        if path in RAW_LIMITS:
                            if not 0 < n <= RAW_LIMITS[path] or not ctype.startswith(("image/", "audio/", "application/octet-stream")):
                                return self._fail(400, "Bad upload")
                            body = {"_raw": self.rfile.read(n)}
                        else:
                            if not 0 <= n <= MAX_JSON or "application/json" not in ctype:
                                return self._fail(400, "Bad request")
                            body = json.loads(self.rfile.read(n) or b"{}")
                            if not isinstance(body, dict):
                                raise ValueError("JSON object expected")
                    res = app.api(method, path, self.headers, ip, body, parse_qs(url.query))
                    if len(res) == 2:
                        self._json(*res)
                    else:
                        self._reply(*res)
                except (ValueError, TypeError) as e:  # bad input (includes json.JSONDecodeError)
                    self._fail(400, str(e))
                except (ConnectionError, TimeoutError):
                    self.close_connection = True
                except Exception:
                    log.exception("request failed")
                    self._fail(500, "Internal error")

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PUT(self):
                self._handle("PUT")

        return H
