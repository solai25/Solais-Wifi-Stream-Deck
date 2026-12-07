# Solai's Wifi Stream Deck

Turn any phone or tablet (iPhone, iPad, Android) into a Stream Deck for your Windows PC. A desktop app serves a touch-friendly web
page over your local network; every button can press shortcuts, launch programs, play sound effects, control your microphone and
speakers, drive OBS Studio, switch lights, call web hooks, or run a whole sequence of those.

100% local: no cloud, no accounts, no analytics, no external requests. The core is pure Python standard library.


### App Preview
<div style="display: flex; gap: 16px; justify-content: center;">
<img height="350" alt="App Preview" src="app_preview\preview_1.png"/>
<img height="350" alt="App Preview" src="app_preview\preview_2.png"/>
<img height="350" alt="App Preview" src="app_preview\preview_3.png"/>
</div>

## Features

| Area | What you get |
|---|---|
| **Deck** | 4 default buttons, add up to **20**. Per button: label, emoji **or PNG/JPG/WebP image icon**, colour, confirm-before-run, any number of steps. |
| **Multi-action** | Run **all steps in sequence** (instant), or **one step per tap** (step by step, badge shows the next step). Optional **repeat ×N**. A red **■ Stop** pill cancels a running macro. |
| **Sound board** | **30** sound buttons (WAV/MP3/OGG/FLAC up to 20 MB), same emoji/image icons. Overlap / restart / toggle modes, per-sound and master volume, pick the output device (e.g. a virtual cable into OBS or Discord). 4 starter sounds are generated on first run. |
| **Audio** | Always-visible **mic LIVE/MUTED** and **speaker volume/MUTED** pills (tap to mute). Audio tab: volume sliders, mute, and **route audio** by switching the default playback / recording device. Also available as button actions. |
| **OBS** | Live dashboard: switch **scenes**, start/stop **recording** and **streaming**, pause, virtual camera, replay-buffer save, toggle **sources/cameras**, mute **audio inputs**. Status pill (● REC 00:12:03) in the header on every tab. Every OBS operation is also a button action. |
| **Lights** | **Elgato Key Light** action (on/off/toggle/brightness/temperature) and a generic **HTTP request** action for Hue, Home Assistant, WLED, Shelly, webhooks, etc. |
| **Actions** | Keyboard shortcut (picker or *Record*), type text (Unicode/emoji), open program/file/folder (searchable Start Menu list), open website, run command, media keys, lock PC, monitors off, wait, play sound, audio/mic control, OBS, light, HTTP. |
| **Re-arrange** | Edit mode (✎): drag the **⠿** handle to reorder (touch or mouse), or use ◀ ▶ in the editor. |
| **Devices** | iOS Safari, Android Chrome, tablets (more columns on wide screens), PC browsers. Add to Home Screen for full-screen. Haptics on Android. |
| **PC app** |  QR pairing, PIN, device list with revoke, activity log, **minimise to system tray**, start with Windows, start minimised. |
| **Persistence** | Everything is saved to `data/` and restored on the next start (atomic writes, automatic backup, corruption recovery). |
| **USB** | iPhone: Personal Hotspot over USB. Android: USB tethering, or one-click `adb reverse` (see below). |

## Quick start (Windows)

1. Install Python 3.9+ from python.org (tick **Add to PATH**).
2. Double-click **`run.bat`**. It creates `.venv` here and installs the optional packages (each one separately).
3. Allow **Private networks** in the Windows Firewall prompt.
4. Scan the QR code in the app with the phone camera; the deck opens already paired.

No QR? Open `http://<address shown in the app>:8765/` and type the PIN. Manual start: `python app.py` (GUI) or `python app.py --headless`.

### Optional packages (`requirements.txt`)

The app runs without any of them; each one unlocks a feature and the app tells you when it is missing.

| Package | Unlocks | Without it |
|---|---|---|
| `segno` | QR code in the PC app | type the address instead |
| `miniaudio` | MP3/OGG/FLAC, overlapping sounds, volume, output-device routing | WAV only, one sound at a time, default device |
| `pystray` + `Pillow` | system-tray icon | normal minimise / close |

## Connecting a phone

Phone and PC only need to share a network. The app's **Address** list labels common cases:

| Connection | How |
|---|---|
| Same router Wi-Fi | Best latency and reliability. |
| PC joins the iPhone **Personal Hotspot** over Wi-Fi | Uses the PC's built-in Wi-Fi. Address looks like `172.20.10.x`. Set the Windows network to **Private**. |
| **iPhone over USB** | Plug in the iPhone (needs iTunes or the Apple Devices app installed so Windows has the Apple USB driver), turn on **Personal Hotspot**. Windows gets an "Apple Mobile Device Ethernet" adapter with a `172.20.10.x` address: pick it in the list, scan the QR. No Wi-Fi involved. |
| **Android over USB** | Option A: Settings → Network → *USB tethering*; pick the `192.168.42.x` address. Option B: enable USB debugging, install Android platform-tools, click **USB: Android (adb)** in the app, then open `http://localhost:8765/` on the phone. |
| Windows Mobile Hotspot | The PC shares its own Wi-Fi (usually `192.168.137.1`); Windows needs an internet source on the PC to switch it on. |
| Tailscale | `100.64.0.0/10` addresses are accepted; use the PC's Tailscale IP. |

