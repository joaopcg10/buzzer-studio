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
  $("free-count").textContent = s.board.buzzers;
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

  // Buzzer tiles
  const tiles = $("tiles");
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
listen();
loadSongs();
