"use strict";

const $ = (id) => document.getElementById(id);
const NAMES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
const noteName = (n) => NAMES[n % 12] + (Math.floor(n / 12) - 1);
const clock = (ms) => {
  const s = Math.floor(ms / 1000);
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
};

const PIANO_LOW = 36, PIANO_HIGH = 96;      // C2..C7
let state = null;
let songs = [];
let draftPins = null;                       // pin list being edited, or null
let toastTimer = 0;
let patchInfo = null;                       // presets, modes and chords
const touched = {};                         // slider key -> time last moved here
let presetsKey = null, controlsKey = null;  // what the chips and the control list show

// ---- talking to the app -------------------------------------------------

async function post(path, body) {
  try {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) { toast(data.error || "That did not work."); return null; }
    return data;
  } catch (e) {
    toast("Buzzer Studio is not running.");
    return null;
  }
}

function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 5000);
}

async function loadSongs() {
  try {
    const res = await fetch("/api/songs");
    const data = await res.json();
    songs = data.songs;
    const err = $("songs-error");
    err.hidden = !data.error;
    err.textContent = data.error ? "The songs folder could not be read: " + data.error : "";
  } catch (e) { songs = []; }
  renderSongs();
}

function listen() {
  const source = new EventSource("/events");
  source.onmessage = (e) => { render(JSON.parse(e.data)); };
  source.onerror = () => {
    setPill($("board-pill"), "bad", "App not running", "");
    setPill($("kb-pill"), "", "Keyboard", "");
  };
}

// ---- drawing ------------------------------------------------------------

function setPill(el, cls, text, title) {
  el.className = "pill" + (cls ? " " + cls : "");
  el.lastElementChild.textContent = text;
  el.title = title || "";
}

const BOARD_TEXT = {
  connected: (b) => ["ok", "Board · " + b.port + " · " + b.buzzers + " buzzers"],
  not_found: () => ["bad", "Board not found"],
  busy: (b) => ["warn", b.port + " in use by another program"],
  released: () => ["warn", "Board released"],
  no_synth: () => ["warn", "Synth not on the board"],
  old_synth: () => ["warn", "Synth out of date"],
  error: () => ["bad", "Board error"],
};

function buildPiano() {
  const piano = $("piano");
  const whites = [];
  for (let n = PIANO_LOW; n <= PIANO_HIGH; n++) {
    if (![1, 3, 6, 8, 10].includes(n % 12)) whites.push(n);
  }
  for (const n of whites) {
    const key = document.createElement("div");
    key.className = "key-w" + (n % 12 === 0 ? " c" : "");
    key.dataset.note = n;
    if (n % 12 === 0) key.dataset.label = noteName(n);
    piano.appendChild(key);
  }
  for (let n = PIANO_LOW; n <= PIANO_HIGH; n++) {
    if (![1, 3, 6, 8, 10].includes(n % 12)) continue;
    const key = document.createElement("div");
    key.className = "key-b";
    key.dataset.note = n;
    key.style.left = (whites.indexOf(n + 1) / whites.length * 100) + "%";
    piano.appendChild(key);
  }
}