There is no way to run a web page over a bare USB cable on iOS without a network layer, which is why USB uses the hotspot adapter.

## Using it

* **Tap** a button to run it. **✎** toggles edit mode: tap a button to edit, **+** to add, drag **⠿** to reorder. **⚙** = appearance, backup, unpair.
* **Sounds tab**: tap to play; ✎ to add/edit. Upload from the phone's Files app or from the PC browser.
* **Audio tab**: sliders, mute buttons, device pickers for speakers, microphone and the soundboard output.
* **OBS tab**: enable OBS control in the PC app first (OBS tab there) with the port/password from OBS → *Tools → WebSocket Server Settings*.
* **Images**: any picture is resized in the browser to ≤256 px PNG (typically 2-80 KB) before upload; *Fit inside* keeps the whole picture, *Fill the button* covers the key.
* **Lights**: Elgato: add an *Elgato light* step with the lamp's IP. Others via *HTTP request*, e.g.
  Home Assistant `POST http://ha:8123/api/services/light/toggle`, header `Authorization: Bearer <token>`, body `{"entity_id":"light.desk"}`;
  WLED `GET http://<ip>/win&T=2`; Hue (bridge API v1) `PUT http://<bridge>/api/<user>/lights/1/state` body `{"on":true}`.

### Multi-actions

A button is a list of steps. *All steps in sequence* runs them back to back (use **Wait** steps for pacing, e.g. open app → wait 2 s → shortcut → type text). *One step per tap* advances one step each tap and wraps around, great for "scene → record → stop" flows. *Repeat* loops the sequence (1-99). Total waiting per run is capped at 60 s; **■ Stop** cancels it.

## Data and backup

| Path | Content |
|---|---|
| `data/deck.json` | buttons, sounds, soundboard settings, appearance (**Export** in ⚙ saves the layout) |
| `data/server.json` | port, PIN, paired-device token hashes, OBS login (**password encrypted with Windows DPAPI**) |
| `data/media/`, `data/sounds/` | uploaded icons/sounds, content-addressed; unreferenced files are removed after an hour |
| `data/*.bak`, `data/deck.log` | previous save, rotating log |

To move to another PC copy `data/` (re-enter the OBS password; DPAPI is per Windows user).

## Security

An authenticated device can type keys and start programs, so it is protected like a remote control.

**Controls in place**

* Only RFC 1918 / loopback / link-local / Tailscale client addresses are served; the public internet is refused even if you port-forward.
* Pairing needs the PIN; tokens are 192-bit random, stored only as SHA-256 hashes, revocable per device. Wrong PIN ×5 → 60 s lockout per address, plus a global cap.
* Every API call needs the `X-Token` header; JSON-only bodies, `Host` must be an IP/localhost/this PC (blocks DNS rebinding), `Origin` must match (blocks cross-site requests).
* Strict CSP (`default-src 'self'`, no inline scripts), `nosniff`, frame/referrer/permissions headers, no external fonts/scripts/requests.
* Uploads: type-sniffed, size-capped (images ≤400 KB and ≤512 px, sounds ≤20 MB, 400 MB total), stored under content hashes, never under user-chosen names. Image/sound ids are validated against strict patterns everywhere.
* Connection cap, request-size caps, read timeouts, `SO_REUSEADDR` disabled on Windows so no other process can share the port.
* **Allow editing buttons from phones** can be switched off: phones can then only press buttons, play sounds and change audio/OBS state. Creating/changing actions (which can run commands) is limited to the PC.
* OBS password encrypted at rest (DPAPI); API responses never contain the PIN, token hashes or passwords.

**Review result**: automated tests (`tests/`) exercise each control above. Findings fixed during review: stricter network allow-list (documentation/reserved ranges were previously treated as private), negative `Content-Length`, connection exhaustion, control characters in labels, rebinding/cross-origin checks, secret-at-rest for OBS.

**Residual risks (read these)**

* Traffic is **plain HTTP** (a self-signed certificate would force warnings on every phone). Anyone who can sniff your Wi-Fi can read the token. Use a network you trust, WPA2/3, or Tailscale/USB.
* The PIN is stored in `server.json` in plain text (it must be displayed). Protect the folder; use **New PIN** and **Revoke all** after sharing a network.
* A paired *editor* device can run arbitrary commands, make HTTP requests from your PC to your LAN, and upload audio that is decoded by `miniaudio`'s C decoders. Only pair devices you own; turn off phone editing for shared devices.
* `adb reverse` makes the phone appear as `localhost`, which counts as the PC itself (it can edit). That is intentional for a USB-cabled, debugging-authorised phone.
* Dependencies are version-ranged, not hash-pinned. Install from PyPI on a clean venv and keep them updated.

