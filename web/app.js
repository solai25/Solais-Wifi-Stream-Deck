"use strict";
/* Solai's Wifi Stream Deck - web UI. Vanilla JS, no build step, no external requests. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clone = o => JSON.parse(JSON.stringify(o));
const ls = {
  get: k => { try { return localStorage.getItem(k) || ""; } catch { return ""; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  del: k => { try { localStorage.removeItem(k); } catch { /* private mode */ } },
};
const S = {
  token: ls.get("wsd_token"), cfg: null, meta: null, rev: 0, edit: false, canEdit: false, max: 20, maxSounds: 30, tab: ls.get("wsd_tab") || "deck",
  sheet: false, device: "", guest: false, audio: null, audioOk: false, audioFull: null, obs: null, obsFull: null, obsSig: "", sb: null,
  steps: {}, running: 0, apps: null, touchAt: 0, justDragged: false,
};
const MODS = ["ctrl", "alt", "shift", "win"];
const COLORS = ["#3b82f6", "#10b981", "#ef4444", "#8b5cf6", "#f59e0b", "#ec4899", "#14b8a6", "#64748b", "#2b3140", "#0f172a"];
const EMOJI = "⏯ ⏭ ⏮ 🔇 🔉 🔊 🎤 📸 🖥 🔒 🎧 📁 🌐 💻 🎮 📋 🔍 💡 ⭐ 🚀 ⚙ 📝 🎬 🔴 🎵 😂 👏 🥁 🎺".split(" ");
const STEP_TYPES = {
  hotkey: "Keyboard shortcut", text: "Type text", open: "Open program / file", url: "Open website", command: "Run command",
  media: "Media key", system: "System", delay: "Wait", sound: "Play sound", audio: "Audio / mic control", obs: "OBS action",
  light: "Elgato light", http: "HTTP request (smart home, webhooks)",
};
const NEW_STEP = () => ({
  hotkey: { type: "hotkey", keys: "" }, text: { type: "text", text: "", enter: false }, open: { type: "open", path: "", args: "" },
  url: { type: "url", url: "" }, command: { type: "command", command: "", hidden: true }, media: { type: "media", key: "play_pause" },
  system: { type: "system", op: "lock" }, delay: { type: "delay", ms: 500 }, sound: { type: "sound", id: S.cfg.sounds[0]?.id || "" },
  audio: { type: "audio", op: "in_mute_toggle", value: "" }, obs: { type: "obs", op: "scene", scene: "", source: "", input: "", value: "" },
  light: { type: "light", host: "", op: "toggle", brightness: 50, temperature: 200 }, http: { type: "http", method: "GET", url: "", headers: "", body: "" },
});

/* ---------------------------------------------------------------- helpers */
let toastTimer;
function toast(m) { const t = $("#toast"); t.textContent = m; t.hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 2800); }
const setOnline = v => $("#dot").classList.toggle("on", v);
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
function ink(hex) { const n = parseInt(hex.slice(1), 16); return (((n >> 16) * 299 + ((n >> 8) & 255) * 587 + (n & 255) * 114) / 1000) > 165 ? "#111" : "#fff"; }
function deviceName() {
  const u = navigator.userAgent;
  return /iPhone/.test(u) ? "iPhone" : /iPad/.test(u) ? "iPad" : /Android/.test(u) ? (/Mobile/.test(u) ? "Android phone" : "Android tablet")
    : /Windows/.test(u) ? "Windows browser" : /Mac/.test(u) ? "Mac browser" : "Browser";
}
async function req(path, opt) {
  const r = await fetch(path, opt);
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { showAuth(); throw new Error("auth"); }
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
const api = (path, method = "GET", body) => req(path, { method, headers: { "Content-Type": "application/json", "X-Token": S.token }, body: body ? JSON.stringify(body) : undefined });
const upload = (path, blob, type) => req(path, { method: "POST", headers: { "Content-Type": type, "X-Token": S.token }, body: blob });
async function pair(pin) {
  const r = await fetch("/api/pair", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pin, name: deviceName() }) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "Pairing failed");
  S.token = j.token; ls.set("wsd_token", j.token);
}
function showAuth() { $("#app").hidden = true; $("#auth").hidden = false; closeSheet(); }

/* ---------------------------------------------------------------- images (PNG icons) */
const imgCache = new Map();
function imgUrl(id) {
  if (!imgCache.has(id)) {
    imgCache.set(id, fetch("/api/media/" + id, { headers: { "X-Token": S.token } }).then(r => (r.ok ? r.blob() : Promise.reject(new Error("img"))))
      .then(b => URL.createObjectURL(b)).catch(e => { imgCache.delete(id); throw e; }));
  }
  return imgCache.get(id);
}
const hydrate = root => $$("img[data-m]", root).forEach(img => imgUrl(img.dataset.m).then(u => { img.src = u; }).catch(() => img.remove()));
/* Any image the browser can decode -> PNG no larger than 256 px (retries smaller if still big). Keeps uploads small and fast. */
async function shrink(file) {
  const img = new Image(), url = URL.createObjectURL(file);
  try {
    img.src = url; await img.decode();
    for (const max of [256, 192, 128]) {
      const k = Math.min(1, max / Math.max(img.naturalWidth, img.naturalHeight));
      const c = document.createElement("canvas");
      c.width = Math.max(1, Math.round(img.naturalWidth * k)); c.height = Math.max(1, Math.round(img.naturalHeight * k));
      const g = c.getContext("2d"); g.imageSmoothingQuality = "high"; g.drawImage(img, 0, 0, c.width, c.height);
      const blob = await new Promise(res => c.toBlob(res, "image/png"));
      if (blob && blob.size <= 350000) return blob;
    }
    throw new Error("Image is too detailed - try a simpler one");
  } finally { URL.revokeObjectURL(url); }
}