function render(s) {
  const first = state === null;
  const pinsChanged = first || s.pins.join() !== state.pins.join();
  state = s;

  // Status
  const [cls, text] = (BOARD_TEXT[s.board.state] || BOARD_TEXT.error)(s.board);
  setPill($("board-pill"), cls, text, s.board.detail);
  if (s.keyboard.state === "connected") setPill($("kb-pill"), "ok", s.keyboard.name, "");
  else setPill($("kb-pill"), "bad", "Keyboard not found", "Looking for a MIDI input named “" + s.keyboard.wanted + "”");

  // Banner: what to do about the board
  const banner = $("banner");
  const upload = "python tools\\upload_firmware.py";
  const messages = {
    no_synth: ["The synth program is not on the board. In the Buzzer Studio folder run ", upload, ", then press Reconnect in Settings."],
    old_synth: ["The synth program on the board is out of date. In the Buzzer Studio folder run ", upload, ", then press Reconnect in Settings."],
    busy: ["Another program is using the board's port. Buzzer Studio connects once the port has been free for a few seconds."],
    released: ["The board's port is released for other tools. Press Reconnect in Settings to use it here."],
    error: ["The board did not start: " + s.board.detail],
  }[s.board.state];
  banner.hidden = !messages;
  if (messages) {
    banner.textContent = "";
    messages.forEach((part, i) => {
      if (i === 1) { const c = document.createElement("code"); c.textContent = part; banner.appendChild(c); }
      else banner.appendChild(document.createTextNode(part));
    });
  }

  // Mode
  const songsMode = s.mode === "songs";
  $("mode-free").setAttribute("aria-selected", String(!songsMode));
  $("mode-songs").setAttribute("aria-selected", String(songsMode));
  $("free").hidden = songsMode;
  $("songs").hidden = !songsMode;

  // Free play
  $("free-hint").textContent = s.free_hint;
  const held = new Set(s.held);
  for (const key of $("piano").children) key.classList.toggle("on", held.has(+key.dataset.note));
  $("held-names").textContent = s.held.length ? s.held.map(noteName).join("  ") : "—";
  const bend = s.bend / 8192;
  const fill = $("bend-fill");
  fill.style.width = Math.abs(bend) * 50 + "%";
  fill.style.left = bend < 0 ? (50 + bend * 50) + "%" : "50%";
  $("pedal-led").classList.toggle("on", s.pedal);

  // Now playing
  const song = s.song;
  const connected = s.board.state === "connected";
  const pp = $("play-pause");
  pp.classList.toggle("playing", song.status === "playing");
  pp.setAttribute("aria-label", song.status === "playing" ? "Pause" : "Play");
  pp.disabled = !connected || !song.name;
  $("stop").disabled = song.status === "stopped";
  $("now-title").textContent = song.name ? song.title : "No song selected";
  $("progress-fill").style.width = song.length_ms ? (song.pos_ms / song.length_ms * 100) + "%" : "0";
  $("now-pos").textContent = clock(song.pos_ms);
  $("now-len").textContent = clock(song.length_ms);

  // Buzzer tiles: the note on each buzzer, in whichever view is showing
  for (const tiles of [$("tiles"), $("free-tiles")]) {
    if (tiles.children.length !== s.pins.length || pinsChanged) {
      tiles.textContent = "";
      for (const pin of s.pins) {
        const tile = document.createElement("div");
        tile.className = "tile";
        tile.appendChild(document.createElement("b"));
        const label = document.createElement("span");
        label.textContent = "GPIO " + pin;
        tile.appendChild(label);
        tiles.appendChild(tile);
      }
    }
    s.voices.forEach((note, i) => {
      const tile = tiles.children[i];
      if (!tile) return;
      tile.classList.toggle("on", note !== null);
      tile.firstElementChild.textContent = note === null ? "·" : noteName(note);
    });
  }
  renderPresets(s.own_presets);
  renderPatch(s.patch);
  renderControls(s);
  $("delete-preset").hidden = !s.own_presets.includes(s.patch.name);

  // Song list highlights and enabled state
  for (const row of $("song-list").children) {
    row.classList.toggle("current", row.dataset.name === song.name && song.status !== "stopped");
    const btn = row.querySelector(".play");
    if (btn && !row.classList.contains("broken")) btn.disabled = !connected;
  }

  if (pinsChanged) { loadSongs(); if (draftPins === null) renderPins(); }
  renderSettingsText();
}

function renderSongs() {
  const list = $("song-list");
  list.textContent = "";
  for (const song of songs) {
    const row = document.createElement("li");
    row.className = "song" + (song.error ? " broken" : "");
    row.dataset.name = song.name;

    const btn = document.createElement("button");
    btn.className = "play";
    btn.setAttribute("aria-label", "Play " + song.title);
    btn.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg>';
    btn.disabled = !!song.error || !state || state.board.state !== "connected";
    btn.onclick = () => post("/api/song", { action: "play", name: song.name });
    row.appendChild(btn);

    const text = document.createElement("div");
    const title = document.createElement("div");
    title.className = "title";
    title.textContent = song.title;
    text.appendChild(title);
    const sub = document.createElement("div");
    if (song.error) { sub.className = "sub bad"; sub.textContent = "Cannot be played: " + song.error; }
    else if (song.warnings.length) { sub.className = "sub warn"; sub.textContent = song.warnings.join(" · "); }
    else { sub.className = "sub"; sub.textContent = song.name + ".json"; }
    text.appendChild(sub);
    row.appendChild(text);

    const meta = document.createElement("div");
    meta.className = "meta";
    if (!song.error) {
      meta.textContent = clock(song.length_ms) + "  ·  " + song.voices +
        (song.voices === 1 ? " voice" : " voices") + "  ·  " + song.tempo + " bpm";
    }
    row.appendChild(meta);
    list.appendChild(row);
  }
  if (!songs.length) {
    const empty = document.createElement("li");
    empty.className = "help";
    empty.textContent = "No songs found.";
    list.appendChild(empty);
  }
  if (state) render(state);
}

