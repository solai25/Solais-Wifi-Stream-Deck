"""Encrypts small secrets (the OBS password) at rest with Windows DPAPI (bound to the Windows user account).
Other platforms fall back to base64 obfuscation, which is NOT encryption (only used for development/tests)."""
import base64
import sys

IS_WIN = sys.platform == "win32"

if IS_WIN:
    import ctypes
    from ctypes import wintypes as wt

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32, _kernel32 = ctypes.WinDLL("crypt32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    _args = [ctypes.POINTER(_BLOB), ctypes.c_void_p, ctypes.POINTER(_BLOB), ctypes.c_void_p, ctypes.c_void_p,
             wt.DWORD, ctypes.POINTER(_BLOB)]
    _crypt32.CryptProtectData.argtypes = _args
    _crypt32.CryptUnprotectData.argtypes = _args
    _crypt32.CryptProtectData.restype = _crypt32.CryptUnprotectData.restype = wt.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    def _dpapi(fn, data):
        buf = ctypes.create_string_buffer(data, len(data))
        src, out = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _BLOB()
        if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
            raise OSError(ctypes.get_last_error(), "DPAPI call failed")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def protect(text):
    if not text:
        return ""
    raw = text.encode("utf-8")
    if IS_WIN:
        return "dpapi:" + base64.b64encode(_dpapi(_crypt32.CryptProtectData, raw)).decode()
    return "plain:" + base64.b64encode(raw).decode()


def unprotect(blob):
    try:
        kind, _, b64 = str(blob or "").partition(":")
        raw = base64.b64decode(b64)
        if kind == "dpapi" and IS_WIN:
            return _dpapi(_crypt32.CryptUnprotectData, raw).decode("utf-8")
        if kind == "plain":
            return raw.decode("utf-8")
    except Exception:
        pass
    return ""  # unreadable (e.g. config copied to another Windows account): user must re-enter it