/* ---------------------------------------------------------------- render */
function applyUi() {
  const u = S.cfg.ui, r = document.documentElement;
  r.dataset.theme = u.theme;
  for (const [k, v] of Object.entries({ "--h": u.button_height + "px", "--gap": u.gap + "px", "--r": u.radius + "px", "--accent": u.accent })) r.style.setProperty(k, v);
}
function autoCols(slots) {
  const w = window.innerWidth, fit = Math.max(2, Math.floor((w - 12) / 88));
  const want = w >= 700 ? (slots <= 4 ? slots : Math.ceil(Math.sqrt(slots * 2.2))) : slots <= 4 ? 2 : slots <= 9 ? 3 : 4;
  return Math.max(1, Math.min(fit, want));
}
function render() {
  applyUi(); renderPills();
  $$("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === S.tab));
  const editable = S.canEdit && (S.tab === "deck" || S.tab === "sounds");
  if (!editable) S.edit = false;
  $("#btnEdit").hidden = !editable; $("#btnEdit").classList.toggle("on", S.edit);
  document.body.classList.toggle("editing", S.edit);
  ({ deck: renderDeck, sounds: renderSounds, audio: renderAudio, obs: () => renderObs(true) })[S.tab]();
}
function setTab(t) { S.tab = t; ls.set("wsd_tab", t); S.edit = false; render(); if (t === "audio") fetchAudio(); if (t === "obs") fetchObs(); }

function renderPills() {
  const a = S.audio, mic = $("#pMic"), out = $("#pOut"), ob = $("#pObs");
  mic.hidden = out.hidden = !S.audioOk;
  if (S.audioOk) {
    mic.className = "pill " + (a?.i ? (a.i.m ? "muted" : "live") : "off");
    mic.innerHTML = a?.i ? `🎤 <b>${a.i.m ? "MUTED" : "LIVE"}</b> <small>${a.i.v}%</small>` : `🎤 <b>${a ? "no mic" : "…"}</b>`;
    out.className = "pill " + (a?.o ? (a.o.m ? "muted" : "live") : "off");
    out.innerHTML = a?.o ? `${a.o.m ? "🔇" : "🔊"} <b>${a.o.m ? "MUTED" : a.o.v + "%"}</b>` : `🔊 <b>…</b>`;
  }
  ob.hidden = !S.obs;
  if (S.obs) {
    ob.className = "pill " + (S.obs.rec ? "rec" : S.obs.live ? "live" : S.obs.c ? "" : "off");
    ob.textContent = !S.obs.c ? "OBS offline" : S.obs.rec ? `● REC ${S.obs.t}` : S.obs.live ? "● LIVE" : "OBS ready";
  }
  $("#pStop").hidden = !S.running;
  paintBadges();
}
const paintBadges = () => $$(".badge[data-bid]").forEach(b => { b.textContent = `${(S.steps[b.dataset.bid] || 0) + 1}/${b.dataset.n}`; });

/* ---------------------------------------------------------------- keys (deck + sounds) */
function keyEl(it, i, kind) {
  const el = document.createElement("button"), showLb = S.cfg.ui.show_labels && it.label;
  el.className = "key" + (it.image && it.fit === "cover" ? " cover" : ""); el.dataset.id = it.id;
  el.style.setProperty("--c", it.color); el.style.setProperty("--ink", ink(it.color));
  el.innerHTML = (it.image ? `<img class="pic" alt="" data-m="${esc(it.image)}">` : it.icon ? `<span class="ic">${esc(it.icon)}</span>` : "")
    + (showLb ? `<span class="lb">${esc(it.label)}</span>` : "")
    + (kind === "deck" && it.mode === "step" && it.actions.length ? `<span class="badge" data-bid="${it.id}" data-n="${it.actions.length}"></span>` : "")
    + (S.edit ? `<span class="grip" title="Drag to reorder">⠿</span>` : "");
  if (!el.querySelector(".pic, .ic, .lb")) el.insertAdjacentHTML("afterbegin", `<span class="lb">${esc(it.label || "·")}</span>`);
  hydrate(el);
  el.onclick = e => {
    if (S.justDragged || e.target.closest(".grip")) return;
    if (S.edit) return openEditor(kind, i);
    return kind === "deck" ? press(it, el) : playSound(it, el);
  };
  return el;
}
function flash(el, cls) { el.classList.add(cls); setTimeout(() => el.classList.remove(cls), 700); }
async function press(b, el) {
  if (!b.actions.length) return toast("No action yet - tap ✎ to edit");
  if (b.confirm && !confirm(`Run "${b.label || "button"}"?`)) return;
  el.classList.add("busy"); S.running++; renderPills();
  try {
    const r = await api("/api/press", "POST", { id: b.id });
    flash(el, r.ok ? "ok" : "err"); if (!r.ok) toast(r.error);
    if (r.step) { S.steps[b.id] = r.step % r.of; paintBadges(); }
  } catch (e) { flash(el, "err"); if (e.message !== "auth") toast(e.message); }
  finally { el.classList.remove("busy"); S.running = Math.max(0, S.running - 1); renderPills(); }
}
async function playSound(sn, el) {
  try { const r = await api("/api/sound/play", "POST", { id: sn.id }); flash(el, r.ok ? "ok" : "err"); if (!r.ok) toast(r.error); }
  catch (e) { flash(el, "err"); if (e.message !== "auth") toast(e.message); }
}
/* glow + ripple on touch, haptics where supported (Android) */
document.addEventListener("pointerdown", e => {
  const k = e.target.closest(".key"); if (!k || S.edit || k.classList.contains("add")) return;
  const r = k.getBoundingClientRect(), i = document.createElement("i");
  i.className = "rip"; i.style.left = (e.clientX - r.left) + "px"; i.style.top = (e.clientY - r.top) + "px";
  k.append(i); setTimeout(() => i.remove(), 650);
  k.classList.add("hit"); setTimeout(() => k.classList.remove("hit"), 240);
  if (S.cfg?.ui.haptics && navigator.vibrate) navigator.vibrate(12);
}, { passive: true });

/* drag handle (⠿) reordering: works with touch and mouse; the rest of the key still scrolls and taps normally */
function makeSortable(grid, commit) {
  let d = null;
  const pose = e => { d.key.style.transform = `translate(${e.clientX - d.x}px,${e.clientY - d.y}px) scale(1.07)`; };
  grid.addEventListener("pointerdown", e => {
    const grip = e.target.closest(".grip"); if (!grip) return;
    e.preventDefault(); grip.setPointerCapture(e.pointerId);
    d = { key: grip.closest(".key"), id: e.pointerId, x: e.clientX, y: e.clientY }; d.key.classList.add("lift");
  });
  grid.addEventListener("pointermove", e => {
    if (!d || e.pointerId !== d.id) return;
    e.preventDefault(); pose(e);
    d.key.style.pointerEvents = "none";
    const t = document.elementFromPoint(e.clientX, e.clientY)?.closest(".key[data-id]");
    d.key.style.pointerEvents = "";
    if (t && t !== d.key && t.parentElement === grid) {
      const ox = d.key.offsetLeft, oy = d.key.offsetTop, after = d.key.compareDocumentPosition(t) & Node.DOCUMENT_POSITION_FOLLOWING;
      grid.insertBefore(d.key, after ? t.nextSibling : t);
      d.x += d.key.offsetLeft - ox; d.y += d.key.offsetTop - oy; pose(e);
    }
  });
  const end = e => {
    if (!d || e.pointerId !== d.id) return;
    d.key.classList.remove("lift"); d.key.style.transform = ""; d = null;
    S.justDragged = true; setTimeout(() => { S.justDragged = false; }, 200);
    commit($$(".key[data-id]", grid).map(k => k.dataset.id));
  };
  grid.addEventListener("pointerup", end); grid.addEventListener("pointercancel", end);
}
async function reorder(kind, ids) {
  const map = new Map(S.cfg[kind].map(x => [x.id, x])), list = ids.map(id => map.get(id)).filter(Boolean);
  if (list.length !== S.cfg[kind].length || list.every((x, i) => x === S.cfg[kind][i])) return;
  S.cfg[kind] = list;
  try { const r = await api("/api/config", "PUT", { [kind]: list }); S.rev = r.rev; } catch (e) { toast(e.message); await load(); }
}
function gridOf(kind) {
  const items = S.cfg[kind === "deck" ? "buttons" : "sounds"], max = kind === "deck" ? S.max : S.maxSounds;
  const g = document.createElement("div"); g.className = "grid";
  const slots = items.length + (S.edit && items.length < max ? 1 : 0);
  g.style.setProperty("--cols", S.cfg.ui.columns || autoCols(slots));
  items.forEach((it, i) => g.append(keyEl(it, i, kind)));
  if (S.edit && items.length < max) {
    const a = document.createElement("button"); a.className = "key add"; a.innerHTML = `<span class="ic">+</span><span class="lb">Add ${kind === "deck" ? "button" : "sound"}</span>`;
    a.onclick = () => openEditor(kind, -1); g.append(a);
  }
  if (S.edit) makeSortable(g, ids => reorder(kind === "deck" ? "buttons" : "sounds", ids));
  return g;
}
const renderDeck = () => { $("#view").replaceChildren(gridOf("deck")); paintBadges(); };
function renderSounds() {
  const bar = document.createElement("div"); bar.className = "toolbar";
  bar.innerHTML = `<button class="chip" id="sbStopTop">■ Stop all</button><span class="mut">Vol</span><input type="range" min="0" max="100" id="sbVolTop" value="${S.cfg.soundboard.volume}">`;
  const sendVol = debounce(v => api("/api/soundboard", "PUT", { volume: v }).then(r => { S.rev = r.rev; }).catch(e => toast(e.message)), 150);
  $("#sbVolTop", bar).oninput = e => { S.cfg.soundboard.volume = +e.target.value; sendVol(+e.target.value); };
  $("#sbStopTop", bar).onclick = () => api("/api/stop", "POST", {}).catch(e => toast(e.message));
  const note = S.sb && S.sb.backend !== "miniaudio" ? `<p class="mut" style="padding:6px 14px 0">Playing with the basic backend (${esc(S.sb.backend)}): WAV only, no volume or routing. Install <b>miniaudio</b> for MP3/OGG, mixing, volume and output selection.</p>` : "";
  $("#view").replaceChildren(bar, gridOf("sounds"));
  if (note) bar.insertAdjacentHTML("afterend", note);
  if (!S.cfg.sounds.length) $("#view").insertAdjacentHTML("beforeend", `<p class="mut" style="padding:0 16px">No sounds yet. Tap ✎ then <b>Add sound</b> and upload a WAV/MP3/OGG/FLAC file.</p>`);
}

/* ---------------------------------------------------------------- state load / save */
async function load() {
  try {
    const st = await api("/api/state");
    Object.assign(S, { cfg: { ui: st.ui, buttons: st.buttons, sounds: st.sounds, soundboard: st.soundboard }, meta: st.meta, rev: st.rev, canEdit: st.edit,
      max: st.max_buttons, maxSounds: st.max_sounds, device: st.device, guest: st.guest, sb: st.sb, audioOk: st.audio_ok });
    $("#title").textContent = "Solai's Wifi Stream Deck";
    $("#auth").hidden = true; $("#app").hidden = false;
    setOnline(true); render();
    return true;
  } catch (e) { if (e.message !== "auth") setOnline(false); return false; }
}
async function saveList(kind, list) { const r = await api("/api/config", "PUT", { [kind]: list }); S.rev = r.rev; await load(); }

/* ---------------------------------------------------------------- hotkey helpers */
function parseHK(s) {
  const mods = new Set(); let key = "";
  (s || "").split("+").map(x => x.trim().toLowerCase()).filter(Boolean).forEach(p => { if (MODS.includes(p)) mods.add(p); else key = p; });
  return { mods, key };
}
const buildHK = (mods, key) => [...MODS.filter(m => mods.has(m)), ...(key ? [key] : [])].join("+");
function codeName(c) {
  if (/^Key[A-Z]$/.test(c)) return c[3].toLowerCase();
  if (/^Digit\d$/.test(c)) return c[5];
  if (/^F\d+$/.test(c)) return c.toLowerCase();
  if (/^Numpad\d$/.test(c)) return "num" + c[6];
  return ({ Enter: "enter", Escape: "esc", Tab: "tab", Space: "space", Backspace: "backspace", Delete: "delete", Insert: "insert", Home: "home", End: "end",
    PageUp: "pageup", PageDown: "pagedown", ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", PrintScreen: "printscreen",
    Pause: "pause", Minus: "-", Equal: "=", BracketLeft: "[", BracketRight: "]", Backslash: "\\", Semicolon: ";", Quote: "'", Comma: ",", Period: ".",
    Slash: "/", Backquote: "`" })[c] || "";
}
function recordKey(i) {
  toast("Press the shortcut on your PC keyboard…");
  const h = e => {
    e.preventDefault();
    const k = codeName(e.code); if (!k) return;
    const mods = new Set();
    if (e.ctrlKey) mods.add("ctrl"); if (e.altKey) mods.add("alt"); if (e.shiftKey) mods.add("shift"); if (e.metaKey) mods.add("win");
    document.removeEventListener("keydown", h, true);
    if (ed) { ed.it.actions[i].keys = buildHK(mods, k); renderSteps(); }
  };
  document.addEventListener("keydown", h, true);
}

/* ---------------------------------------------------------------- editors */
let ed = null; // { kind, idx, it, pos, total }
const FACE_LABELS = { deck: "button", sound: "sound" };
function faceHtml(it) {
  return `<label>Label</label><input id="fLabel" maxlength="24" value="${esc(it.label)}">
    <label>Emoji icon</label><input id="fIcon" maxlength="8" value="${esc(it.icon)}">
    <div class="chips">${EMOJI.map(e => `<button type="button" class="chip" data-emoji="${e}">${e}</button>`).join("")}</div>
    <label>Image icon (any picture - shown instead of the emoji, auto-resized)</label>
    <div class="row"><div class="thumb" id="thumb"></div><button type="button" class="btn sec" id="pickImg">Choose image…</button><button type="button" class="btn sec" id="clrImg">Remove</button></div>
    <input type="file" id="imgFile" accept="image/*">
    <div class="chips" id="fits"><button type="button" class="chip" data-fit="contain">Fit inside</button><button type="button" class="chip" data-fit="cover">Fill the button</button></div>
    <label>Color</label>
    <div class="chips" id="colors">${COLORS.map(c => `<button type="button" class="sw" style="background:${c}" data-color="${c}"></button>`).join("")}<input type="color" id="fColor" class="clr" value="${it.color}"></div>`;
}
function bindFace(it) {
  const paint = () => {
    $("#thumb").innerHTML = it.image ? `<img data-m="${esc(it.image)}" alt="">` : `<span class="mut">none</span>`; hydrate($("#thumb"));
    $$("#fits .chip").forEach(c => c.classList.toggle("on", c.dataset.fit === it.fit));
    $$("#colors .sw").forEach(s => s.classList.toggle("on", s.dataset.color === it.color));
  };
  paint();
  $("#pickImg").onclick = () => $("#imgFile").click();
  $("#clrImg").onclick = () => { it.image = ""; paint(); };
  $("#fColor").oninput = e => { it.color = e.target.value; paint(); };
  $("#imgFile").onchange = async e => {
    const f = e.target.files[0]; e.target.value = ""; if (!f) return;
    try { toast("Converting image…"); const blob = await shrink(f); it.image = (await upload("/api/media", blob, "image/png")).id; paint(); toast(`Image ready (${Math.round(blob.size / 1024)} KB)`); }
    catch (err) { toast(err.message || "Could not read that image"); }
  };
  return e => {
    const em = e.target.closest("[data-emoji]"); if (em) $("#fIcon").value = em.dataset.emoji;
    const sw = e.target.closest("[data-color]"); if (sw) { it.color = sw.dataset.color; $("#fColor").value = it.color; paint(); }
    const ft = e.target.closest("[data-fit]"); if (ft) { it.fit = ft.dataset.fit; paint(); }
  };
}
const readFace = it => { it.label = $("#fLabel").value.trim(); it.icon = $("#fIcon").value.trim(); };
const posHtml = () => `<label>Position</label><div class="row"><button type="button" class="chip" id="posL">◀</button><span id="posT"></span><button type="button" class="chip" id="posR">▶</button><span class="mut">or drag ⠿ in edit mode</span></div>`;
function bindPos() {
  const paint = () => { $("#posT").textContent = `${ed.pos + 1} of ${ed.total}`; };
  $("#posL").onclick = () => { ed.pos = Math.max(0, ed.pos - 1); paint(); };
  $("#posR").onclick = () => { ed.pos = Math.min(ed.total - 1, ed.pos + 1); paint(); };
  paint();
}
function openEditor(kind, idx) {
  const isNew = idx < 0, list = S.cfg[kind === "deck" ? "buttons" : "sounds"];
  const it = isNew
    ? (kind === "deck" ? { id: "", label: "New button", icon: "⭐", image: "", fit: "contain", color: COLORS[0], confirm: false, mode: "all", repeat: 1, actions: [] }
      : { id: "", label: "New sound", icon: "🔔", image: "", fit: "contain", color: COLORS[4], file: "", fname: "", volume: 100, mode: "overlap" })
    : clone(list[idx]);
  ed = { kind, idx, it, pos: isNew ? list.length : idx, total: list.length + (isNew ? 1 : 0) };
  if (kind === "deck") api("/api/obs").then(o => { S.obsFull = o; fillLists(); }).catch(() => {});
  const extra = kind === "deck" ? `
    <label class="chk" style="margin-top:14px"><input type="checkbox" id="fConfirm" ${it.confirm ? "checked" : ""}> Ask for confirmation before running</label>
    <label>Run mode</label>
    <select id="fMode"><option value="all" ${it.mode === "all" ? "selected" : ""}>All steps in sequence (instant multi-action)</option>
      <option value="step" ${it.mode === "step" ? "selected" : ""}>One step per tap (step by step)</option></select>
    <div id="repWrap"><label>Repeat the whole sequence (times)</label><input type="number" id="fRepeat" min="1" max="99" inputmode="numeric" value="${it.repeat}"></div>
    <label>Actions (run in order)</label><div id="steps"></div>
    <div class="row"><select id="addType">${Object.entries(STEP_TYPES).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select><button type="button" class="btn sec" id="addStep">+ Add</button></div>
    <datalist id="dl_scene"></datalist><datalist id="dl_source"></datalist><datalist id="dl_input"></datalist>`
    : `<label>Sound file (WAV, MP3, OGG or FLAC, up to 20 MB)</label>
    <div class="row"><button type="button" class="btn sec" id="pickSnd">Upload sound…</button><span class="mut" id="sndName">${esc(it.fname || (it.file ? "uploaded" : "none"))}</span></div>
    <input type="file" id="sndFile" accept="audio/*,.mp3,.wav,.ogg,.flac">
    <label>Volume: <span id="vOut">${it.volume}</span>%</label><input type="range" id="fVol" min="0" max="100" value="${it.volume}">
    <label>When tapped again while playing</label>
    <select id="fSMode"><option value="overlap" ${it.mode === "overlap" ? "selected" : ""}>Play on top (overlap)</option>
      <option value="restart" ${it.mode === "restart" ? "selected" : ""}>Restart from the beginning</option>
      <option value="toggle" ${it.mode === "toggle" ? "selected" : ""}>Stop it</option></select>`;
  openSheet(`<div class="phead"><h2>${isNew ? "New" : "Edit"} ${FACE_LABELS[kind]}</h2><button class="ibtn" data-x="close">✕</button></div>
    ${faceHtml(it)}${extra}${posHtml()}
    <div class="row end">${isNew ? "" : `<button class="btn danger" id="del">Delete</button>`}${isNew && kind === "sound" ? "" : `<button class="btn sec" id="test">▶ Test</button>`}<button class="btn" id="save">Save</button></div>`);
  const face = bindFace(it);
  $("#panel").onclick = e => face(e);
  bindPos();
  if (kind === "deck") {
    const steps = $("#steps"), rep = () => { $("#repWrap").hidden = $("#fMode").value === "step"; };
    rep(); $("#fMode").onchange = rep; renderSteps(); fillLists();
    $("#addStep").onclick = () => { it.actions.push(NEW_STEP()[$("#addType").value]); renderSteps(); };
    steps.addEventListener("input", onStepEdit); steps.addEventListener("change", onStepEdit); steps.addEventListener("click", onStepClick);
    $("#test").onclick = async () => { try { const r = await api("/api/press", "POST", { actions: it.actions }); toast(r.ok ? "Ran OK" : r.error); } catch (e) { toast(e.message); } };
  } else {
    $("#pickSnd").onclick = () => $("#sndFile").click();
    $("#sndFile").onchange = async e => {
      const f = e.target.files[0]; e.target.value = ""; if (!f) return;
      try { toast("Uploading…"); it.file = (await upload("/api/sound-file", f, "application/octet-stream")).file; it.fname = f.name.slice(0, 60); $("#sndName").textContent = it.fname; if (!$("#fLabel").value || /^New sound$/.test($("#fLabel").value)) $("#fLabel").value = f.name.replace(/\.[^.]+$/, "").slice(0, 24); toast("Sound uploaded"); }
      catch (err) { toast(err.message); }
    };
    $("#fVol").oninput = e => { it.volume = +e.target.value; $("#vOut").textContent = e.target.value; };
    if (!isNew) $("#test").onclick = async () => { try { const r = await api("/api/sound/play", "POST", { id: it.id }); if (!r.ok) toast(r.error); } catch (e) { toast(e.message); } };
  }
  $("#save").onclick = saveEditor;
  if (!isNew) $("#del").onclick = async () => {
    if (!confirm(`Delete this ${FACE_LABELS[kind]}?`)) return;
    const l = clone(list); l.splice(idx, 1);
    try { await saveList(kind === "deck" ? "buttons" : "sounds", l); closeSheet(); } catch (e) { toast(e.message); }
  };
}
function fillLists() {
  const o = S.obsFull || {}, set = (id, arr) => { const d = $("#" + id); if (d) d.innerHTML = (arr || []).map(x => `<option value="${esc(x)}">`).join(""); };
  set("dl_scene", o.scenes); set("dl_input", (o.inputs || []).map(i => i.name)); set("dl_source", (o.items || []).map(i => i.name));
}
async function saveEditor() {
  const it = ed.it; readFace(it);
  if (ed.kind === "deck") { it.confirm = $("#fConfirm").checked; it.mode = $("#fMode").value; it.repeat = Math.max(1, Math.min(99, +$("#fRepeat").value || 1)); }
  else { if (!it.file) return toast("Upload a sound file first"); it.mode = $("#fSMode").value; }
  const key = ed.kind === "deck" ? "buttons" : "sounds", list = clone(S.cfg[key]);
  if (ed.idx >= 0) list.splice(ed.idx, 1);
  list.splice(Math.min(ed.pos, list.length), 0, it);
  try { await saveList(key, list); closeSheet(); toast("Saved"); } catch (e) { toast(e.message); }
}

/* ---- action steps */
function renderSteps() {
  const a = ed.it.actions, box = $("#steps");
  box.innerHTML = a.length ? a.map((s, i) => `<div class="step"><div class="row"><b>${i + 1}. ${STEP_TYPES[s.type]}</b><span class="sp"></span>
      <button type="button" class="chip" data-act="up" data-i="${i}" ${i ? "" : "disabled"}>↑</button>
      <button type="button" class="chip" data-act="dn" data-i="${i}" ${i < a.length - 1 ? "" : "disabled"}>↓</button>
      <button type="button" class="chip" data-act="rm" data-i="${i}">✕</button></div>${stepFields(s, i)}</div>`).join("")
    : `<p class="mut">No actions yet - add one below.</p>`;
  fillLists();
}
const OBS_NEEDS = { scene: ["scene"], source_toggle: ["scene", "source"], source_show: ["scene", "source"], source_hide: ["scene", "source"], mute_toggle: ["input"], mute: ["input"], unmute: ["input"], volume_set: ["input", "value"] };
const OBS_HINT = { scene: "Scene name", source: "Source / camera name", input: "Audio input name (blank = mic)", value: "Volume 0-100" };
function stepFields(a, i) {
  const inp = (f, ph, val, extra = "") => `<input data-i="${i}" data-f="${f}" placeholder="${esc(ph)}" value="${esc(val)}" ${extra}>`;
  const sel = (f, opts, cur, rr = false) => `<select data-i="${i}" data-f="${f}" ${rr ? 'data-rr="1"' : ""}>${opts.map(([v, l]) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  switch (a.type) {
    case "hotkey": {
      const { mods, key } = parseHK(a.keys);
      return `<div class="chips">${MODS.map(m => `<button type="button" class="chip ${mods.has(m) ? "on" : ""}" data-act="mod" data-i="${i}" data-v="${m}">${m[0].toUpperCase() + m.slice(1)}</button>`).join("")}</div>
        <select data-act="key" data-i="${i}"><option value="">- key -</option>${S.meta.keys.map(k => `<option ${k === key ? "selected" : ""}>${esc(k)}</option>`).join("")}</select>
        <div class="row"><code>${esc(a.keys || "(none)")}</code><span class="sp"></span><button type="button" class="chip" data-act="rec" data-i="${i}">⏺ Record (PC keyboard)</button></div>`;
    }
    case "text": return `<textarea rows="2" data-i="${i}" data-f="text" placeholder="Text to type">${esc(a.text)}</textarea>
        <label class="chk"><input type="checkbox" data-i="${i}" data-f="enter" ${a.enter ? "checked" : ""}> Press Enter afterwards</label>`;
    case "open": return `${inp("path", "C:\\Program Files\\App\\app.exe or a folder/file", a.path)}${inp("args", "Arguments (optional)", a.args)}
        <input class="appq" data-i="${i}" placeholder="🔍 Search installed apps…"><div class="chips apps" data-i="${i}"></div>`;
    case "url": return inp("url", "https://example.com", a.url);
    case "command": return `${inp("command", "e.g. shutdown /s /t 60", a.command)}<label class="chk"><input type="checkbox" data-i="${i}" data-f="hidden" ${a.hidden !== false ? "checked" : ""}> Hide the console window</label>`;
    case "media": return sel("key", S.meta.media.map(m => [m.id, m.label]), a.key);
    case "system": return sel("op", S.meta.system.map(m => [m.id, m.label]), a.op);
    case "delay": return `${inp("ms", "ms", a.ms, 'type="number" inputmode="numeric" min="0" max="5000" step="50"')}<span class="mut">milliseconds (max 5000)</span>`;
    case "sound": return sel("id", [["", "■ Stop all sounds"], ...S.cfg.sounds.map(s => [s.id, `${s.icon} ${s.label}`])], a.id);
    case "audio": return `${sel("op", S.meta.audio.map(m => [m.id, m.label]), a.op, true)}${/volume|set_/.test(a.op) ? inp("value", /set_/.test(a.op) ? "Device name (part of it is enough)" : /set$/.test(a.op) ? "Volume 0-100" : "Step % (default 5)", a.value) : ""}`;
    case "obs": return `${sel("op", S.meta.obs.map(m => [m.id, m.label]), a.op, true)}${(OBS_NEEDS[a.op] || []).map(k => inp(k, OBS_HINT[k], a[k], `list="dl_${k}"`)).join("")}`;
    case "light": return `${inp("host", "Key Light address, e.g. 192.168.1.50", a.host)}${sel("op", [["toggle", "Toggle"], ["on", "On"], ["off", "Off"], ["set", "On with brightness/temperature"]], a.op)}
        ${a.op === "set" ? `${inp("brightness", "Brightness 1-100", a.brightness, 'type="number" min="1" max="100"')}${inp("temperature", "Temperature 143 (cool) - 344 (warm)", a.temperature, 'type="number" min="143" max="344"')}` : ""}`;
    case "http": return `${sel("method", ["GET", "POST", "PUT", "PATCH", "DELETE"].map(m => [m, m]), a.method)}${inp("url", "http://192.168.1.20/api/...", a.url)}
        <textarea rows="2" data-i="${i}" data-f="headers" placeholder="Headers, one per line:  Authorization: Bearer ...">${esc(a.headers)}</textarea>
        <textarea rows="2" data-i="${i}" data-f="body" placeholder="Body (optional, e.g. JSON)">${esc(a.body)}</textarea>`;
  }
  return "";
}
function onStepEdit(e) {
  const t = e.target, i = +t.dataset.i; if (Number.isNaN(i) || !ed) return;
  const s = ed.it.actions[i];
  if (t.dataset.act === "key") { s.keys = buildHK(parseHK(s.keys).mods, t.value); return renderSteps(); }
  if (t.classList.contains("appq")) return filterApps(i, t.value);
  const f = t.dataset.f; if (!f) return;
  s[f] = t.type === "checkbox" ? t.checked : t.value;
  if (t.dataset.rr || (s.type === "light" && f === "op")) renderSteps();
}
function onStepClick(e) {
  const t = e.target.closest("[data-act]"); if (!t || t.tagName === "SELECT" || !ed) return;
  const i = +t.dataset.i, a = ed.it.actions;
  switch (t.dataset.act) {
    case "up": [a[i - 1], a[i]] = [a[i], a[i - 1]]; break;
    case "dn": [a[i + 1], a[i]] = [a[i], a[i + 1]]; break;
    case "rm": a.splice(i, 1); break;
    case "mod": { const h = parseHK(a[i].keys); if (h.mods.has(t.dataset.v)) h.mods.delete(t.dataset.v); else h.mods.add(t.dataset.v); a[i].keys = buildHK(h.mods, h.key); break; }
    case "rec": return recordKey(i);
    case "pick": a[i].path = t.dataset.p; break;
    default: return;
  }
  renderSteps();
}
async function filterApps(i, q) {
  const box = document.querySelector(`.apps[data-i="${i}"]`); if (!box) return;
  q = q.trim().toLowerCase(); if (!q) { box.innerHTML = ""; return; }
  if (!S.apps) { try { S.apps = (await api("/api/apps")).apps; } catch { S.apps = []; } }
  box.innerHTML = S.apps.filter(a => a.name.toLowerCase().includes(q)).slice(0, 8)
    .map(a => `<button type="button" class="chip" data-act="pick" data-i="${i}" data-p="${esc(a.path)}">${esc(a.name)}</button>`).join("")
    || `<span class="mut">${S.apps.length ? "No match" : "App list unavailable - type the path instead"}</span>`;
}

/* ---------------------------------------------------------------- sheets */
function openSheet(html) { $("#panel").innerHTML = html; $("#sheet").hidden = false; S.sheet = true; $("#panel").scrollTop = 0; }
function closeSheet() {
  const p = $("#panel"); $("#sheet").hidden = true; p.innerHTML = ""; p.onclick = p.oninput = p.onchange = null; S.sheet = false; ed = null;
}
$("#panel").addEventListener("click", e => { if (e.target.closest("[data-x=close]")) closeSheet(); });

const saveUi = debounce(() => api("/api/config", "PUT", { ui: S.cfg.ui }).then(r => { S.rev = r.rev; }).catch(e => toast(e.message)), 400);
function openSettings() {
  const u = S.cfg.ui, dis = S.canEdit ? "" : "disabled";
  const slider = (k, label, min, max) => `<label>${label}: <span id="o_${k}">${u[k]}</span></label><input type="range" min="${min}" max="${max}" data-ui="${k}" value="${u[k]}" ${dis}>`;
  openSheet(`
    <div class="phead"><h2>Settings</h2><button class="ibtn" data-x="close">✕</button></div>
    ${S.canEdit ? "" : `<p class="mut">Editing from phones is turned off in the PC app.</p>`}
    <label>Theme</label><select data-ui="theme" ${dis}>${["dark", "light", "auto"].map(v => `<option ${v === u.theme ? "selected" : ""}>${v}</option>`).join("")}</select>
    <label>Columns</label><select data-ui="columns" ${dis}>${[0, 1, 2, 3, 4, 5, 6, 7, 8].map(v => `<option value="${v}" ${v === u.columns ? "selected" : ""}>${v || "Auto"}</option>`).join("")}</select>
    ${slider("button_height", "Button height (px)", 70, 200)}${slider("gap", "Spacing (px)", 4, 24)}${slider("radius", "Corner radius (px)", 0, 40)}
    <label>Accent color</label><input type="color" data-ui="accent" value="${u.accent}" ${dis}>
    <label class="chk"><input type="checkbox" data-ui="show_labels" ${u.show_labels ? "checked" : ""} ${dis}> Show labels</label>
    <label class="chk"><input type="checkbox" data-ui="haptics" ${u.haptics ? "checked" : ""} ${dis}> Vibrate on tap (Android; iOS does not allow it)</label>
    <label>Backup (buttons + sounds layout; sound/image files are not included)</label>
    <div class="row wrap"><button class="btn sec" id="exp">Export</button><button class="btn sec" id="imp" ${dis}>Import</button><button class="btn sec" id="rst" ${dis}>Reset buttons</button></div>
    <input type="file" id="file" accept=".json,application/json">
    <p class="mut">This device: ${esc(S.device)}${S.guest ? " (PIN is off)" : ""}</p>
    ${S.guest ? "" : `<button class="btn danger" id="unpair">Unpair this device</button>`}`);
  $("#panel").oninput = $("#panel").onchange = e => {
    const t = e.target, k = t.dataset.ui; if (!k) return;
    S.cfg.ui[k] = t.type === "checkbox" ? t.checked : (t.type === "range" || k === "columns") ? +t.value : t.value;
    const o = $("#o_" + k); if (o) o.textContent = t.value;
    render(); saveUi();
  };
  $("#exp").onclick = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify({ version: 2, ui: S.cfg.ui, buttons: S.cfg.buttons }, null, 2)], { type: "application/json" }));
    a.download = "solai-stream-deck.json"; a.click();
  };
  $("#imp").onclick = () => $("#file").click();
  $("#file").onchange = async e => {
    const f = e.target.files[0]; if (!f) return;
    try {
      const j = JSON.parse(await f.text());
      if (!confirm("Replace the current buttons and appearance?")) return;
      const r = await api("/api/config", "PUT", { ui: j.ui, buttons: j.buttons }); S.rev = r.rev; await load(); closeSheet(); toast("Imported");
    } catch (err) { toast(err.message); }
  };
  $("#rst").onclick = async () => {
    if (!confirm("Reset to the 4 default buttons?")) return;
    try { const r = await api("/api/reset", "POST", {}); S.rev = r.rev; await load(); closeSheet(); } catch (err) { toast(err.message); }
  };
  if (!S.guest) $("#unpair").onclick = async () => {
    try { await api("/api/logout", "POST", {}); } catch { /* already gone */ }
    ls.del("wsd_token"); S.token = ""; closeSheet(); await load();
  };
}

/* ---------------------------------------------------------------- audio tab */
const audioSend = debounce((op, v) => audioOp(op, v), 120);
async function audioOp(op, value = "") {
  try {
    const r = await api("/api/audio", "POST", { op, value: String(value) });
    if (!r.ok) return toast(r.error);
    S.audio = r.state; renderPills(); if (S.tab === "audio") paintAudio();
  } catch (e) { if (e.message !== "auth") toast(e.message); }
}
async function fetchAudio() { try { S.audioFull = await api("/api/audio"); if (S.audioFull.state) S.audio = S.audioFull.state; if (S.tab === "audio") paintAudio(); renderPills(); } catch (e) { /* offline */ } }
function renderAudio() {
  $("#view").innerHTML = `
    <div id="aWin"><div class="card"><h3>🔊 Speakers <small class="mut" id="aoN"></small></h3>
      <div class="row"><button class="chip" id="aoMute"></button><input type="range" min="0" max="100" id="aoVol"><b id="aoV"></b></div>
      <label>Route audio to</label><select id="aoSel"></select></div>
    <div class="card"><h3>🎤 Microphone <small class="mut" id="aiN"></small></h3>
      <div class="row"><button class="chip" id="aiMute"></button><input type="range" min="0" max="100" id="aiVol"><b id="aiV"></b></div>
      <label>Use microphone</label><select id="aiSel"></select></div></div>
    <p class="card mut" id="aNo" hidden>Speaker and microphone control is available on Windows only.</p>
    <div class="card"><h3>🎵 Soundboard</h3>
      <div class="row"><span class="mut">Volume</span><input type="range" min="0" max="100" id="sbVol"><b id="sbV"></b></div>
      <label>Soundboard plays through</label><select id="sbSel"></select><p class="mut" id="sbNote"></p>
      <div class="row"><button class="btn sec" id="sbStop">■ Stop all sounds</button></div></div>`;
  for (const k of ["o", "i"]) {
    $(`#a${k}Mute`).onclick = () => audioOp(`${k === "o" ? "out" : "in"}_mute_toggle`);
    $(`#a${k}Vol`).oninput = e => { S.touchAt = Date.now(); $(`#a${k}V`).textContent = e.target.value + "%"; audioSend(`${k === "o" ? "out" : "in"}_volume_set`, e.target.value); };
    $(`#a${k}Sel`).onchange = e => { audioOp(k === "o" ? "set_output" : "set_input", e.target.value); toast("Switching device…"); setTimeout(fetchAudio, 600); };
  }
  const sbSend = debounce(v => api("/api/soundboard", "PUT", { volume: v }).then(r => { S.rev = r.rev; }).catch(e => toast(e.message)), 150);
  $("#sbVol").oninput = e => { S.touchAt = Date.now(); S.cfg.soundboard.volume = +e.target.value; $("#sbV").textContent = e.target.value + "%"; sbSend(+e.target.value); };
  $("#sbSel").onchange = e => api("/api/soundboard", "PUT", { device: e.target.value }).then(r => { S.rev = r.rev; S.cfg.soundboard = r.soundboard; toast("Soundboard output changed"); }).catch(err => toast(err.message));
  $("#sbStop").onclick = () => api("/api/stop", "POST", {}).catch(e => toast(e.message));
  paintAudio();
}
function fillSelect(sel, opts, cur) {
  const sig = JSON.stringify(opts) + "|" + cur;
  if (sel.dataset.sig === sig) return;
  sel.dataset.sig = sig; sel.innerHTML = opts.map(([v, l]) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`).join("");
}
function paintAudio() {
  if (S.tab !== "audio" || !$("#aoVol")) return;
  const f = S.audioFull || {}, a = S.audio || f.state, idle = Date.now() - S.touchAt > 1500;
  $("#aWin").hidden = !S.audioOk; $("#aNo").hidden = S.audioOk;
  for (const k of ["o", "i"]) {
    const st = a?.[k], list = f[k === "o" ? "outputs" : "inputs"] || [];
    $(`#a${k}N`).textContent = st ? "· " + st.n : "· not available";
    $(`#a${k}Mute`).textContent = st?.m ? (k === "o" ? "🔇 Unmute" : "🎤 Unmute") : (k === "o" ? "🔊 Mute" : "🎤 Mute");
    $(`#a${k}Mute`).classList.toggle("on", !!st?.m);
    if (idle && st) { $(`#a${k}Vol`).value = st.v; $(`#a${k}V`).textContent = st.v + "%"; }
    fillSelect($(`#a${k}Sel`), list.map(d => [d.name, d.name]), (list.find(d => d.default) || {}).name);
  }
  const sb = S.cfg.soundboard, devs = S.sb?.devices || [];
  if (idle) { $("#sbVol").value = sb.volume; $("#sbV").textContent = sb.volume + "%"; }
  fillSelect($("#sbSel"), [["", "System default output"], ...devs.map(n => [n, n])], sb.device);
  $("#sbNote").textContent = S.sb?.backend === "miniaudio" ? "Tip: pick a virtual audio cable here to send sounds into OBS or voice chat." : `Basic playback (${S.sb?.backend || "unknown"}): install the 'miniaudio' package for MP3/OGG, volume, mixing and routing.`;
}

