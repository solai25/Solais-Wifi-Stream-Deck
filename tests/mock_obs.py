"""Tiny fake OBS WebSocket v5 server for tests (implements the handshake, auth and a handful of requests)."""
import base64, hashlib, json, os, socket, struct, threading


def _recv_exact(c, n):
    b = b""
    while len(b) < n:
        d = c.recv(n - len(b))
        if not d:
            raise ConnectionError
        b += d
    return b


def read_frame(c):
    b1, b2 = _recv_exact(c, 2)
    n = b2 & 0x7F
    n = struct.unpack(">H", _recv_exact(c, 2))[0] if n == 126 else struct.unpack(">Q", _recv_exact(c, 8))[0] if n == 127 else n
    mask = _recv_exact(c, 4) if b2 & 0x80 else None
    data = _recv_exact(c, n)
    if mask:
        data = bytes(x ^ mask[i & 3] for i, x in enumerate(data))
    return b1 & 0x0F, data


def send_frame(c, data, op=1):
    data = data.encode() if isinstance(data, str) else data
    n = len(data)
    head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n))
    c.sendall(head + data)


class MockObs:
    def __init__(self, password="secret"):
        self.pw, self.scene, self.rec, self.live = password, "Main", False, False
        self.scenes = ["Main", "BRB", "Game"]
        self.muted = {"Mic/Aux": False, "Desktop Audio": False}
        self.items = {"Webcam": True, "Overlay": False}
        self.log = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        try:
            req = b""
            while b"\r\n\r\n" not in req:
                req += c.recv(4096)
            key = [l.split(b":", 1)[1].strip() for l in req.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0].decode()
            acc = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            c.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n".encode())
            salt, chal = base64.b64encode(os.urandom(8)).decode(), base64.b64encode(os.urandom(8)).decode()
            hello = {"obsStudioVersion": "30.0.0-mock", "obsWebSocketVersion": "5.4.0", "rpcVersion": 1}
            if self.pw:
                hello["authentication"] = {"challenge": chal, "salt": salt}
            send_frame(c, json.dumps({"op": 0, "d": hello}))
            op, data = read_frame(c)
            ident = json.loads(data)["d"]
            if self.pw:
                secret = base64.b64encode(hashlib.sha256((self.pw + salt).encode()).digest()).decode()
                want = base64.b64encode(hashlib.sha256((secret + chal).encode()).digest()).decode()
                if ident.get("authentication") != want:
                    send_frame(c, struct.pack(">H", 4009) + b"Authentication failed.", 8)
                    return c.close()
            send_frame(c, json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}}))
            while True:
                op, data = read_frame(c)
                if op == 8:
                    return
                m = json.loads(data)["d"]
                ok, code, resp, comment = True, 100, {}, ""
                t, d = m["requestType"], m.get("requestData") or {}
                self.log.append((t, d))
                if t == "GetSceneList":
                    resp = {"currentProgramSceneName": self.scene, "scenes": [{"sceneName": n, "sceneIndex": i} for i, n in reversed(list(enumerate(self.scenes)))]}
                elif t == "SetCurrentProgramScene":
                    if d["sceneName"] in self.scenes: self.scene = d["sceneName"]
                    else: ok, code, comment = False, 600, "No scene was found by that name."
                elif t == "GetRecordStatus": resp = {"outputActive": self.rec, "outputPaused": False, "outputTimecode": "00:00:07.123"}
                elif t == "GetStreamStatus": resp = {"outputActive": self.live, "outputTimecode": "00:00:00.000"}
                elif t == "GetVirtualCamStatus": resp = {"outputActive": False}
                elif t == "GetReplayBufferStatus": ok, code, comment = False, 604, "Replay buffer is not enabled."
                elif t == "GetSpecialInputs": resp = {"desktop1": "Desktop Audio", "desktop2": None, "mic1": "Mic/Aux", "mic2": None}
                elif t == "GetInputMute": resp = {"inputMuted": self.muted[d["inputName"]]}
                elif t == "ToggleInputMute": self.muted[d["inputName"]] ^= True; resp = {"inputMuted": self.muted[d["inputName"]]}
                elif t == "SetInputMute": self.muted[d["inputName"]] = d["inputMuted"]
                elif t == "GetSceneItemList": resp = {"sceneItems": [{"sceneItemId": i + 1, "sourceName": n, "sceneItemEnabled": v} for i, (n, v) in enumerate(self.items.items())]}
                elif t == "GetSceneItemId": resp = {"sceneItemId": list(self.items).index(d["sourceName"]) + 1}
                elif t == "GetSceneItemEnabled": resp = {"sceneItemEnabled": list(self.items.values())[d["sceneItemId"] - 1]}
                elif t == "SetSceneItemEnabled": self.items[list(self.items)[d["sceneItemId"] - 1]] = d["sceneItemEnabled"]
                elif t == "ToggleRecord": self.rec ^= True; resp = {"outputActive": self.rec}
                elif t == "StartStream": self.live = True
                elif t == "StopStream": self.live = False
                else: ok, code, comment = False, 204, "Unknown request type"
                send_frame(c, json.dumps({"op": 7, "d": {"requestType": t, "requestId": m["requestId"], "requestStatus": {"result": ok, "code": code, "comment": comment}, "responseData": resp}}))
        except (ConnectionError, OSError, ValueError, IndexError):
            pass
        finally:
            try: c.close()
            except OSError: pass
