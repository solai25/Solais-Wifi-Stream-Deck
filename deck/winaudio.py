"""Windows audio control: speaker/mic volume + mute, and switching the default playback/recording device.

Standard library only: talks to the Core Audio COM interfaces through raw vtable calls (ctypes). All COM work
runs on ONE dedicated worker thread (COM apartment rules), results are cached so the UI can poll cheaply.
Every failure is converted to a normal exception; the rest of the app keeps running.

IMPORTANT: written against the documented vtable layouts but could not be run on real Windows hardware where
it was authored. If something misbehaves, data/deck.log has the error and the rest of the app is unaffected."""
import ctypes
import logging
import queue
import sys
import threading
import time
import uuid

log = logging.getLogger("deck")
IS_WIN = sys.platform == "win32"
FLOW = {"o": 0, "i": 1}  # eRender / eCapture

if IS_WIN:
    from ctypes import wintypes as wt

    ole32 = ctypes.OleDLL("ole32")  # HRESULT results are checked automatically (OSError on failure)

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    def _guid(text):
        u, g = uuid.UUID(text), GUID()
        g.a, g.b, g.c = u.time_low, u.time_mid, u.time_hi_version
        for i, v in enumerate(u.bytes[8:]):
            g.d[i] = v
        return g

    class PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", wt.DWORD)]

    class PROPVARIANT(ctypes.Structure):  # 16 bytes on x86, 24 on x64
        _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                    ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p)]

    _VP = ctypes.c_void_p
    ole32.CoInitializeEx.argtypes = [_VP, wt.DWORD]
    ole32.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), _VP, wt.DWORD, ctypes.POINTER(GUID), ctypes.POINTER(_VP)]
    ole32.CoTaskMemFree.argtypes = [_VP]
    ole32.CoTaskMemFree.restype = None
    ole32.PropVariantClear.argtypes = [ctypes.POINTER(PROPVARIANT)]

    CLSID_ENUM = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")      # MMDeviceEnumerator
    IID_ENUM = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")        # IMMDeviceEnumerator
    IID_EPV = _guid("5CDF2C82-841E-4546-9722-0CF74078229A")         # IAudioEndpointVolume
    CLSID_POLICY = _guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9")    # PolicyConfigClient (Win7+)
    IID_POLICY = _guid("F8679F50-850A-41CF-9C72-430F290290C8")      # IPolicyConfig
    PKEY_NAME = PROPERTYKEY(_guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)  # PKEY_Device_FriendlyName
    CLSCTX_ALL = 23

    def _addr(p, idx):
        if not p:
            raise OSError("null COM pointer")
        vt = ctypes.cast(_VP(p), ctypes.POINTER(_VP))[0]
        return ctypes.cast(_VP(vt), ctypes.POINTER(_VP))[idx]

    def _com(p, idx, argtypes, *args):
        hr = ctypes.WINFUNCTYPE(ctypes.c_long, _VP, *argtypes)(_addr(p, idx))(_VP(p), *args)
        if hr < 0:
            raise OSError(f"COM error 0x{hr & 0xFFFFFFFF:08X} (vtable slot {idx})")

    def _release(p):
        if p:
            ctypes.WINFUNCTYPE(ctypes.c_ulong, _VP)(_addr(p, 2))(_VP(p))

    def _create(clsid, iid):
        out = _VP()
        ole32.CoCreateInstance(ctypes.byref(clsid), None, CLSCTX_ALL, ctypes.byref(iid), ctypes.byref(out))
        return out.value

    def _default(en, flow):  # IMMDeviceEnumerator::GetDefaultAudioEndpoint (slot 4), role eConsole
        out = _VP()
        _com(en, 4, (ctypes.c_int, ctypes.c_int, ctypes.POINTER(_VP)), flow, 0, ctypes.byref(out))
        return out.value

    def _epv(dev):  # IMMDevice::Activate (slot 3) -> IAudioEndpointVolume
        out = _VP()
        _com(dev, 3, (ctypes.POINTER(GUID), wt.DWORD, _VP, ctypes.POINTER(_VP)), ctypes.byref(IID_EPV), CLSCTX_ALL, None,
             ctypes.byref(out))
        return out.value

    def _dev_id(dev):  # IMMDevice::GetId (slot 5)
        s = ctypes.c_void_p()
        _com(dev, 5, (ctypes.POINTER(_VP),), ctypes.byref(s))
        try:
            return ctypes.wstring_at(s.value)
        finally:
            ole32.CoTaskMemFree(s)

    def _dev_name(dev):  # IMMDevice::OpenPropertyStore (slot 4) + IPropertyStore::GetValue (slot 5)
        ps = _VP()
        _com(dev, 4, (wt.DWORD, ctypes.POINTER(_VP)), 0, ctypes.byref(ps))
        pv = PROPVARIANT()
        try:
            _com(ps.value, 5, (ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT)), ctypes.byref(PKEY_NAME), ctypes.byref(pv))
            return ctypes.wstring_at(pv.p) if pv.vt == 31 and pv.p else "(unnamed device)"
        finally:
            ole32.PropVariantClear(ctypes.byref(pv))
            _release(ps.value)

    def _get_state(flow):
        en = _create(CLSID_ENUM, IID_ENUM)
        dev = ep = None
        try:
            dev = _default(en, flow)
            ep = _epv(dev)
            vol, mute = ctypes.c_float(), wt.BOOL()
            _com(ep, 9, (ctypes.POINTER(ctypes.c_float),), ctypes.byref(vol))   # GetMasterVolumeLevelScalar
            _com(ep, 15, (ctypes.POINTER(wt.BOOL),), ctypes.byref(mute))          # GetMute
            return {"v": round(vol.value * 100), "m": bool(mute.value), "n": _dev_name(dev), "id": _dev_id(dev)}
        finally:
            _release(ep)
            _release(dev)
            _release(en)

    def _set_state(flow, volume=None, mute=None):
        en = _create(CLSID_ENUM, IID_ENUM)
        dev = ep = None
        try:
            dev = _default(en, flow)
            ep = _epv(dev)
            if volume is not None:  # SetMasterVolumeLevelScalar (slot 7)
                _com(ep, 7, (ctypes.c_float, _VP), ctypes.c_float(max(0, min(100, volume)) / 100), None)
            if mute is not None:    # SetMute (slot 14)
                _com(ep, 14, (wt.BOOL, _VP), 1 if mute else 0, None)
        finally:
            _release(ep)
            _release(dev)
            _release(en)

    def _devices(flow):
        en = _create(CLSID_ENUM, IID_ENUM)
        out, coll = [], _VP()
        try:
            default_id = ""
            try:
                d = _default(en, flow)
                default_id = _dev_id(d)
                _release(d)
            except OSError:
                pass
            _com(en, 3, (ctypes.c_int, wt.DWORD, ctypes.POINTER(_VP)), flow, 1, ctypes.byref(coll))  # EnumAudioEndpoints, ACTIVE
            n = wt.UINT()
            _com(coll.value, 3, (ctypes.POINTER(wt.UINT),), ctypes.byref(n))
            for i in range(n.value):
                dev = _VP()
                _com(coll.value, 4, (wt.UINT, ctypes.POINTER(_VP)), i, ctypes.byref(dev))
                try:
                    did = _dev_id(dev.value)
                    out.append({"id": did, "name": _dev_name(dev.value), "default": did == default_id})
                finally:
                    _release(dev.value)
            return out
        finally:
            _release(coll.value)
            _release(en)

    def _set_default(device_id):  # IPolicyConfig::SetDefaultEndpoint (slot 13) for all three roles
        pc = _create(CLSID_POLICY, IID_POLICY)
        try:
            for role in (0, 1, 2):
                _com(pc, 13, (ctypes.c_wchar_p, ctypes.c_int), device_id, role)
        finally:
            _release(pc)


