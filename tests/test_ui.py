"""Real-browser UI test (needs `pip install playwright && playwright install chromium`):  python tests/test_ui.py
Drives the web UI like a phone (touch, 390 px wide) and like a PC (mouse drag), against fakes + a mock OBS."""
import os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["WSD_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from playwright.sync_api import sync_playwright
from PIL import Image, ImageDraw
from deck import actions, store
from deck.obs import ObsClient
from deck.server import DeckServer
from deck.soundboard import SoundBoard, seed_starter_sounds, _wav_bytes, _starter_waves
from mock_obs import MockObs

OUT = os.environ.get("UI_SHOTS", "/tmp")
fails = 0
def ok(c, m):
    global fails
    print(("PASS " if c else "FAIL ") + m); fails += not c

class FakeAudio:
    available = True
    def __init__(self): self.s = {"o": {"v": 40, "m": False, "n": "Speakers (Realtek)"}, "i": {"v": 70, "m": False, "n": "USB Microphone"}}
    def light(self): return self.s
    def full(self): return {"available": True, "state": self.s, "error": "", "outputs": [{"id": "a", "name": "Speakers (Realtek)", "default": True}, {"id": "b", "name": "Headset", "default": False}], "inputs": [{"id": "m", "name": "USB Microphone", "default": True}]}
    def do(self, op, value=""):
        if op == "in_mute_toggle": self.s["i"]["m"] = not self.s["i"]["m"]
        if op == "out_volume_set": self.s["o"]["v"] = int(value)

deck = store.JsonStore("deck.json", store.sanitize_deck); srv = store.JsonStore("server.json", store.sanitize_srv)
srv.data["server"]["port"] = 18767; srv.save()
sb = SoundBoard(deck); seed_starter_sounds(deck); audio, mock = FakeAudio(), MockObs("pw")
obs = ObsClient(); obs.interval = 0.3; obs.configure(True, "127.0.0.1", mock.port, "pw")
actions.services.update(audio=audio, soundboard=sb, obs=obs)
server = DeckServer(deck, srv, audio, sb, obs); events = []; server.on_event = events.append; server.start()
URL, PIN = "http://127.0.0.1:18767/", srv.data["server"]["pin"]
tmp = tempfile.mkdtemp()
big = Image.new("RGB", (1600, 1200)); d = ImageDraw.Draw(big)
for i in range(0, 1600, 20): d.rectangle([i, 0, i + 10, 1200], fill=(i % 255, 120, 255 - i % 255))
big.save(tmp + "/big.png"); open(tmp + "/boom.wav", "wb").write(_wav_bytes(_starter_waves()[2][3]))
errors = []

def watch(page):
    page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
    page.on("console", lambda m: errors.append("console: " + m.text) if m.type == "error" else None)

with sync_playwright() as p:
    b = p.chromium.launch()
    # ---------------------------------------------------------------- phone
    phone = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, has_touch=True, is_mobile=True,
                          user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148")
    pg = phone.new_page(); watch(pg)
    pg.goto(URL + "#pin=" + PIN); pg.wait_for_selector(".grid .key"); pg.wait_for_selector("#pMic.live")
    ok(pg.title() == "Solai's Wifi Stream Deck" and pg.locator("h1").inner_text() == "Solai's Wifi Stream Deck", "title + header use the new name")
    ok("#pin" not in pg.url and pg.locator(".key").count() == 4, "auto-paired via QR link; PIN removed from URL; 4 default buttons")
    ok(pg.locator("#pMic").is_visible() and "LIVE" in pg.locator("#pMic").inner_text() and "40%" in pg.locator("#pOut").inner_text(), "mic + speaker status pills visible at a glance")
    pg.screenshot(path=f"{OUT}/ui_deck.png")
    pg.locator(".key").nth(2).tap(); pg.wait_for_selector(".key.ok")
    ok(any("Screenshot" in e for e in events), "tap runs the button on the PC")
    pg.locator("#pMic").tap(); pg.wait_for_selector("#pMic.muted")
    ok("MUTED" in pg.locator("#pMic").inner_text() and audio.s["i"]["m"], "tap mic pill mutes the microphone")
    pg.locator("#pMic").tap()

    # ---- add a button with a big image
    pg.locator("#btnEdit").tap(); pg.wait_for_selector(".key.add"); pg.screenshot(path=f"{OUT}/ui_edit.png")
    ok(pg.locator(".grip").count() == 4, "edit mode shows a drag handle on every button")
    pg.locator(".key.add").tap(); pg.wait_for_selector("#fLabel")
    pg.fill("#fLabel", "Boss pic"); pg.set_input_files("#imgFile", tmp + "/big.png")
    pg.wait_for_selector("#thumb img")
    ids = os.listdir(store.MEDIA); size = Image.open(store.MEDIA / ids[0]).size
    ok(len(ids) == 1 and max(size) <= 256 and os.path.getsize(store.MEDIA / ids[0]) < 350000, f"1600x1200 image auto-converted to {size[0]}x{size[1]} PNG ({os.path.getsize(store.MEDIA / ids[0]) // 1024} KB)")
    pg.locator("[data-fit=cover]").tap()
    pg.select_option("#addType", "obs"); pg.locator("#addStep").tap(); pg.select_option("[data-f=op]", "scene"); pg.fill("[data-f=scene]", "BRB")
    pg.select_option("#addType", "sound"); pg.locator("#addStep").tap()
    pg.select_option("#addType", "audio"); pg.locator("#addStep").tap()
    pg.select_option("#fMode", "step")
    pg.locator("#save").tap(); pg.locator(".key:not(.add)").nth(4).wait_for()
    nb = store.JsonStore("deck.json", store.sanitize_deck).data["buttons"][-1]
    ok(nb["image"] and nb["fit"] == "cover" and nb["mode"] == "step" and [a["type"] for a in nb["actions"]] == ["obs", "sound", "audio"], "button saved: image, fill, step mode, obs+sound+audio steps")
    ok(pg.locator(".key.cover .pic").count() == 1 and pg.locator(".badge").inner_text() == "1/3", "image shown instead of emoji; step badge 1/3")
    pg.locator("#btnEdit").tap()
    pg.locator(".key.cover").tap(); pg.wait_for_selector(".badge:text('2/3')")
    ok(mock.scene == "BRB" and pg.locator(".badge").inner_text() == "2/3", "step mode: first tap ran the OBS step only, badge advanced")
    pg.screenshot(path=f"{OUT}/ui_deck5.png")

    # ---- sounds tab
    pg.locator("[data-tab=sounds]").tap(); pg.wait_for_selector(".grid .key"); ok(pg.locator(".grid .key").count() == 4, "Sounds tab shows the 4 starter sounds")
    pg.screenshot(path=f"{OUT}/ui_sounds.png")
    pg.locator("#btnEdit").tap(); pg.locator(".key.add").tap(); pg.wait_for_selector("#sndFile", state="attached")
    pg.set_input_files("#sndFile", tmp + "/boom.wav"); pg.wait_for_selector("#sndName:text('boom.wav')")
    pg.locator("#save").tap(); pg.locator(".key:not(.add)").nth(4).wait_for()
    ok(len(store.JsonStore("deck.json", store.sanitize_deck).data["sounds"]) == 5 and pg.locator("#fLabel").count() == 0, "uploaded + saved a 5th sound (label taken from file name)")
    pg.locator("#btnEdit").tap(); n = len(events); pg.locator(".grid .key").first.tap(); pg.wait_for_selector(".key.ok")

    # ---- audio tab
    pg.locator("[data-tab=audio]").tap(); pg.wait_for_selector("#aoVol"); pg.wait_for_selector("#aoSel option", state="attached")
    ok("Speakers (Realtek)" in pg.locator("#aoN").inner_text() and pg.input_value("#aoVol") == "40", "Audio tab shows device names and volumes")
    pg.locator("#aoVol").fill("65"); time.sleep(0.5)
    ok(audio.s["o"]["v"] == 65, "speaker volume slider changes the PC volume")
    pg.screenshot(path=f"{OUT}/ui_audio.png")

    # ---- OBS tab
    pg.locator("[data-tab=obs]").tap(); pg.wait_for_selector(".card .key.small"); time.sleep(0.4)
    names = pg.locator(".card .key.small .lb").all_inner_texts()
    ok({"Main", "BRB", "Game", "Webcam", "Mic/Aux"} <= set(names), "OBS tab lists scenes, cameras/sources and audio inputs")
    pg.locator(".key.small", has_text="Game").tap(); time.sleep(0.6)
    ok(mock.scene == "Game", "tap a scene button switches OBS scene")
    pg.locator(".key.small", has_text="Record").first.tap(); pg.wait_for_selector("#pObs.rec", timeout=8000)
    ok(mock.rec and "REC" in pg.locator("#pObs").inner_text(), "start recording from the OBS tab; REC pill appears everywhere")
    pg.screenshot(path=f"{OUT}/ui_obs.png")

    # ---- settings
    pg.locator("#btnSet").tap(); pg.wait_for_selector("[data-ui=theme]"); pg.select_option("[data-ui=theme]", "light"); time.sleep(0.6)
    ok(store.JsonStore("deck.json", store.sanitize_deck).data["ui"]["theme"] == "light", "appearance settings persist")
    pg.screenshot(path=f"{OUT}/ui_settings.png"); phone.close()

    # ---------------------------------------------------------------- PC: drag reorder with the mouse
    pc = b.new_context(viewport={"width": 1100, "height": 800}); pg = pc.new_page(); watch(pg)
    pg.goto(URL + "#pin=" + PIN); pg.wait_for_selector(".key"); pg.locator("#btnEdit").click(); pg.wait_for_selector(".grip")
    before = [k.get_attribute("data-id") for k in pg.locator(".key[data-id]").all()]
    g0 = pg.locator(".grip").nth(0).bounding_box(); t = pg.locator(".key[data-id]").nth(2).bounding_box()
    pg.mouse.move(g0["x"] + 10, g0["y"] + 10); pg.mouse.down(); pg.mouse.move(t["x"] + t["width"] / 2, t["y"] + t["height"] / 2, steps=12); pg.mouse.up(); time.sleep(0.8)
    after = store.JsonStore("deck.json", store.sanitize_deck).data["buttons"]
    ok([x["id"] for x in after][:3] == [before[1], before[2], before[0]], "drag the first button onto the third: order saved and persisted")
    ok(pg.locator("#view .grid").evaluate("g => getComputedStyle(g).gridTemplateColumns.split(' ').length") >= 3, "tablet/desktop width uses more columns")
    pg.screenshot(path=f"{OUT}/ui_desktop.png"); pc.close()

    for name in ("Pixel 7", "iPad Pro 11 landscape"):
        ctx = b.new_context(**p.devices[name]); pg = ctx.new_page(); watch(pg)
        pg.goto(URL + "#pin=" + PIN); pg.wait_for_selector(".grid .key"); pg.wait_for_selector("#pMic.live")
        cols = pg.locator("#view .grid").evaluate("g => getComputedStyle(g).gridTemplateColumns.split(' ').length")
        ok(pg.locator(".key").count() >= 4 and cols >= (2 if "Pixel" in name else 4), f"{name}: deck renders ({cols} columns)")
        pg.screenshot(path=f"{OUT}/ui_{name.split()[0].lower()}.png"); ctx.close()
    ok({d["name"] for d in srv.data["devices"]} >= {"Android phone", "iPhone"} and any("iPad" in d["name"] for d in srv.data["devices"]), "device names: iPhone / Android phone / iPad detected")
    b.close()

ok(not errors, "no JavaScript errors in the console" + ("" if not errors else ": " + "; ".join(errors[:4])))
obs.stop(); server.stop()
print("\nALL UI TESTS PASSED" if not fails else f"\n{fails} UI TEST(S) FAILED"); sys.exit(1 if fails else 0)