// ---- sound --------------------------------------------------------------

const UNITS = {
  width: (v) => v + " %", velocity: (v) => v + " %", attack_width: (v) => v + " %",
  attack_ms: (v) => v ? v + " ms" : "off", lfo_depth: (v) => v ? "± " + v + " %" : "off",
  lfo_rate: (v) => Number(v).toFixed(1) + " Hz", lfo_delay: (v) => v + " ms",
  unison: (v) => v, detune: (v) => v + " ct",
};
const MODE_NAMES = { poly: "Poly", mono: "Mono", unison: "Unison", duo: "Duo", chord: "Chord" };

async function loadPatches() {
  try {
    patchInfo = await (await fetch("/api/patches")).json();
  } catch (e) { return; }
  const modes = $("modes");
  for (const m of patchInfo.modes) {
    const b = document.createElement("button");
    b.textContent = MODE_NAMES[m] || m;
    b.dataset.mode = m;
    b.onclick = () => post("/api/patch", { values: { mode: m } });
    modes.appendChild(b);
  }
  const chord = $("p-chord");
  for (const c of patchInfo.chords) {
    const o = document.createElement("option");
    o.value = c;
    o.textContent = c[0].toUpperCase() + c.slice(1);
    chord.appendChild(o);
  }
  if (state) render(state);
}

function renderPresets(own) {
  if (!patchInfo || presetsKey === own.join("\n")) return;
  presetsKey = own.join("\n");
  const presets = $("presets");
  presets.textContent = "";
  const names = patchInfo.presets.map((p) => p.name);
  for (const name of names.concat(own)) {
    const b = document.createElement("button");
    b.textContent = name;
    if (!names.includes(name)) { b.className = "own"; b.title = "One of your presets"; }
    b.onclick = () => post("/api/patch", { preset: name });
    presets.appendChild(b);
  }
}

// ---- knobs and pads -----------------------------------------------------

const KNOB_NAMES = {
  width: "Width", velocity: "Touch", attack_width: "Attack start width", attack_ms: "Attack time",
  lfo_depth: "LFO depth", lfo_rate: "LFO rate", lfo_delay: "LFO delay", detune: "Detune",
};

function triggerText(trigger) {
  if (!trigger) return "—";
  const [kind, channel, number] = trigger.split(":");
  const what = kind === "cc" ? "CC " + number
    : kind === "pc" ? "Program " + number
    : "Note " + number + " (" + noteName(+number) + ")";
  return what + " · ch " + channel;
}

function renderControls(s) {
  const c = s.controls;
  const last = c.last.split("=");
  $("last-control").textContent = c.last ? "Last received: " + triggerText(last[0]) + " = " + last[1] : "Nothing received yet.";
  if (document.activeElement !== $("knob-mode")) $("knob-mode").value = c.knob_mode;
  const key = JSON.stringify([c.map, c.learning, s.own_presets]);
  if (!patchInfo || key === controlsKey) return;
  controlsKey = key;
  const list = $("control-list");
  list.textContent = "";
  const group = (title, rows) => {
    const h = document.createElement("h4");
    h.textContent = title;
    const box = document.createElement("div");
    for (const [target, name, knob] of rows) {
      const learning = c.learning === target;
      const row = document.createElement("div");
      row.className = "control" + (learning ? " learning" : "");
      const label = document.createElement("span");
      label.textContent = name;
      const trig = document.createElement("span");
      trig.className = "trig";
      trig.textContent = learning ? (knob ? "turn a knob…" : "press a pad…") : triggerText(c.map[target]);
      const learn = document.createElement("button");
      learn.textContent = learning ? "Cancel" : "Learn";
      learn.onclick = () => post("/api/controls", { learn: learning ? "" : target });
      const x = document.createElement("button");
      x.className = "x"; x.textContent = "✕"; x.setAttribute("aria-label", "Remove the control for " + name);
      x.disabled = !c.map[target];
      x.onclick = () => post("/api/controls", { clear: target });
      row.append(label, trig, learn, x);
      box.appendChild(row);
    }
    list.append(h, box);
  };
  group("Knobs", patchInfo.knobs.map((k) => [k, KNOB_NAMES[k] || k, true]));
  group("Presets", patchInfo.presets.map((p) => p.name).concat(s.own_presets).map((n) => ["preset:" + n, n]));
  group("Voice modes", patchInfo.modes.map((m) => ["mode:" + m, MODE_NAMES[m] || m]));
}