class AudioControl:
    def __init__(self):
        self.available = IS_WIN
        self.snap = None
        self.error = ""
        self._q = queue.Queue()
        if self.available:
            threading.Thread(target=self._loop, daemon=True, name="audio-com").start()

    # ---- worker thread
    def _loop(self):
        ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
        last = 0.0
        while True:
            try:
                job = self._q.get(timeout=0.5)
            except queue.Empty:
                job = None
            if job:
                fn, box, ev = job
                try:
                    box.append(fn())
                except Exception as e:
                    box.append(e)
                ev.set()
            if job or time.time() - last > 1.0:
                self._refresh()
                last = time.time()

    def _refresh(self):
        snap = {}
        for k, flow in FLOW.items():
            try:
                snap[k] = _get_state(flow)
                self.error = ""
            except Exception as e:  # e.g. no microphone present
                snap[k] = None
                if k == "o":
                    self.error = str(e)
                    log.debug("audio state failed: %s", e)
        self.snap = snap

    def _run(self, fn, timeout=4.0):
        if not self.available:
            raise RuntimeError("Audio control needs Windows")
        box, ev = [], threading.Event()
        self._q.put((fn, box, ev))
        if not ev.wait(timeout):
            raise RuntimeError("audio worker timed out")
        if isinstance(box[0], Exception):
            raise box[0]
        return box[0]

    # ---- public API
    def light(self):
        """Cheap cached status for the always-visible header: {'o': {v, m, n}, 'i': {...}} or None."""
        if not self.snap:
            return None
        return {k: ({"v": v["v"], "m": v["m"], "n": v["n"]} if v else None) for k, v in self.snap.items()}

    def full(self):
        out = {"available": self.available, "state": self.light(), "error": self.error}
        if self.available:
            out["outputs"] = self._run(lambda: _devices(0))
            out["inputs"] = self._run(lambda: _devices(1))
        return out

    def do(self, op, value=""):
        if op in ("set_output", "set_input"):
            flow = 0 if op == "set_output" else 1
            want = str(value).strip().lower()

            def switch():
                for d in _devices(flow):
                    if d["id"] == value or (want and want in d["name"].lower()):
                        return _set_default(d["id"])
                raise RuntimeError(f"no device matching '{value}'")
            return self._run(switch)
        kind, _, what = op.partition("_")  # "out" / "in", then mute_toggle | mute | unmute | volume_set | volume_up | volume_down
        flow = 0 if kind == "out" else 1
        step = int(value) if str(value).isdigit() else 5

        def act():
            cur = _get_state(flow)
            if what == "mute_toggle":
                _set_state(flow, mute=not cur["m"])
            elif what in ("mute", "unmute"):
                _set_state(flow, mute=(what == "mute"))
            elif what == "volume_set":
                _set_state(flow, volume=int(value))
            elif what in ("volume_up", "volume_down"):
                _set_state(flow, volume=cur["v"] + (step if what == "volume_up" else -step))
            else:
                raise RuntimeError("unknown audio action")
        self._run(act)
