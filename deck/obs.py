"""OBS Studio control over obs-websocket 5.x (built into OBS 28+). Standard library only.

Enable it in OBS: Tools -> WebSocket Server Settings (default port 4455; set a password).
A background thread keeps one connection alive and refreshes a status snapshot every ~2 s, so HTTP handlers
never block on OBS. Actions are sent over the same connection under a lock."""
import base64
import hashlib
import json
import logging
import os
import socket
import struct
import threading
import time

log = logging.getLogger("deck")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME = 8_000_000


class WSError(Exception):
    pass


class ObsLost(ConnectionError):
    """The OBS connection dropped or was never established."""


class ObsError(RuntimeError):
    """OBS understood the request but refused it (e.g. scene not found)."""


class WebSocket:
    """Just enough RFC 6455 for a JSON request/response client."""

    def __init__(self, host, port, timeout=3.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                           f"Sec-WebSocket-Protocol: obswebsocket.json\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk or len(self.buf) > 16384:
                raise WSError("no handshake response (is this the OBS WebSocket port?)")
            self.buf += chunk
        head, _, self.buf = self.buf.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        if " 101" not in lines[0]:
            raise WSError("handshake rejected: " + lines[0][:80])
        hdrs = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
        if hdrs.get("sec-websocket-accept") != base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode():
            raise WSError("bad WebSocket accept key")

    def _exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WSError("connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, data, opcode=1):
        data = data.encode() if isinstance(data, str) else data
        n = len(data)
        head = bytes([0x80 | opcode])
        head += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))

    def recv(self):
        msg = b""
        while True:
            b1, b2 = self._exact(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._exact(8))[0]
            if n > MAX_FRAME:
                raise WSError("frame too large")
            mask = self._exact(4) if b2 & 0x80 else None
            payload = self._exact(n)
            if mask:
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
            op = b1 & 0x0F
            if op == 8:
                raise WSError("closed by OBS")
            if op == 9:
                self.send(payload, 10)
                continue
            if op == 10:
                continue
            msg += payload
            if b1 & 0x80:
                return msg.decode()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def _tc(s):
    return str(s or "00:00:00").split(".")[0]