$("knob-mode").onchange = (e) => post("/api/controls", { knob_mode: e.target.value });
$("reset-controls").onclick = () => post("/api/controls", { reset: true });
$("save-preset").onsubmit = async (e) => {
  e.preventDefault();
  const name = $("preset-name").value.trim();
  if (!name) { toast("Type a name for the preset first."); return; }
  if (await post("/api/preset", { action: "save", name })) $("preset-name").value = "";
};
$("delete-preset").onclick = () => { if (state) post("/api/preset", { action: "delete", name: state.patch.name }); };

// Sliders send their value while they move, at most 20 times a second
let pending = null, sending = false;
async function sendPatch() {
  if (sending || !pending) return;
  sending = true;
  const values = pending;
  pending = null;
  await post("/api/patch", { values });
  setTimeout(() => { sending = false; sendPatch(); }, 50);
}
for (const input of document.querySelectorAll(".slider input[type=range]")) {
  input.oninput = () => {
    const key = input.dataset.key;
    touched[key] = Date.now();
    input.nextElementSibling.textContent = UNITS[key](input.value);
    pending = Object.assign(pending || {}, { [key]: Number(input.value) });
    if (state) drawWave(Object.assign({}, state.patch, pending));
    sendPatch();
  };
}
$("p-chord").onchange = (e) => post("/api/patch", { values: { chord: e.target.value } });
$("p-legato").onchange = (e) => post("/api/patch", { values: { legato: e.target.checked } });

function drawWave(p) {
  // Three periods of the pulse at its resting width, with the range the
  // LFO sweeps shown as a fainter second edge
  const W = 240, H = 56, top = 12, bottom = 44, period = W / 3;
  const edge = (width) => {
    let d = "";
    for (let k = 0; k < 3; k++) {
      const x = k * period, on = period * width / 100;
      d += "M" + x + " " + bottom + "V" + top + "H" + (x + on) + "V" + bottom + "H" + (x + period);
    }
    return d;
  };
  let d = edge(p.width);
  if (p.lfo_depth) {
    const low = Math.max(p.width - p.lfo_depth, 0.5);
    for (let k = 0; k < 3; k++) d += "M" + (k * period + period * low / 100) + " " + (top + 6) + "V" + bottom;
  }
  $("wave-path").setAttribute("d", d);
}

function renderPatch(p) {
  if (!p) return;
  $("patch-name").textContent = p.name;
  for (const b of $("presets").children) b.setAttribute("aria-pressed", String(b.textContent === p.name));
  for (const b of $("modes").children) b.setAttribute("aria-pressed", String(b.dataset.mode === p.mode));
  for (const input of document.querySelectorAll(".slider input[type=range]")) {
    const key = input.dataset.key;
    // Leave a slider alone while it is being moved here
    if (Date.now() - (touched[key] || 0) < 600) continue;
    input.value = p[key];
    input.nextElementSibling.textContent = UNITS[key](p[key]);
  }
  $("p-attack_width").closest(".slider").classList.toggle("off", !p.attack_ms);
  $("p-lfo_rate").closest(".slider").classList.toggle("off", !p.lfo_depth);
  $("p-lfo_delay").closest(".slider").classList.toggle("off", !p.lfo_depth);
  $("row-unison").hidden = p.mode !== "unison";
  $("row-detune").hidden = !(p.mode === "unison" || p.mode === "duo");
  $("row-chord").hidden = p.mode !== "chord";
  $("row-legato").hidden = !(p.mode === "mono" || p.mode === "unison");
  $("p-unison").max = state ? Math.max(2, state.pins.length) : 8;
  if (document.activeElement !== $("p-chord")) $("p-chord").value = p.chord;
  $("p-legato").checked = p.legato;
  $("mode-hint").textContent = state ? state.free_hint : "";
  if (!pending) drawWave(p);
}

// ---- settings -----------------------------------------------------------

function currentPins() { return draftPins !== null ? draftPins : (state ? state.pins.slice() : []); }