/* ---------------------------------------------------------------- OBS tab */
async function fetchObs() { try { S.obsFull = await api("/api/obs"); if (S.tab === "obs") renderObs(false); } catch (e) { /* offline */ } }
async function obsOp(body) {
  try { const r = await api("/api/obs", "POST", body); if (!r.ok) toast(r.error); setTimeout(fetchObs, 350); } catch (e) { if (e.message !== "auth") toast(e.message); }
}
function mini(icon, label, { on = false, color = "#2b3140", fn } = {}) {
  const b = document.createElement("button"); b.className = "key small" + (on ? " on" : ""); b.style.setProperty("--c", color); b.style.setProperty("--ink", ink(color));
  b.innerHTML = `<span class="ic">${icon}</span><span class="lb">${esc(label)}</span>`; b.onclick = fn; return b;
}
function section(title, ...kids) {
  const c = document.createElement("div"); c.className = "card"; c.innerHTML = `<h3>${title}</h3>`;
  const g = document.createElement("div"); g.className = "grid"; g.style.cssText = "padding:6px 0 4px;--cols:" + (window.innerWidth >= 700 ? 4 : 2); g.append(...kids); c.append(g); return c;
}
function renderObs(force) {
  if (S.tab !== "obs") return;
  const o = S.obsFull, sig = JSON.stringify(o);
  if (!force && sig === S.obsSig && $("#view").dataset.t === "obs") return;
  S.obsSig = sig; const v = $("#view"); v.dataset.t = "obs"; v.replaceChildren();
  if (!o || !o.enabled) { v.innerHTML = `<div class="card"><h3>OBS control is off</h3><p class="mut">In OBS open <b>Tools → WebSocket Server Settings</b>, enable the server and note the port/password. Then in the PC app open the <b>OBS</b> tab, tick <b>Enable</b> and enter them.</p></div>`; return; }
  if (!o.connected) { v.innerHTML = `<div class="card"><h3>Connecting to OBS…</h3><p class="mut">${esc(o.error || "Waiting for OBS. Is it running with the WebSocket server enabled?")}</p></div>`; return; }
  v.append(section(`Output <small class="mut">OBS ${esc(o.version || "")}${o.recording ? " · REC " + o.rec_time : ""}${o.streaming ? " · LIVE " + o.live_time : ""}</small>`,
    mini("●", o.recording ? "Stop rec" : "Record", { on: o.recording, color: "#dc2626", fn: () => obsOp({ op: "record_toggle" }) }),
    mini("⏸", o.paused ? "Resume" : "Pause rec", { on: o.paused, color: "#f59e0b", fn: () => obsOp({ op: "record_pause" }) }),
    mini("📡", o.streaming ? "Stop live" : "Go live", { on: o.streaming, color: "#7c3aed", fn: () => { if (!o.streaming || confirm("Stop streaming?")) obsOp({ op: "stream_toggle" }); } }),
    ...(o.has_vcam ? [mini("📷", "Virtual cam", { on: o.virtualcam, color: "#0ea5e9", fn: () => obsOp({ op: "virtualcam_toggle" }) })] : []),
    ...(o.has_replay ? [mini("⏪", "Save replay", { color: "#10b981", fn: () => obsOp({ op: "replay_save" }) })] : [])));
  v.append(section("Scenes", ...o.scenes.map(n => mini("🎬", n, { on: n === o.current, color: "#3b82f6", fn: () => obsOp({ op: "scene", scene: n }) }))));
  if (o.items.length) v.append(section(`Sources / cameras in “${esc(o.current)}”`, ...o.items.map(i => mini(i.enabled ? "👁" : "🚫", i.name, { on: i.enabled, color: "#14b8a6", fn: () => obsOp({ op: "source_toggle", scene: o.current, source: i.name }) }))));
  if (o.inputs.length) v.append(section("Audio inputs", ...o.inputs.map(i => mini(i.muted ? "🔇" : "🎤", i.name, { on: !i.muted, color: i.muted ? "#64748b" : "#10b981", fn: () => obsOp({ op: "mute_toggle", input: i.name }) }))));
  v.insertAdjacentHTML("beforeend", `<p class="mut" style="padding:0 16px">Lights: add an <b>Elgato light</b> or <b>HTTP request</b> action to any Deck button.</p>`);
}

