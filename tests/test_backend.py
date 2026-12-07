"""End-to-end backend tests (no browser, no Windows needed):  python tests/test_backend.py
Runs the real HTTP server against fakes (audio) and a mock OBS; sound/key injection runs in dry-run mode."""
import http.client, http.server, json, os, struct, sys, tempfile, threading, time, zlib
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["WSD_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deck import actions, keys, media, secret, store
from deck.obs import ObsClient
from deck.server import DeckServer
from deck.soundboard import SoundBoard, seed_starter_sounds, _wav_bytes, _starter_waves
from mock_obs import MockObs

fails = 0
def ok(cond, msg):
    global fails
    print(("PASS " if cond else "FAIL ") + msg)
    fails += not cond

def png(w=8, h=8):
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * w for _ in range(h))
    c = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + c(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + c(b"IDAT", zlib.compress(raw)) + c(b"IEND", b"")

class FakeAudio:
    available = True
    def __init__(self): self.s = {"o": {"v": 40, "m": False, "n": "Speakers"}, "i": {"v": 70, "m": False, "n": "Mic"}}; self.ops = []
    def light(self): return self.s
    def full(self): return {"available": True, "state": self.s, "error": "", "outputs": [{"id": "a", "name": "Speakers", "default": True}, {"id": "b", "name": "Headset", "default": False}], "inputs": [{"id": "m", "name": "Mic", "default": True}]}
    def do(self, op, value=""):
        self.ops.append((op, value))
        if op == "in_mute_toggle": self.s["i"]["m"] = not self.s["i"]["m"]
        if op == "out_volume_set": self.s["o"]["v"] = int(value)

deck = store.JsonStore("deck.json", store.sanitize_deck); srv = store.JsonStore("server.json", store.sanitize_srv)
srv.data["server"]["port"] = 18766; srv.save()
sb = SoundBoard(deck); seed_starter_sounds(deck)
audio, mock = FakeAudio(), MockObs("secret")
obs = ObsClient(); obs.interval = 0.2
actions.services.update(audio=audio, soundboard=sb, obs=obs)
server = DeckServer(deck, srv, audio, sb, obs); events = []; server.on_event = events.append; server.start()
PORT, PIN = 18766, srv.data["server"]["pin"]

def call(method, path, body=None, token="", host=None, headers=None, raw=None, ctype="application/json", length=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=8)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", host or f"127.0.0.1:{PORT}")
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    if token: c.putheader("X-Token", token)
    if data is not None or method in ("POST", "PUT"):
        c.putheader("Content-Type", ctype); c.putheader("Content-Length", str(len(data or b"") if length is None else length))
    for k, v in (headers or {}).items(): c.putheader(k, v)
    c.endheaders(data or b"")
    r = c.getresponse(); b = r.read(); h = dict(r.getheaders()); c.close()
    try: j = json.loads(b)
    except ValueError: j = None
    return r.status, j, b, h

# ---------------------------------------------------------------- basics + security
s, _, body, h = call("GET", "/"); ok(s == 200 and b"Solai" in body, "index served with new name")
ok("default-src 'self'" in h.get("Content-Security-Policy", "") and h.get("X-Frame-Options") == "DENY" and h.get("X-Content-Type-Options") == "nosniff", "CSP + hardening headers present")
ok(call("GET", "/static/../../data/server.json")[0] == 404, "path traversal blocked")
ok(call("GET", "/icon-192.png")[2][:4] == b"\x89PNG" and call("GET", "/icon.png")[0] == 200, "dragon icons served")
ok(json.loads(call("GET", "/manifest.webmanifest")[2])["name"] == "Solai's Wifi Stream Deck", "manifest uses new name")
ok(call("GET", "/", host="evil.example.com")[0] == 400, "DNS-rebinding: foreign Host header rejected")
ok(call("GET", "/", host="localhost:%d" % PORT)[0] == 200, "localhost Host accepted")
ok(call("POST", "/api/pair", {"pin": PIN}, headers={"Origin": "http://evil.example.com"})[0] == 403, "cross-origin POST rejected")
ok(call("POST", "/api/pair", {"pin": PIN}, ctype="text/plain")[0] == 400, "non-JSON content-type rejected")
ok(call("POST", "/api/pair", raw=b"{}", length=-5)[0] == 400, "negative Content-Length rejected")
ok(call("GET", "/api/state")[0] == 401, "API needs a token")
s, j, *_ = call("POST", "/api/pair", {"pin": PIN, "name": "iPhone"}); T = j["token"]; ok(s == 200, "pair with PIN")
ok(all(len(d["hash"]) == 64 for d in srv.data["devices"]) and T not in json.dumps(srv.data), "token stored only as hash")

st = call("GET", "/api/state", token=T)[1]
ok(len(st["buttons"]) == 4 and len(st["sounds"]) == 4 and st["max_sounds"] == 30, "4 default buttons + 4 starter sounds")
ok(st["sb"]["backend"] == "dry-run" and st["audio_ok"] is True and "obs" in st["meta"], "state: soundboard info, audio flag, obs meta")

# ---------------------------------------------------------------- uploads
good = png(); s, j, *_ = call("POST", "/api/media", raw=good, ctype="image/png", token=T); IMG = j["id"]
ok(s == 200 and store.IMG_RE.match(IMG), "PNG upload stored under content hash")
ok(call("GET", "/api/media/" + IMG, token=T)[2] == good and call("GET", "/api/media/" + IMG)[0] == 401, "image served only with token")
ok(call("GET", "/api/media/..%2f..%2fserver.json", token=T)[0] == 404 and call("GET", "/api/media/x.png", token=T)[0] == 404, "media route validates names")
ok(call("POST", "/api/media", raw=b"GIF89a....", ctype="image/png", token=T)[0] == 400, "non-PNG rejected")
ok(call("POST", "/api/media", raw=png(600, 600), ctype="image/png", token=T)[0] == 400, "oversize dimensions rejected")
ok(call("POST", "/api/media", raw=good, ctype="application/json", token=T)[0] == 400, "wrong content-type for upload rejected")
wav = _wav_bytes(_starter_waves()[0][3]); s, j, *_ = call("POST", "/api/sound-file", raw=wav, ctype="application/octet-stream", token=T); SND = j["file"]
ok(s == 200 and SND.endswith(".wav"), "WAV upload accepted")
ok(call("POST", "/api/sound-file", raw=b"MZ\x90\x00 not audio", ctype="application/octet-stream", token=T)[0] == 400, "non-audio upload rejected")
ok(media.sniff_sound(b"ID3\x04") == ".mp3" and media.sniff_sound(b"\xff\xfb\x90") == ".mp3" and media.sniff_sound(b"OggS") == ".ogg" and media.sniff_sound(b"fLaC") == ".flac", "audio sniffing")

# ---------------------------------------------------------------- config: images, sounds, reorder, modes
sounds = call("GET", "/api/state", token=T)[1]["sounds"]
new = sounds + [{"id": "", "label": "Mine", "icon": "", "image": IMG, "fit": "cover", "color": "#123456", "file": SND, "fname": "x.wav", "volume": 50, "mode": "restart"}]
s, j, *_ = call("PUT", "/api/config", {"sounds": new}, T); ok(s == 200, "save 5 sounds with image + restart mode")
saved = call("GET", "/api/state", token=T)[1]["sounds"]; ok(saved[-1]["image"] == IMG and saved[-1]["fit"] == "cover" and saved[-1]["mode"] == "restart", "image/fit/mode persisted")
rev = [x for x in reversed(saved)]; ok(call("PUT", "/api/config", {"sounds": rev}, T)[0] == 200 and call("GET", "/api/state", token=T)[1]["sounds"][0]["label"] == "Mine", "sounds re-ordered")
many = [{"label": f"s{i}", "file": SND} for i in range(31)]; r = call("PUT", "/api/config", {"sounds": many}, T); ok(r[0] == 400 and "30" in r[1]["error"], "31st sound rejected")
bad = call("PUT", "/api/config", {"buttons": [{"label": "x", "image": "../../etc/passwd", "actions": []}]}, T); ok(bad[0] == 200 and call("GET", "/api/state", token=T)[1]["buttons"][0]["image"] == "", "malicious image id blanked")
btns = [{"id": "step1", "label": "Steps", "mode": "step", "actions": [{"type": "delay", "ms": 1}, {"type": "media", "key": "next"}, {"type": "text", "text": "x"}]},
        {"id": "rep", "label": "Rep", "repeat": 3, "actions": [{"type": "hotkey", "keys": "ctrl+c"}]},
        {"id": "wait", "label": "Wait", "actions": [{"type": "delay", "ms": 5000}]}]
ok(call("PUT", "/api/config", {"buttons": btns}, T)[0] == 200, "multi-action buttons saved")
steps = [call("POST", "/api/press", {"id": "step1"}, T)[1] for _ in range(4)]
ok([x["step"] for x in steps] == [1, 2, 3, 1] and steps[0]["of"] == 3, "step-by-step mode cycles 1,2,3,1")
ok(call("GET", "/api/rev", token=T)[1]["steps"]["step1"] == 1, "rev shares next-step index")
events.clear(); call("POST", "/api/press", {"id": "rep"}, T)
ok(call("POST", "/api/press", {"id": "rep"}, T)[1]["ok"], "repeat button runs")
t0 = time.time(); res = {}
th = threading.Thread(target=lambda: res.update(call("POST", "/api/press", {"id": "wait"}, T)[1])); th.start(); time.sleep(0.4)
ok(call("GET", "/api/rev", token=T)[1]["running"] == 1, "rev reports a running macro")
call("POST", "/api/stop", {}, T); th.join(3)
ok(res.get("error") == "Stopped" and time.time() - t0 < 3, "Stop cancels a long macro")

# ---------------------------------------------------------------- soundboard
sid = call("GET", "/api/state", token=T)[1]["sounds"][1]["id"]
ok(call("POST", "/api/sound/play", {"id": sid}, T)[1]["ok"], "play sound (dry-run)")
ok(call("POST", "/api/sound/play", {"id": "nope"}, T)[1]["ok"] is False, "unknown sound reported, not a crash")
ok(call("PUT", "/api/soundboard", {"volume": 55, "device": "Headset"}, T)[1]["soundboard"] == {"volume": 55, "device": "Headset"}, "soundboard volume/device saved")
ok(call("POST", "/api/stop", {}, T)[1]["ok"], "stop all sounds")
ok(call("PUT", "/api/config", {"buttons": [{"id": "snd", "label": "S", "actions": [{"type": "sound", "id": sid}]}]}, T)[0] == 200 and call("POST", "/api/press", {"id": "snd"}, T)[1]["ok"], "'play sound' action works in macros")

# ---------------------------------------------------------------- audio
ok(call("GET", "/api/rev", token=T)[1]["audio"]["i"]["m"] is False, "mic status in rev poll")
r = call("POST", "/api/audio", {"op": "in_mute_toggle"}, T); ok(r[1]["state"]["i"]["m"] is True, "mic mute toggled")
ok(call("POST", "/api/audio", {"op": "out_volume_set", "value": "25"}, T)[1]["state"]["o"]["v"] == 25, "speaker volume set")
ok(call("POST", "/api/audio", {"op": "format_c"}, T)[0] == 400, "unknown audio op rejected")
ok(len(call("GET", "/api/audio", token=T)[1]["outputs"]) == 2, "device lists returned")
ok(actions.validate({"type": "audio", "op": "set_output", "value": "Headset"})["value"] == "Headset", "audio action validates")

# ---------------------------------------------------------------- OBS (mock server, real client)
obs.configure(True, "127.0.0.1", mock.port, "wrong"); time.sleep(0.8)
ok(not obs.snap["connected"] and "password" in obs.snap["error"], "wrong OBS password -> clear error: " + obs.snap.get("error", ""))
obs.configure(True, "127.0.0.1", mock.port, "secret"); time.sleep(0.8)
o = call("GET", "/api/obs", token=T)[1]
ok(o["connected"] and o["scenes"] == ["Main", "BRB", "Game"] and o["current"] == "Main", "OBS connected (auth OK), scenes listed")
ok(o["rec_time"] == "00:00:07" and o["has_replay"] is False and [i["name"] for i in o["inputs"]] == ["Desktop Audio", "Mic/Aux"], "record time, optional features, inputs")
ok([i["name"] for i in o["items"]] == ["Webcam", "Overlay"], "scene sources (cameras) listed")
ok(call("POST", "/api/obs", {"op": "scene", "scene": "Game"}, T)[1]["ok"] and mock.scene == "Game", "switch scene")
ok(call("POST", "/api/obs", {"op": "scene", "scene": "Nope"}, T)[1]["ok"] is False, "OBS error is reported to the phone")
call("POST", "/api/obs", {"op": "record_toggle"}, T); time.sleep(0.5); ok(mock.rec and call("GET", "/api/rev", token=T)[1]["obs"]["rec"], "start recording -> REC pill state")
call("POST", "/api/obs", {"op": "mute_toggle", "input": "Mic/Aux"}, T); ok(mock.muted["Mic/Aux"], "toggle OBS mic mute")
call("POST", "/api/obs", {"op": "source_toggle", "scene": "Game", "source": "Overlay"}, T); ok(mock.items["Overlay"], "toggle camera/source visibility")
ok(call("PUT", "/api/config", {"buttons": [{"id": "ob", "label": "O", "actions": [{"type": "obs", "op": "stream_start"}]}]}, T)[0] == 200 and call("POST", "/api/press", {"id": "ob"}, T)[1]["ok"] and mock.live, "OBS action inside a Deck macro")

# ---------------------------------------------------------------- http + light actions
hits = []
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _do(self):
        n = int(self.headers.get("Content-Length") or 0); hits.append((self.command, self.path, self.rfile.read(n).decode(), self.headers.get("Authorization")))
        body = json.dumps({"lights": [{"on": 1, "brightness": 30, "temperature": 200}]}).encode() if self.path == "/elgato/lights" else b"ok"
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    do_GET = do_PUT = do_POST = _do
hs = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=hs.serve_forever, daemon=True).start(); hp = hs.server_address[1]
actions.run([actions.validate({"type": "http", "method": "POST", "url": f"http://127.0.0.1:{hp}/hook", "headers": "Authorization: Bearer abc", "body": '{"a":1}'})])
ok(hits[-1] == ("POST", "/hook", '{"a":1}', "Bearer abc"), "HTTP action sends method, headers, body")
actions.run([actions.validate({"type": "light", "host": f"127.0.0.1:{hp}", "op": "toggle"})])
ok(hits[-1][0] == "PUT" and json.loads(hits[-1][2])["lights"][0]["on"] == 0, "Elgato light toggle reads state then switches off")
for bad in ({"type": "http", "url": "file:///etc/passwd"}, {"type": "http", "url": "ftp://x"}, {"type": "light", "host": "a b;rm"}):
    try: actions.validate(bad); ok(False, f"rejects {bad}")
    except ValueError: ok(True, f"rejects {bad['type']} {bad.get('url', bad.get('host'))}")