## Platform notes

* iOS Safari: no vibration API; no Wake Lock over plain HTTP → set **Auto-Lock: Never** (or use Guided Access). *Add to Home Screen* uses separate storage: type the PIN once there.
* Android Chrome: vibration works; Wake Lock needs HTTPS, so set a long screen timeout. "Add to Home screen" over HTTP opens a browser tab rather than a standalone app.
* Windows ignores injected keys for windows running as administrator unless this app is elevated too; some games read raw input and ignore them.
* `Win+L` cannot be injected: use the *Lock PC* system action. Key injection uses Windows virtual-key codes (other OSes dry-run for testing).
* Speaker/mic control uses Windows Core Audio; switching default devices uses the (undocumented but long-stable) `IPolicyConfig` interface.

## Architecture

```
app.py                GUI (tkinter): QR, PIN, OBS settings, devices, log, tray, dragon icon; --headless
assets/               dragon icons (PNG/ICO), generated by tools/make_icons.py from the 🐲 emoji (Noto Color Emoji, Apache-2.0)
deck/store.py         JSON persistence, schema v2, validation/sanitising, defaults
deck/actions.py       action validation + executors (SendInput, open, http, light, audio, sound, obs), cancellation
deck/keys.py          key names / virtual-key codes / shortcut parsing
deck/server.py        HTTP server, pairing/auth, API, hardening
deck/media.py         validated image/sound storage + garbage collection
deck/soundboard.py    sound playback (miniaudio / winsound / dry-run) + starter sounds
deck/winaudio.py      Core Audio via ctypes COM (volume, mute, default devices) on one COM thread
deck/obs.py           OBS WebSocket 5 client (stdlib RFC 6455) + status thread
deck/secret.py        DPAPI secret storage
deck/sysutil.py       LAN IPs, adb helper, Start Menu apps, run-at-login
web/                  index.html, style.css, app.js (no build step)
tests/                backend suite, mock OBS, real-browser UI suite
```

| API (X-Token required unless noted) | |
|---|---|
| `POST /api/pair` (no token) | PIN → token |
| `GET /api/state`, `GET /api/rev` | full state / cheap 1.5 s poll (revision, mic/speaker, OBS, step badges) |
| `POST /api/press`, `POST /api/stop` | run a button (or inline test actions: editors only) / cancel everything |
| `PUT /api/config`, `POST /api/reset` | buttons, sounds, appearance (editors only) |
| `POST /api/media`, `POST /api/sound-file`, `GET /api/media/<id>` | uploads (editors only) / icon download |
| `POST /api/sound/play`, `PUT /api/soundboard` | play / master volume + output device |
| `GET/POST /api/audio`, `GET/POST /api/obs` | audio status/control, OBS status/control |

Add an action type: validator + executor in `actions.py`, then `STEP_TYPES`, `NEW_STEP`, `stepFields` in `web/app.js`.

## Tests

```
python tests/test_backend.py     # 78 checks: API, security, uploads, sounds, audio (fake), OBS (mock server), actions
pip install playwright pillow && playwright install chromium
python tests/test_ui.py          # real browser: phone touch, drag reorder, uploads, tabs, Android/iPad layouts, console errors
```

**Verification status**: the server, web UI, OBS client, persistence and security controls are covered by the tests above (run on Linux with
fakes; key/sound output in dry-run). The Windows-only layers were written against the documented APIs but **could not be run on Windows
while this was built**: `SendInput` key injection, Core Audio COM calls (`deck/winaudio.py`), DPAPI, `miniaudio` playback, the tkinter window/tray,
registry start-up. They fail soft (errors go to the Activity tab and `data/deck.log`), and `python app.py --headless` plus the web UI work
without the GUI. Please report anything odd with the log lines.

Single exe: `pip install pyinstaller && pyinstaller --noconsole --onefile --icon assets/dragon.ico --add-data "web;web" --add-data "assets;assets" app.py`
(keep `data/` beside the exe, or set `WSD_DATA`).

## Troubleshooting

* **Phone can't open the page**: same network? Windows profile *Private*? Firewall allowed? Try `http://<ip>:<port>/` on the PC first. Another copy running → change the port.
* **"Bad Host header"**: open the page by the IP/PC name shown in the app, not through a custom domain.
* **Wrong address in the QR**: choose the right adapter in the **Address** list (↻ re-detects).
* **A button does nothing**: use **Test** in the editor; check the Activity tab and `data/deck.log`.
* **No sound / only WAV**: install `miniaudio`; check the Audio tab shows the backend. **No mic pill**: Windows has no default recording device.
* **OBS offline**: enable the WebSocket server in OBS, match port/password in the PC app's OBS tab.
