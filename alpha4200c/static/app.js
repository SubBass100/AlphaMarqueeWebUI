import { LedMatrix, stateToProgram } from "./preview.js";

const $ = (id) => document.getElementById(id);
const api = async (method, path, body) => {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    const msg = Array.isArray(d) ? d.map((e) => `${e.loc?.slice(1).join(".") || ""} ${e.msg}`).join("; ") : d;
    throw new Error(msg || `${res.status} ${res.statusText}`);
  }
  return data;
};

let toastTimer;
function toast(msg, err = false) {
  const t = $("toast");
  t.textContent = msg;
  t.className = "toast show" + (err ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = "toast"), err ? 5000 : 2200);
}

let cat, matrix, lastStatus = null, playlist = [], editingPreset = null;
let previewSource = "editor", lastSignJson = "", lastEditorFrame = "";

// ------------------------------------------------------------------ setup
async function init() {
  cat = await api("GET", "/api/catalog");
  fillSelect($("color"), cat.colors, "(default)");
  fillSelect($("color2"), cat.colors, "(same as line 1)");
  fillSelect($("font"), cat.fonts, "(sign default)");
  fillSelect($("mode"), cat.modes);
  fillSelect($("special"), cat.specials);
  fillSelect($("a-color"), cat.colors);
  fillSelect($("a-mode"), cat.modes.filter((m) => m.name !== "special"));
  $("mode").value = "hold";
  $("a-color").value = "red";
  $("a-mode").value = "flash";

  const tagBox = $("tags");
  for (const tag of ["{red}", "{green}", "{amber}", "{yellow}", "{orange}", "{rainbow}", "{mix}",
                     "{5high}", "{7high}", "{10high}", "{full}", "{wide}", "{/wide}", "{flash}", "{/flash}", "{time}"]) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = tag;
    b.addEventListener("mousedown", (e) => e.preventDefault()); // keep textarea focus
    b.onclick = () => insertTag(tag);
    tagBox.append(b);
  }

  matrix = new LedMatrix($("led"), cat);
  bind();
  await refreshStatus();
  updateEditorPreview();
  setInterval(refreshStatus, 2000);
  setInterval(() => $("packets-details").open && refreshPackets(), 2000);
}

function fillSelect(sel, items, emptyLabel) {
  sel.innerHTML = "";
  if (emptyLabel) sel.append(new Option(emptyLabel, ""));
  for (const it of items) sel.append(new Option(it.label, it.name));
}

let lastFocused = null;
function insertTag(tag) {
  const ta = lastFocused || $("text1");
  const { selectionStart: s, selectionEnd: e, value } = ta;
  ta.value = value.slice(0, s) + tag + value.slice(e);
  ta.selectionStart = ta.selectionEnd = s + tag.length;
  ta.focus();
  onEdit();
}

// ------------------------------------------------------------------ form
const layout = () => document.querySelector("input[name=layout]:checked").value;

function formRequest(live = false) {
  const r = {
    text: $("text1").value,
    color: $("color").value || null,
    font: $("font").value || null,
    mode: $("mode").value || "hold",
    layout: layout(),
    live,
  };
  if (r.layout === "double") {
    r.text2 = $("text2").value;
    r.color2 = $("color2").value || null;
  }
  if (r.mode === "special") r.special = $("special").value;
  return r;
}

function loadRequest(req) {
  const pages = req.pages;
  if (pages?.length) {
    playlist = pages.map((p) => ({ ...p }));
    renderPlaylist();
    const p = pages[0];
    req = { text: p.text, color: p.color, font: p.font, mode: p.mode, special: p.special, layout: "single" };
  }
  const lay = req.layout || (req.text2 != null ? "double" : "single");
  document.querySelector(`input[name=layout][value=${lay}]`).checked = true;
  $("text1").value = req.text ?? "";
  $("text2").value = req.text2 ?? "";
  $("color").value = req.color ?? "";
  $("color2").value = req.color2 ?? "";
  $("font").value = req.font ?? "";
  $("mode").value = req.mode ?? "hold";
  if (req.special) $("special").value = req.special;
  syncFormVisibility();
  updateEditorPreview();
}

