"""Validated storage for uploaded button images and sound files.

Files are content-addressed (sha256 prefix), type-checked by magic bytes, size-capped, and written atomically.
Nothing user-supplied is ever used as a file name, so path traversal is impossible by construction."""
import hashlib
import os
import re
import struct
import time

from . import store

IMG_MAX, SND_MAX, DIR_MAX = 400_000, 20_000_000, 400_000_000
IMG_RE = re.compile(r"^[0-9a-f]{20}\.png$")
SND_RE = re.compile(r"^[0-9a-f]{20}\.(wav|mp3|ogg|flac)$")


def _dir_size(*folders):
    return sum(f.stat().st_size for d in folders if d.is_dir() for f in d.iterdir() if f.is_file())


def _save(folder, data, ext):
    folder.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(data).hexdigest()[:20] + ext
    path = folder / name
    if not path.exists():
        if _dir_size(store.MEDIA, store.SOUNDS) + len(data) > DIR_MAX:
            raise ValueError("media storage is full (400 MB) - delete unused images/sounds first")
        tmp = path.with_name(name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    return name


def save_image(data):
    if len(data) > IMG_MAX:
        raise ValueError("image is too large (max 400 KB)")
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("not a PNG image")
    w, h = struct.unpack(">II", data[16:24])
    if not (0 < w <= 512 and 0 < h <= 512):
        raise ValueError("image must be at most 512x512 px")
    return _save(store.MEDIA, data, ".png")


def sniff_sound(data):
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"
    if data[:4] == b"OggS":
        return ".ogg"
    if data[:4] == b"fLaC":
        return ".flac"
    if data[:3] == b"ID3" or (len(data) > 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return ".mp3"
    return None


def save_sound(data):
    if len(data) > SND_MAX:
        raise ValueError("sound file is too large (max 20 MB)")
    ext = sniff_sound(data)
    if not ext:
        raise ValueError("unsupported audio file (use WAV, MP3, OGG or FLAC)")
    return _save(store.SOUNDS, data, ext)


def gc(deck_data, min_age=3600):
    """Delete media nobody references any more (files younger than min_age are kept: an editor may still be open)."""
    used = {x.get(k) for x in deck_data["buttons"] + deck_data["sounds"] for k in ("image", "file")}
    now = time.time()
    for folder in (store.MEDIA, store.SOUNDS):
        if folder.is_dir():
            for f in folder.iterdir():
                if f.is_file() and f.name not in used and now - f.stat().st_mtime > min_age:
                    f.unlink(missing_ok=True)