class ObsClient:
    def __init__(self):
        self.cfg = {"enabled": False, "host": "127.0.0.1", "port": 4455, "password": ""}
        self.snap = {"enabled": False, "connected": False, "error": ""}
        self.ws = None
        self.version = ""
        self._lock = threading.RLock()
        self._kick = threading.Event()
        self._rid = 0
        self._stop = False
        self.interval = 2.0
        threading.Thread(target=self._loop, daemon=True, name="obs").start()

    # ------------------------------------------------------------ config / lifecycle
    def configure(self, enabled, host, port, password):
        with self._lock:
            self.cfg = {"enabled": bool(enabled), "host": host or "127.0.0.1", "port": int(port), "password": password or ""}
            self._drop()
        self._kick.set()

    def stop(self):
        self._stop = True
        self._kick.set()
        with self._lock:
            self._drop()

    def _drop(self):
        if self.ws:
            self.ws.close()
        self.ws = None

    def _connect(self):
        c = self.cfg
        ws = WebSocket(c["host"], c["port"])
        try:
            hello = json.loads(ws.recv())
            if hello.get("op") != 0:
                raise WSError("unexpected greeting from server")
            ident = {"rpcVersion": 1, "eventSubscriptions": 0}  # no events: we poll, so nothing floods the socket
            auth = hello["d"].get("authentication")
            if auth:
                if not c["password"]:
                    raise WSError("OBS needs a password - enter it in the PC app (OBS tab)")
                secret = base64.b64encode(hashlib.sha256((c["password"] + auth["salt"]).encode()).digest()).decode()
                ident["authentication"] = base64.b64encode(hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
            ws.send(json.dumps({"op": 1, "d": ident}))
            try:
                reply = json.loads(ws.recv())
            except WSError:
                raise WSError("OBS rejected the login - check the password") from None
            if reply.get("op") != 2:
                raise WSError("OBS did not accept the connection")
        except Exception:
            ws.close()
            raise
        ws.sock.settimeout(4.0)
        self.ws = ws
        self.version = hello["d"].get("obsStudioVersion", "")

    # ------------------------------------------------------------ requests
    def request(self, rtype, data=None):
        with self._lock:
            if not self.ws:
                raise ObsLost("OBS is not connected")
            self._rid += 1
            rid = str(self._rid)
            try:
                self.ws.send(json.dumps({"op": 6, "d": {"requestType": rtype, "requestId": rid, "requestData": data or {}}}))
                while True:
                    m = json.loads(self.ws.recv())
                    if m.get("op") == 7 and m["d"].get("requestId") == rid:
                        break
            except (OSError, WSError, ValueError) as e:
                self._drop()
                self.snap = {**self.snap, "connected": False, "error": "connection lost"}
                raise ObsLost(f"OBS connection lost ({e})") from None
            st = m["d"]["requestStatus"]
            if not st.get("result"):
                raise ObsError(st.get("comment") or f"request failed (code {st.get('code')})")
            return m["d"].get("responseData") or {}

    def _opt(self, rtype, data=None):
        try:
            return self.request(rtype, data)
        except ObsError:
            return None

    def _snapshot(self):
        r = self.request
        sc = r("GetSceneList")
        scenes = [s["sceneName"] for s in sorted(sc["scenes"], key=lambda s: s["sceneIndex"])]
        cur = sc.get("currentProgramSceneName", "")
        rec, st = r("GetRecordStatus"), r("GetStreamStatus")
        vc, rb = self._opt("GetVirtualCamStatus"), self._opt("GetReplayBufferStatus")
        special = self._opt("GetSpecialInputs") or {}
        names = []
        for k in ("desktop1", "desktop2", "mic1", "mic2", "mic3", "mic4"):
            if special.get(k) and special[k] not in names:
                names.append(special[k])
        inputs = []
        for n in names:
            m = self._opt("GetInputMute", {"inputName": n})
            if m is not None:
                inputs.append({"name": n, "muted": bool(m["inputMuted"])})
        items = [{"id": i["sceneItemId"], "name": i["sourceName"], "enabled": bool(i["sceneItemEnabled"])}
                 for i in (self._opt("GetSceneItemList", {"sceneName": cur}) or {}).get("sceneItems", [])]
        return {"enabled": True, "connected": True, "error": "", "version": self.version, "scenes": scenes, "current": cur,
                "recording": bool(rec["outputActive"]), "paused": bool(rec.get("outputPaused")), "rec_time": _tc(rec.get("outputTimecode")),
                "streaming": bool(st["outputActive"]), "live_time": _tc(st.get("outputTimecode")),
                "virtualcam": bool(vc and vc.get("outputActive")), "has_vcam": vc is not None,
                "replay": bool(rb and rb.get("outputActive")), "has_replay": rb is not None, "inputs": inputs, "items": items}

    def _loop(self):
        while not self._stop:
            try:
                if not self.cfg["enabled"]:
                    self.snap = {"enabled": False, "connected": False, "error": ""}
                else:
                    with self._lock:
                        if not self.ws:
                            self._connect()
                    self.snap = self._snapshot()
            except ObsLost:
                pass  # request() already recorded it
            except (OSError, WSError, ObsError, KeyError, ValueError) as e:
                with self._lock:
                    self._drop()
                self.snap = {"enabled": True, "connected": False, "error": str(e) or e.__class__.__name__}
            self._kick.wait(self.interval if self.snap.get("connected") or not self.cfg["enabled"] else 4.0)
            self._kick.clear()

    def light(self):
        s = self.snap
        if not s.get("enabled"):
            return None
        return {"c": bool(s.get("connected")), "rec": bool(s.get("recording")), "live": bool(s.get("streaming")),
                "t": s.get("rec_time", "")}

    # ------------------------------------------------------------ actions
    def do(self, a):
        op, r = a["op"], self.request
        simple = {"record_toggle": "ToggleRecord", "record_start": "StartRecord", "record_stop": "StopRecord",
                  "record_pause": "ToggleRecordPause", "stream_toggle": "ToggleStream", "stream_start": "StartStream",
                  "stream_stop": "StopStream", "replay_toggle": "ToggleReplayBuffer", "replay_save": "SaveReplayBuffer",
                  "virtualcam_toggle": "ToggleVirtualCam"}
        if op in simple:
            r(simple[op])
        elif op == "scene":
            r("SetCurrentProgramScene", {"sceneName": a["scene"]})
        elif op in ("mute_toggle", "mute", "unmute", "volume_set"):
            name = a["input"] or self._first_input()
            if op == "mute_toggle":
                r("ToggleInputMute", {"inputName": name})
            elif op == "volume_set":
                r("SetInputVolume", {"inputName": name, "inputVolumeMul": max(0.0, min(1.0, float(a["value"] or 100) / 100))})
            else:
                r("SetInputMute", {"inputName": name, "inputMuted": op == "mute"})
        elif op in ("source_toggle", "source_show", "source_hide"):
            scene = a["scene"] or r("GetSceneList").get("currentProgramSceneName", "")
            item = r("GetSceneItemId", {"sceneName": scene, "sourceName": a["source"]})["sceneItemId"]
            if op == "source_toggle":
                on = not r("GetSceneItemEnabled", {"sceneName": scene, "sceneItemId": item})["sceneItemEnabled"]
            else:
                on = op == "source_show"
            r("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": item, "sceneItemEnabled": on})
        self._kick.set()  # refresh the dashboard right away

    def _first_input(self):
        inputs = self.snap.get("inputs") or []
        if not inputs:
            raise ObsError("no audio input name given")
        return next((i["name"] for i in inputs if "mic" in i["name"].lower()), inputs[0]["name"])