# ---------------------------------------------------------------- permissions, lockout, persistence, secrets
srv.data["server"]["allow_edit"] = False
ok(call("GET", "/api/rev", token=T)[1]["edit"] is True, "PC (loopback) may still edit when phone editing is off")
secret_blob = secret.protect("hunter2"); ok(secret.unprotect(secret_blob) == "hunter2" and "hunter2" not in secret_blob, "secret protect/unprotect round-trip")
deck2 = store.JsonStore("deck.json", store.sanitize_deck); ok(len(deck2.data["buttons"]) == 1 and deck2.data["version"] == 2, "settings survive restart (schema v2)")
ok(IMG in os.listdir(store.MEDIA) and (media.gc(deck2.data, min_age=0) or True) and IMG in os.listdir(store.MEDIA), "referenced image survives garbage collection")
call("PUT", "/api/config", {"sounds": [x for x in call("GET", "/api/state", token=T)[1]["sounds"] if x["label"] != "Mine"]}, T)
deck2 = store.JsonStore("deck.json", store.sanitize_deck); media.gc(deck2.data, min_age=0); ok(IMG not in os.listdir(store.MEDIA), "unreferenced image is garbage-collected")
call("POST", "/api/logout", {}, T); ok(call("GET", "/api/state", token=T)[0] == 401, "logout revokes token")
for _ in range(5): call("POST", "/api/pair", {"pin": "x"})
ok(call("POST", "/api/pair", {"pin": PIN})[0] == 429, "PIN brute-force lockout")
# ---------------------------------------------------------------- extra security probes
from deck.server import allowed_ip
ok(allowed_ip("192.168.1.5") and allowed_ip("172.20.10.2") and allowed_ip("100.100.1.1") and allowed_ip("127.0.0.1"), "LAN / hotspot / Tailscale addresses allowed")
ok(not allowed_ip("8.8.8.8") and not allowed_ip("93.184.216.34") and not allowed_ip("203.0.113.9") and not allowed_ip("0.0.0.0") and not allowed_ip("not-an-ip"), "public internet addresses refused")
s2, j2, *_ = call("POST", "/api/pair", {"pin": "x"}); srv.data["server"]["pin"] = "246810"; server._fails.clear(); server._gfails.clear(); server._glock_until = 0
T2 = call("POST", "/api/pair", {"pin": "246810", "name": "Android phone"})[1]["token"]
hdr = type("H", (), {"get": lambda self, k, d="": {"X-Token": T2}.get(k, d)})()
remote = lambda m, p, b=None: server.api(m, p, hdr, "192.168.1.50", b or {}, {})   # simulate a phone on the LAN (not the PC)
ok(remote("PUT", "/api/config", {"buttons": []})[0] == 403 and remote("GET", "/api/apps")[0] == 403, "phone cannot edit when editing is disabled")
ok(remote("POST", "/api/media", {"_raw": b""})[0] == 403 and remote("POST", "/api/sound-file", {"_raw": b""})[0] == 403, "phone cannot upload when editing is disabled")
ok(remote("POST", "/api/press", {"actions": [{"type": "command", "command": "calc"}]})[0] == 403, "phone cannot run inline (unsaved) commands")
ok(remote("GET", "/api/state")[1]["edit"] is False, "state tells the phone editing is off")
srv.data["server"]["allow_edit"] = True
ok(remote("PUT", "/api/config", {"buttons": []})[0] == 200, "editing works for phones once enabled")
state_json = json.dumps(call("GET", "/api/state", token=T2)[1])
ok("246810" not in state_json and '"hash"' not in state_json and "pw" not in call("GET", "/api/obs", token=T2)[2].decode(), "API never leaks PIN, token hashes or OBS password")
from deck.server import _Srv
cap = _Srv.__new__(_Srv); cap._n, cap._nl = 0, threading.Lock()
res = [cap.verify_request(None, None) for _ in range(70)]
ok(res.count(True) == 64 and res[64:] == [False] * 6, "connection cap: 64 accepted, the rest refused (thread-exhaustion guard)")
ok(call("GET", "/")[0] == 200, "server still healthy")
obs.stop(); server.stop()
print("\nALL TESTS PASSED" if not fails else f"\n{fails} TEST(S) FAILED"); sys.exit(1 if fails else 0)
