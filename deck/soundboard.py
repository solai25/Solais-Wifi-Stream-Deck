"""Soundboard playback on the PC.

Backends, best first:
  miniaudio  (pip install miniaudio)  WAV/MP3/OGG/FLAC, overlapping sounds, per-sound + master volume,
             choice of output device (e.g. a virtual cable feeding OBS/Discord)
  winsound   (standard library)       WAV only, one sound at a time, default device, no volume
  dry-run    (non-Windows)            logs only, so the rest of the app can be tested anywhere
"""
import array
import io
import logging
import math
import random
import struct
import sys
import threading
import time
import wave

from . import media, store

log = logging.getLogger("deck")
MAX_VOICES = 16

try:
    import miniaudio
except ImportError:
    miniaudio = None
try:
    import winsound
except ImportError:
    winsound = None


class SoundBoard:
    def __init__(self, deck):
        self.deck = deck
        self._voices = {}  # voice id -> (sound id, stop Event)
        self._next = 0
        self._lock = threading.Lock()
        self._cache = {}   # path -> decoded PCM (small LRU-ish)
        self._devs = (0.0, [])
        self._ma_devices = None

    @property
    def backend(self):
        return "miniaudio" if miniaudio else "winsound" if winsound else "dry-run"

    def info(self):
        return {"backend": self.backend, "devices": self.devices(), "playing": len(self._voices)}

    def devices(self):
        """Output device names (cached 30 s). Empty without miniaudio: only the default device is available."""
        t, names = self._devs
        if miniaudio and time.time() - t > 30:
            try:
                self._ma_devices = miniaudio.Devices()  # keep alive: device ids are pointers into it
                names = [d["name"] for d in self._ma_devices.get_playbacks()]
            except Exception as e:
                log.warning("could not list audio devices: %s", e)
                names = []
            self._devs = (time.time(), names)
        return names

    # ------------------------------------------------------------ playback
    def play_id(self, sid):
        snd = next((s for s in self.deck.data["sounds"] if s["id"] == sid), None)
        if snd is None:
            raise RuntimeError("sound no longer exists")
        self.play(snd)

    def play(self, snd):
        path = store.SOUNDS / snd["file"]
        if not path.is_file():
            raise RuntimeError("sound file is missing - re-upload it")
        if snd["mode"] in ("restart", "toggle"):
            stopped = self._stop_sound(snd["id"])
            if snd["mode"] == "toggle" and stopped:
                return
        sb = self.deck.data["soundboard"]
        vol = snd["volume"] / 100 * sb["volume"] / 100
        if miniaudio:
            if len(self._voices) >= MAX_VOICES:
                raise RuntimeError("too many sounds playing at once")
            threading.Thread(target=self._play_ma, args=(path, vol, sb["device"], snd["id"]), daemon=True, name="sfx").start()
        elif winsound:
            if path.suffix != ".wav":
                raise RuntimeError("only WAV works without the 'miniaudio' package (pip install miniaudio)")
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        else:
            log.info("[dry-run] play %s at %.2f", path.name, vol)

    def _stop_sound(self, sid):
        with self._lock:
            hit = [ev for s, ev in self._voices.values() if s == sid]
        for ev in hit:
            ev.set()
        return bool(hit)

    def stop_all(self):
        with self._lock:
            evs = [ev for _, ev in self._voices.values()]
        for ev in evs:
            ev.set()
        if winsound and not miniaudio:
            winsound.PlaySound(None, winsound.SND_PURGE)

    def _decode(self, path):
        key = (str(path), path.stat().st_mtime)
        if key not in self._cache:
            if len(self._cache) > 40:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = miniaudio.decode_file(str(path), output_format=miniaudio.SampleFormat.SIGNED16,
                                                     nchannels=2, sample_rate=44100)
        return self._cache[key]

    def _device_id(self, name):
        if not name:
            return None
        self.devices()
        for d in (self._ma_devices.get_playbacks() if self._ma_devices else []):
            if d["name"] == name:
                return d["id"]
        return None  # device unplugged: fall back to the default one

    def _play_ma(self, path, vol, device_name, sid):
        stop, done = threading.Event(), threading.Event()
        with self._lock:
            self._next += 1
            vid = self._next
            self._voices[vid] = (sid, stop)
        dev = None
        try:
            snd = self._decode(path)
            samples = snd.samples

            def stream():
                required = yield b""  # miniaudio generator protocol: first value is primed with next()
                pos = 0
                while pos < len(samples) and not stop.is_set():
                    want = required * snd.nchannels
                    chunk = samples[pos:pos + want]
                    pos += want
                    if vol < 0.999:
                        chunk = array.array("h", [int(x * vol) for x in chunk])
                    required = yield chunk
                done.set()
                while True:  # keep feeding silence until the device is closed
                    required = yield b""

            gen = stream()
            next(gen)
            dev = miniaudio.PlaybackDevice(output_format=miniaudio.SampleFormat.SIGNED16, nchannels=snd.nchannels,
                                           sample_rate=snd.sample_rate, device_id=self._device_id(device_name),
                                           buffersize_msec=80)
            dev.start(gen)
            while not done.is_set() and not stop.is_set():
                time.sleep(0.02)
            time.sleep(0.2)  # let the device buffer drain
        except Exception as e:
            log.warning("sound failed (%s): %s", path.name, e)
        finally:
            if dev is not None:
                try:
                    dev.stop()
                    dev.close()
                except Exception:
                    pass
            with self._lock:
                self._voices.pop(vid, None)


# ---------------------------------------------------------------- starter sounds (synthesised, license-free)
def _wav_bytes(samples, rate=22050):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", max(-32767, min(32767, int(s * 32767)))) for s in samples))
    return buf.getvalue()


def _starter_waves(rate=22050):
    t = lambda n: [i / rate for i in range(int(rate * n))]  # noqa: E731
    ding = [0.5 * math.sin(2 * math.pi * 880 * x) * math.exp(-4 * x) + 0.3 * math.sin(2 * math.pi * 1320 * x) * math.exp(-6 * x) for x in t(0.9)]
    buzz = [0.35 * (1 if math.sin(2 * math.pi * 140 * x) > 0 else -1) * (1 - x / 0.5) for x in t(0.45)]
    pop = [0.8 * math.sin(2 * math.pi * (150 + 450 * math.exp(-25 * x)) * x) * math.exp(-18 * x) for x in t(0.2)]
    rnd, prev, whoosh = random.Random(7), 0.0, []
    for x in t(0.7):
        prev += (rnd.uniform(-1, 1) - prev) * (0.05 + 0.5 * x)  # low-pass opening up = rising whoosh
        whoosh.append(prev * 0.9 * math.sin(math.pi * x / 0.7) ** 2)
    return [("Ding", "🔔", "#f59e0b", ding), ("Buzzer", "❌", "#ef4444", buzz), ("Pop", "💥", "#8b5cf6", pop), ("Whoosh", "💨", "#14b8a6", whoosh)]


def seed_starter_sounds(deck):
    """First run only: four generated demo sounds so the Sounds tab works out of the box."""
    with deck.lock:
        if deck.data.get("seeded") or deck.data["sounds"]:
            return
        for i, (label, icon, color, wave_) in enumerate(_starter_waves()):
            name = media.save_sound(_wav_bytes(wave_))
            deck.data["sounds"].append({"id": f"s{i + 1}", "label": label, "icon": icon, "image": "", "fit": "contain", "color": color,
                                        "file": name, "fname": label + ".wav", "volume": 80, "mode": "overlap"})
        deck.data["seeded"] = True
        deck.save()