function renderPins() {
  const pins = currentPins();
  const list = $("pin-list");
  list.textContent = "";
  pins.forEach((pin, i) => {
    const li = document.createElement("li");
    const n = document.createElement("span"); n.className = "n"; n.textContent = i + 1;
    const g = document.createElement("span"); g.className = "gpio"; g.textContent = "GPIO " + pin;
    const test = document.createElement("button");
    test.textContent = "Test";
    test.disabled = !state || !state.pins.includes(pin) || state.board.state !== "connected";
    test.title = test.disabled ? "Apply the list and connect the board first" : "Short beep on this buzzer";
    test.onclick = () => post("/api/test-pin", { pin });
    const x = document.createElement("button");
    x.className = "x"; x.textContent = "✕"; x.setAttribute("aria-label", "Remove GPIO " + pin);
    x.onclick = () => { draftPins = pins.filter((p) => p !== pin); renderPins(); };
    li.append(n, g, test, x);
    list.appendChild(li);
  });
  const changed = draftPins !== null && state && draftPins.join() !== state.pins.join();
  $("apply-pins").disabled = !changed;
}

function pinMessage(text, bad) {
  const el = $("pin-message");
  el.hidden = !text;
  el.textContent = text || "";
  el.className = "notice" + (bad ? " bad" : "");
}

function renderSettingsText() {
  if (!state) return;
  const b = state.board;
  const text = {
    connected: "Connected on " + b.port + " with " + b.buzzers + " buzzers.",
    not_found: "No board found. Plug it in and it connects by itself.",
    busy: b.port + " is in use by another program.",
    released: "Released. Other tools can use the port.",
    no_synth: "Found on " + b.port + ", but the synth program is not on it.",
    old_synth: "Found on " + b.port + ", but its synth program is out of date.",
    error: b.detail,
  }[b.state] || "";
  $("board-text").textContent = text;
  $("release").disabled = b.state === "released";
  $("kb-text").textContent = state.keyboard.state === "connected"
    ? "Connected: " + state.keyboard.name + "."
    : "No MIDI input named “" + state.keyboard.wanted + "” found. Plug it in and it connects by itself.";
}

function openSettings(open) {
  $("drawer").hidden = !open;
  $("scrim").hidden = !open;
  if (open) { draftPins = null; pinMessage(""); renderPins(); }
}

// ---- wiring -------------------------------------------------------------

$("mode-free").onclick = () => post("/api/mode", { mode: "free" });
$("mode-songs").onclick = () => { post("/api/mode", { mode: "songs" }); loadSongs(); };
$("reload-songs").onclick = loadSongs;
$("play-pause").onclick = () => {
  if (!state) return;
  const st = state.song.status;
  if (st === "playing") post("/api/song", { action: "pause" });
  else if (st === "paused") post("/api/song", { action: "resume" });
  else post("/api/song", { action: "play", name: state.song.name });
};
$("stop").onclick = () => post("/api/song", { action: "stop" });

$("open-settings").onclick = () => openSettings(true);
$("close-settings").onclick = () => openSettings(false);
$("scrim").onclick = () => openSettings(false);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") openSettings(false); });

$("add-pin").onsubmit = (e) => {
  e.preventDefault();
  const value = $("new-pin").value.trim();
  if (value === "") return;
  const pin = Number(value);
  const pins = currentPins();
  if (!Number.isInteger(pin)) { pinMessage("Enter a GPIO number.", true); return; }
  if (pins.includes(pin)) { pinMessage("GPIO " + pin + " is already in the list.", true); return; }
  draftPins = pins.concat([pin]);
  $("new-pin").value = "";
  pinMessage("");
  renderPins();
};
$("default-pins").onclick = () => { if (state) { draftPins = state.default_pins.slice(); pinMessage(""); renderPins(); } };
$("apply-pins").onclick = async () => {
  const res = await fetch("/api/settings", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pins: draftPins }),
  }).catch(() => null);
  if (!res) { pinMessage("Buzzer Studio is not running.", true); return; }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) { pinMessage(data.error || "The pins were not accepted.", true); return; }
  draftPins = null;
  pinMessage((data.warnings || []).length ? "Applied. " + data.warnings.join(" ") : "Applied.");
  renderPins();
};
$("release").onclick = () => post("/api/board", { action: "release" });
$("reconnect").onclick = () => post("/api/board", { action: "reconnect" });
$("quit").onclick = async () => {
  await post("/api/quit");
  document.body.innerHTML = '<p style="padding:40px;color:#8b939f">Buzzer Studio has stopped.</p>';
};

buildPiano();
loadPatches();
listen();
loadSongs();