/* ---------------------------------------------------------------- boot */
$("#btnEdit").onclick = () => { S.edit = !S.edit; render(); };
$("#btnSet").onclick = openSettings;
$$("#tabs button").forEach(b => { b.onclick = () => setTab(b.dataset.tab); });
$("#pMic").onclick = () => audioOp("in_mute_toggle");
$("#pOut").onclick = () => audioOp("out_mute_toggle");
$("#pStop").onclick = () => api("/api/stop", "POST", {}).then(() => toast("Stopped")).catch(e => toast(e.message));
$("#pairBtn").onclick = async () => { try { await pair($("#pin").value.trim()); $("#authErr").textContent = ""; await load(); } catch (e) { $("#authErr").textContent = e.message; } };
$("#pin").addEventListener("keydown", e => { if (e.key === "Enter") $("#pairBtn").click(); });
document.addEventListener("gesturestart", e => e.preventDefault()); // block pinch-zoom on iOS
window.addEventListener("resize", debounce(() => { if (S.cfg && !S.sheet && (S.tab === "deck" || S.tab === "sounds")) render(); }, 250));

let tick = 0;
async function poll() {
  if (document.hidden || $("#app").hidden) return;
  tick++;
  try {
    const r = await api("/api/rev"); setOnline(true);
    S.audio = r.audio; S.obs = r.obs; S.steps = r.steps || {}; S.running = r.running;
    if (S.canEdit !== r.edit) { S.canEdit = r.edit; render(); } else renderPills();
    if (S.tab === "audio") paintAudio();
    if (r.rev !== S.rev && !S.sheet) await load();
    else if (S.tab === "audio" && !S.sheet && tick % 3 === 0) await fetchAudio();
    else if (S.tab === "obs" && !S.sheet) await fetchObs();
  } catch (e) { if (e.message !== "auth") setOnline(false); }
}
async function boot() {
  const m = location.hash.match(/pin=(\d+)/);
  if (m) history.replaceState(null, "", location.pathname); // keep the PIN out of history / bookmarks
  const tryPair = async () => { try { await pair(m[1]); return await load(); } catch (e) { $("#authErr").textContent = e.message; return false; } };
  if (m && !S.token) await tryPair();       // first visit via the QR code: pair before loading (no 401 round trip)
  else if (!(await load()) && m) await tryPair(); // stale/revoked token but a fresh PIN in the link
  else if (!m) await load();
  if (S.tab === "audio") fetchAudio(); if (S.tab === "obs") fetchObs();
  poll();
  setInterval(poll, 1500);
  document.addEventListener("visibilitychange", poll);
}
boot();