// Mirror of DisplayManager._text_state / _live_state for the editor preview.
function requestToState(req) {
  if (req.pages) return { kind: "text", pages: req.pages };
  if (req.live) {
    const strip = (s) => (s || "").replace(/\{\{|\{[A-Za-z0-9_/]+(?::[A-Za-z0-9_]+)?\}/g, (m) => (m === "{{" ? "{" : ""));
    return {
      kind: "live", layout: req.layout, lines: [strip(req.text), strip(req.text2)],
      color: req.color, color2: req.color2, font: req.font, mode: req.mode,
    };
  }
  const base = { font: req.font, mode: req.mode, special: req.special };
  if (req.layout === "double")
    return { kind: "text", pages: [
      { ...base, text: req.text, color: req.color, position: "top" },
      { ...base, text: req.text2, color: req.color2 || req.color, position: "bottom" },
    ] };
  return { kind: "text", pages: [{ ...base, text: req.text, color: req.color, position: "middle" }] };
}

const defaults = () => ({ color: lastStatus?.limits.default_color, font: lastStatus?.limits.default_font });

function updateEditorPreview() {
  if (previewSource !== "editor") return;
  const req = formRequest($("autolive").checked);
  const state = requestToState(req);
  // Same frame + only text changed -> keep animation clock (like a STRING update).
  const frame = JSON.stringify({ ...state, lines: undefined, pages: state.pages?.map((p) => ({ ...p, text: undefined })) });
  matrix.setProgram(stateToProgram(state, cat, defaults()), { keepTime: frame === lastEditorFrame });
  lastEditorFrame = frame;
  $("pv-caption").textContent = "Editor preview (approximate). Fonts and effects differ slightly on the real sign.";
}

function updateSignPreview(force = false) {
  if (previewSource !== "sign" || !lastStatus) return;
  const showing = lastStatus.display.showing;
  const json = JSON.stringify(showing);
  if (!force && json === lastSignJson) return;
  const sameFrame = lastSignJson && showing.kind === "live" &&
    JSON.stringify({ ...JSON.parse(lastSignJson), lines: 0 }) === JSON.stringify({ ...showing, lines: 0 });
  lastSignJson = json;
  matrix.setProgram(stateToProgram(showing, cat, defaults()), { keepTime: sameFrame });
  const d = lastStatus.display;
  $("pv-caption").textContent = `On sign: ${d.alert ? "ALERT" : showing.kind} · source ${d.alert ? d.alert.source : d.source}`;
}

function syncFormVisibility() {
  const dbl = layout() === "double";
  document.querySelectorAll(".line2").forEach((el) => el.classList.toggle("hidden", !dbl));
  $("special-wrap").classList.toggle("hidden", $("mode").value !== "special");
}

let liveTimer;
function onEdit() {
  syncFormVisibility();
  updateEditorPreview();
  if ($("autolive").checked) {
    clearTimeout(liveTimer);
    liveTimer = setTimeout(() => send(formRequest(true), null, true), 350);
  }
}

// ------------------------------------------------------------------ actions
async function withBusy(btn, fn) {
  if (btn) btn.disabled = true;
  try { return await fn(); }
  catch (e) { toast(e.message, true); }
  finally { if (btn) btn.disabled = false; }
}

async function send(req, btn, quiet = false) {
  return withBusy(btn, async () => {
    const r = await api("POST", "/api/display", req);
    applyDisplay(r.display);
    if (!quiet) toast(r.deferred ? "Saved. It will show when the alert ends." : `Sent (${r.packets} packet${r.packets === 1 ? "" : "s"} → ${r.target})`);
  });
}

function applyDisplay(display) {
  if (lastStatus) { lastStatus.display = display; renderStatus(); }
}

function bind() {
  for (const id of ["text1", "text2"]) {
    $(id).addEventListener("focus", (e) => (lastFocused = e.target));
    $(id).addEventListener("input", onEdit);
  }
  for (const id of ["color", "color2", "font", "mode", "special"]) $(id).addEventListener("change", onEdit);
  document.querySelectorAll("input[name=layout]").forEach((r) => r.addEventListener("change", onEdit));
  $("autolive").addEventListener("change", onEdit);
  document.querySelectorAll("input[name=pvsrc]").forEach((r) =>
    r.addEventListener("change", (e) => {
      previewSource = e.target.value;
      lastEditorFrame = "";
      previewSource === "sign" ? updateSignPreview(true) : updateEditorPreview();
    }));

  $("btn-send").onclick = (e) => send(formRequest(false), e.target);
  $("btn-live").onclick = (e) => send(formRequest(true), e.target);

  // playlist
  $("btn-addpage").onclick = () => {
    const r = formRequest(false);
    const st = requestToState(r);
    playlist.push(...st.pages);
    renderPlaylist();
  };
  $("btn-clearplaylist").onclick = () => { playlist = []; renderPlaylist(); };
  $("btn-pvplaylist").onclick = () => {
    if (!playlist.length) return toast("The playlist is empty", true);
    document.querySelector("input[name=pvsrc][value=editor]").checked = true;
    previewSource = "editor";
    matrix.setProgram(stateToProgram({ kind: "text", pages: playlist }, cat, defaults()));
    lastEditorFrame = "";
    $("pv-caption").textContent = "Playlist preview. Edit the message to go back to the editor preview.";
  };
  $("btn-sendplaylist").onclick = (e) => {
    if (!playlist.length) return toast("Add at least one page", true);
    send({ pages: playlist }, e.target);
  };

  // alert
  $("btn-alert").onclick = (e) => withBusy(e.target, async () => {
    const r = await api("POST", "/api/alert", {
      text: $("a-text").value, seconds: +$("a-seconds").value || null,
      color: $("a-color").value, mode: $("a-mode").value,
    });
    applyDisplay(r.display);
    toast("Alert triggered");
  });
  $("btn-alert-cancel").onclick = (e) => withBusy(e.target, async () => {
    const r = await api("DELETE", "/api/alert");
    applyDisplay(r.display);
    toast("Alert ended. Previous message restored.");
  });

  // sign
  $("btn-clear").onclick = (e) => withBusy(e.target, async () => {
    applyDisplay((await api("POST", "/api/clear")).display);
    toast("Display cleared");
  });
  $("btn-reinit").onclick = (e) => {
    if (!confirm("Re-send the memory allocation (E$)? This wipes the sign's files and redraws the current message.")) return;
    withBusy(e.target, async () => { await api("POST", "/api/reinit"); toast("Sign re-initialised"); });
  };

  // presets
  $("btn-savepreset").onclick = (e) => {
    const name = prompt("Preset name:");
    if (!name) return;
    withBusy(e.target, async () => {
      await api("POST", "/api/presets", { name, request: currentPresetRequest() });
      toast(`Saved preset "${name}"`);
      refreshStatus();
    });
  };
  $("btn-updatepreset").onclick = (e) => withBusy(e.target, async () => {
    await api("PUT", `/api/presets/${editingPreset.id}`, {
      name: editingPreset.name, description: editingPreset.description || "", request: currentPresetRequest(),
    });
    toast(`Updated "${editingPreset.name}"`);
    refreshStatus();
  });
  $("btn-canceledit").onclick = () => setEditing(null);
}

function currentPresetRequest() {
  return playlist.length ? { pages: playlist } : formRequest(false);
}

function setEditing(p) {
  editingPreset = p;
  $("editing").classList.toggle("hidden", !p);
  if (p) $("editing-name").textContent = p.name;
}

// ------------------------------------------------------------------ render
const cssOf = (name) => {
  const c = cat.colors.find((x) => x.name === name);
  if (!c) return "#ffa000";
  return c.css.startsWith("#") ? c.css : "conic-gradient(red, orange, yellow, lime, red)";
};

function renderPlaylist() {
  const ol = $("playlist");
  ol.innerHTML = "";
  if (!playlist.length) {
    ol.innerHTML = '<li class="empty">Empty. Add pages to build a rotation of messages.</li>';
    return;
  }
  playlist.forEach((p, i) => {
    const li = document.createElement("li");
    li.innerHTML = `<span class="swatch"></span><div class="grow"><div class="meta"></div></div>
      <button type="button" class="small-btn ghost" title="Move up">↑</button>
      <button type="button" class="small-btn ghost" title="Remove">✕</button>`;
    li.querySelector(".swatch").style.background = cssOf(p.color || defaults().color);
    li.querySelector(".meta").textContent = `${p.text || "(blank)"} · ${p.mode}${p.position !== "middle" ? " · " + p.position : ""}`;
    const [up, rm] = li.querySelectorAll("button");
    up.onclick = () => { if (i) { [playlist[i - 1], playlist[i]] = [playlist[i], playlist[i - 1]]; renderPlaylist(); } };
    rm.onclick = () => { playlist.splice(i, 1); renderPlaylist(); };
    ol.append(li);
  });
}

function summarize(req) {
  if (req.pages) return `${req.pages.length}-page rotation: ${req.pages.map((p) => p.text).join(" | ")}`;
  return `${req.live ? "live · " : ""}${req.text ?? ""}${req.text2 ? " / " + req.text2 : ""} · ${req.mode || "hold"}`;
}

let lastPresetsJson = "";
function renderPresets(presets) {
  const json = JSON.stringify(presets);
  if (json === lastPresetsJson) return;
  lastPresetsJson = json;
  const ul = $("presets");
  ul.innerHTML = "";
  if (!presets.length) {
    ul.innerHTML = '<li class="empty">No presets yet</li>';
    return;
  }
  for (const p of presets) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="swatch"></span><div class="grow"><div class="name"></div><div class="meta"></div></div>
      <button type="button" class="small-btn primary">Show</button>
      <button type="button" class="small-btn">Edit</button>
      <button type="button" class="small-btn ghost" title="Delete">✕</button>`;
    li.querySelector(".swatch").style.background = cssOf(p.request.color || p.request.pages?.[0]?.color || defaults().color);
    li.querySelector(".name").textContent = p.name;
    li.querySelector(".meta").textContent = summarize(p.request);
    const [show, edit, del] = li.querySelectorAll("button");
    show.onclick = (e) => withBusy(e.target, async () => {
      const r = await api("POST", `/api/presets/${p.id}/show`);
      applyDisplay(r.display);
      toast(r.deferred ? `"${p.name}" will show when the alert ends` : `Showing "${p.name}"`);
    });
    edit.onclick = () => {
      playlist = [];
      renderPlaylist();
      loadRequest(structuredClone(p.request));
      setEditing(p);
      document.querySelector("input[name=pvsrc][value=editor]").checked = true;
      previewSource = "editor";
      updateEditorPreview();
    };
    del.onclick = (e) => {
      if (!confirm(`Delete preset "${p.name}"?`)) return;
      withBusy(e.target, async () => {
        await api("DELETE", `/api/presets/${p.id}`);
        if (editingPreset?.id === p.id) setEditing(null);
        refreshStatus();
      });
    };
    ul.append(li);
  }
}

function pill(el, text, cls) { el.textContent = text; el.className = `pill ${cls}`; }

function renderStatus() {
  const s = lastStatus;
  const ser = s.serial;
  pill($("pill-serial"),
    ser.connected ? `Serial ● ${ser.port}` : ser.mode === "mock" ? "Serial: mock" : `Serial: mock (${ser.port} absent)`,
    ser.connected ? "ok" : ser.mode === "serial" ? "bad" : "warn");
  const m = s.mqtt;
  pill($("pill-mqtt"), !m.enabled ? "MQTT off" : m.connected ? `MQTT ● ${m.base_topic}` : "MQTT connecting…",
    !m.enabled ? "" : m.connected ? "ok" : "bad");
  const a = s.display.alert;
  $("pill-alert").classList.toggle("hidden", !a);
  if (a) $("pill-alert").textContent = `ALERT ${Math.ceil(a.remaining)}s`;

  const sh = s.display.showing;
  const desc = sh.kind === "text" ? sh.pages.map((p) => p.text).join(" | ")
    : sh.kind === "live" ? sh.lines.join(" / ") : "(blank)";
  const rows = [
    ["Showing", `${a ? "ALERT: " : ""}${sh.kind}: ${desc}`],
    ["Source", a ? a.source : s.display.source],
    ["Updated", new Date(s.display.updated_at * 1000).toLocaleTimeString()],
    ["Serial", `${ser.target} · ${ser.baudrate} 8N1 · ${ser.packets_sent} pkts · queue ${ser.queue_depth}`],
    ser.last_error && ["Serial error", ser.last_error],
    ["MQTT", m.enabled ? `${m.host}:${m.port} · ${m.messages_received} msgs` : "disabled"],
    m.last_error && ["MQTT error", m.last_error],
    ["Limits", `text ${s.limits.text_file_size} B · string ${s.limits.string_size} chars`],
  ].filter(Boolean);
  const dl = $("status-dl");
  dl.innerHTML = "";
  for (const [k, v] of rows) {
    const dt = document.createElement("dt"); dt.textContent = k;
    const dd = document.createElement("dd"); dd.textContent = v;
    dl.append(dt, dd);
  }
  renderPresets(s.presets);
  updateSignPreview();
}

async function refreshStatus() {
  try {
    lastStatus = await api("GET", "/api/status");
    if (!$("a-seconds").dataset.init) {
      $("a-seconds").value = lastStatus.limits.default_alert_seconds;
      $("a-seconds").dataset.init = 1;
    }
    renderStatus();
  } catch (e) {
    pill($("pill-serial"), "Service unreachable", "bad");
  }
}

async function refreshPackets() {
  const rows = await api("GET", "/api/debug/packets").catch(() => []);
  const tb = $("packets");
  tb.innerHTML = "";
  for (const p of rows) {
    const tr = document.createElement("tr");
    if (p.error) tr.className = "err";
    for (const v of [new Date(p.ts * 1000).toLocaleTimeString(), p.label, p.error ? `error: ${p.error}` : p.target, p.decoded]) {
      const td = document.createElement("td"); td.textContent = v; tr.append(td);
    }
    tb.append(tr);
  }
}
$("packets-details").addEventListener("toggle", (e) => e.target.open && refreshPackets());

renderPlaylist();
init().catch((e) => toast(`Failed to load: ${e.message}`, true));
