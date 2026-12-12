import { LedMatrix, animLine, rasterize, stateToProgram, withIcon } from "./preview.js";
import * as gfx from "./graphics.js";
import * as ab from "./animbuilder.js";
import * as sch from "./schedule.js";

const $ = (id) => document.getElementById(id);
const STALE_SERVICE = "The service on the Pi is older than this page: restart it " +
  "(sudo systemctl restart alpha4200c), then reload.";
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
    const msg = Array.isArray(d) ? d.map((e) => `${e.loc?.slice(1).join(".") || ""} ${e.msg}`).join("; ")
      : d && typeof d === "object" ? `${d.message}${d.errors?.length ? `: ${d.errors[0].message}` : ""}` : d;
    // FastAPI's bare "Not Found" means the route doesn't exist: after a `git pull`
    // the page is new (static files are read from disk) but the service still
    // runs the old code until it is restarted.
    const stale = res.status === 404 && d === "Not Found" && path.startsWith("/api/");
    const err = new Error(stale ? STALE_SERVICE : msg || `${res.status} ${res.statusText}`);
    err.detail = d;
    err.status = res.status;
    err.stale = stale;
    throw err;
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

// Dynamic tokens resolved on the Pi (see alpha4200c/dynamic.py)
const DYN_RE = /\{(date|days_until|days_label|days_since|temp|high|low|unit|conditions|rain|forecast)(:[^{}]*)?\}/i;
const SIGN_TAG_RE = /\{\{|\{[A-Za-z0-9_/]+(?::[A-Za-z0-9_]+)?\}/g;
const hasDyn = (t) => !!t && DYN_RE.test(t.replace(/\{\{/g, ""));
const stripSignTags = (t) => (t || "").replace(SIGN_TAG_RE, (m) => (m === "{{" ? "{" : ""));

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

  const dynBox = $("dyntags");
  for (const tag of ["{date}", "{days_until:12-25}", "{days_label:12-25}", "{temp}", "{high}", "{low}",
                     "{conditions}", "{forecast}"]) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = tag;
    b.title = "Filled in by the Pi and kept up to date";
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.onclick = () => insertTag(tag);
    dynBox.append(b);
  }
  await setupBuilders();
  matrix = new LedMatrix($("led"), cat);
  await gfx.setupGraphics({
    api, toast, scheduleDraftSave: () => scheduleDraftSave(),
    onPick: () => onEdit(), onLibrary: () => { updateEditorPreview(); updateSignPreview(true); renderPlaylist(); },
    onIconEdit: () => graphicsPreview("icon"),
    send: (req, btn) => send(req, btn),
  });
  await ab.setupAnimations({
    api, toast, cat, scheduleDraftSave: () => scheduleDraftSave(),
    showPreview: (program) => {
      previewSource = "editor";
      document.querySelector("input[name=pvsrc][value=editor]").checked = true;
      liveGraphic = "anim";
      lastGraphicKey = "anim";
      matrix.setProgram(program); // restart from the first frame
      if (currentTab !== "graphics") $("led").scrollIntoView({ behavior: "smooth", block: "center" });
    },
    addPage: (page) => {
      playlist.push(page);
      renderPlaylist();
      toast(`Added “${ab.animLabel(page.anim)}” to the playlist`);
    },
    send: (req, btn) => send(req, btn),
    onLibrary: () => { updateSignPreview(true); renderPlaylist(); },
    onEdit: () => graphicsPreview("anim"),
  });
  await sch.setupSchedule({
    api, toast, withBusy, applyDisplay: (d) => applyDisplay(d),
    scheduleDraftSave: () => scheduleDraftSave(),
    getPlaylist: () => playlist,
    setPlaylist: (pages) => { playlist = pages; editingPage = null; renderPlaylist(); },
    onChange: () => refreshStatus(),
  });
  for (const b of document.querySelectorAll(".tabs button")) b.onclick = () => setTab(b.dataset.tab);
  const topbar = document.querySelector(".topbar");
  const setTopbarH = () => document.documentElement.style.setProperty("--topbar-h", `${topbar.offsetHeight}px`);
  new ResizeObserver(setTopbarH).observe(topbar);

  bind();
  // clicking into an editor makes the preview follow it
  $("ie-canvas").addEventListener("pointerdown", () => graphicsPreview("icon"));
  $("ab-canvas").addEventListener("pointerdown", () => graphicsPreview("anim"));
  await loadDraft();
  if (["#messages", "#graphics"].includes(location.hash)) setTab(location.hash.slice(1), { save: false });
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
  Object.assign(r, gfx.pickerFields(r.layout === "double"));
  return r;
}

function loadRequest(req) {
  const pages = req.pages;
  if (pages?.length) {
    playlist = pages.map((p) => ({ ...p }));
    renderPlaylist();
    const p = pages[0];
    req = { text: p.text, color: p.color, font: p.font, mode: p.mode, special: p.special, layout: "single",
            icon: p.icon, icon_size: p.icon_size, icon_pos: p.icon_pos };
  }
  setContentType("text");
  const lay = req.layout || (req.text2 != null ? "double" : "single");
  document.querySelector(`input[name=layout][value=${lay}]`).checked = true;
  $("text1").value = req.text ?? "";
  $("text2").value = req.text2 ?? "";
  $("color").value = req.color ?? "";
  $("color2").value = req.color2 ?? "";
  $("font").value = req.font ?? "";
  $("mode").value = req.mode ?? "hold";
  if (req.special) $("special").value = req.special;
  gfx.loadPicker(req);
  syncFormVisibility();
  updateEditorPreview();
  scheduleDraftSave();
}

// Mirror of DisplayManager._text_state / _live_state for the editor preview.
function requestToState(req) {
  if (req.pages) return { kind: "text", pages: req.pages };
  if (req.live) {
    return {
      kind: "live", layout: req.layout, lines: [req.text || "", req.text2 || ""],
      color: req.color, color2: req.color2, font: req.font, mode: req.mode,
      icon: req.icon, icon2: req.icon2, icon_size: req.icon_size, icon_pos: req.icon_pos || "left",
    };
  }
  const base = { font: req.font, mode: req.mode, special: req.special };
  const ic = (ref) => (ref ? { icon: ref, icon_size: req.icon_size ?? null, icon_pos: req.icon_pos || "left" } : {});
  if (req.layout === "double")
    return { kind: "text", pages: [
      { ...base, text: req.text, color: req.color, position: "top", ...ic(req.icon) },
      { ...base, text: req.text2, color: req.color2 || req.color, position: "bottom", ...ic(req.icon2) },
    ] };
  return { kind: "text", pages: [{ ...base, text: req.text, color: req.color, position: "middle", ...ic(req.icon) }] };
}

const defaults = () => ({
  color: lastStatus?.limits.default_color,
  font: lastStatus?.limits.default_font,
  rotationSeconds: lastStatus?.limits.rotation_default_seconds,
  icon: gfx.iconRows,
  anim: ab.previewLine,
});

// Replace dynamic tokens with the Pi's current values (dates use the Pi's clock).
let pvSeq = 0;
async function resolvedState(state) {
  const texts = state.kind === "text" ? state.pages.map((p) => p.text) : state.kind === "live" ? state.lines : [];
  let out = texts;
  if (texts.some(hasDyn)) {
    try { out = (await api("POST", "/api/resolve", { texts })).texts; } catch { /* show raw */ }
  }
  if (state.kind === "text") return { ...state, pages: state.pages.map((p, i) => ({ ...p, text: out[i] })) };
  if (state.kind === "live") return { ...state, lines: out.map(stripSignTags) };
  return state;
}

async function previewState(state, opts = {}) {
  const seq = ++pvSeq;
  const shown = await resolvedState(state);
  if (seq !== pvSeq) return; // a newer preview superseded this one
  matrix.setProgram(stateToProgram(shown, cat, defaults()), opts);
}

function updateEditorPreview() {
  const req = formRequest($("autolive").checked);
  $("dyn-hint").classList.toggle("hidden", !(hasDyn(req.text) || (req.layout === "double" && hasDyn(req.text2))));
  if (previewSource !== "editor") return;
  if (currentTab === "graphics") return graphicsPreview();
  const state = requestToState(req);
  // Same frame + only text changed -> keep animation clock (like a STRING update).
  const frame = JSON.stringify({ ...state, lines: undefined, pages: state.pages?.map((p) => ({ ...p, text: undefined })) });
  previewState(state, { keepTime: frame === lastEditorFrame });
  lastEditorFrame = frame;
  $("pv-caption").textContent = "Editor preview (approximate). Fonts and effects differ slightly on the real sign.";
}

// ------------------------------------------------------------------ tabs + live graphics preview
let currentTab = "messages";
let liveGraphic = "anim"; // which editor the graphics-tab preview follows: "anim" | "icon"
let lastGraphicKey = "";

function setTab(tab, { save = true } = {}) {
  currentTab = tab === "graphics" ? "graphics" : "messages";
  for (const b of document.querySelectorAll(".tabs button"))
    b.setAttribute("aria-selected", String(b.dataset.tab === currentTab));
  for (const p of document.querySelectorAll(".tab-panel")) p.classList.toggle("hidden", p.dataset.panel !== currentTab);
  document.body.classList.toggle("tab-graphics", currentTab === "graphics");
  if (location.hash !== `#${currentTab}`) history.replaceState(null, "", `#${currentTab}`);
  lastGraphicKey = "";
  lastEditorFrame = "";
  if (previewSource === "editor") updateEditorPreview();
  if (save) scheduleDraftSave();
}

// The preview follows whatever you are drawing: the animation plays live as
// you edit it; an icon is shown beside the message text.
function graphicsPreview(which) {
  if (which) liveGraphic = which;
  if (currentTab !== "graphics" || previewSource !== "editor") return;
  if (liveGraphic === "icon") {
    const rows = gfx.iconEditorDraft().rows;
    const text = $("text1").value.trim() ? stripSignTags($("text1").value) : "Sample text";
    const raster = withIcon(rasterize(text, { color: $("color").value || defaults().color || "amber", font: "7high" }, cat), rows, "left");
    ++pvSeq;
    matrix.setProgram([{ lines: [{ raster, mode: "hold", band: "middle" }] }], { keepTime: lastGraphicKey === "icon" });
    lastGraphicKey = "icon";
    $("pv-caption").textContent = "Live: the icon you are drawing, beside your message text.";
  } else {
    ++pvSeq;
    matrix.setProgram([{ lines: [animLine(ab.docFromState(), cat)] }], { keepTime: lastGraphicKey === "anim" });
    lastGraphicKey = "anim";
    $("pv-caption").textContent = "Live: the animation you are building (approximate timing). " +
      "Press ▶ Play in preview to restart it, or Show on sign to try it on the real sign.";
  }
}

function updateSignPreview(force = false) {
  if (previewSource !== "sign" || !lastStatus) return;
  const showing = lastStatus.display.rendered || lastStatus.display.showing;
  const json = JSON.stringify(showing);
  if (!force && json === lastSignJson) return;
  const sameFrame = lastSignJson && showing.kind === "live" &&
    JSON.stringify({ ...JSON.parse(lastSignJson), lines: 0 }) === JSON.stringify({ ...showing, lines: 0 });
  lastSignJson = json;
  ++pvSeq; // cancel any pending editor preview
  matrix.setProgram(stateToProgram(showing, cat, defaults()), { keepTime: sameFrame });
  const d = lastStatus.display;
  $("pv-caption").textContent = `On sign: ${d.alert ? "ALERT" : showing.kind}${d.dynamic ? " · dynamic (auto-updating)" : ""} · source ${d.alert ? d.alert.source : d.source}`;
}

function syncFormVisibility() {
  const dbl = layout() === "double";
  document.querySelectorAll(".line2").forEach((el) => el.classList.toggle("hidden", !dbl));
  $("special-wrap").classList.toggle("hidden", $("mode").value !== "special");
  gfx.syncPicker(dbl);
}

let liveTimer;
function onEdit() {
  scheduleDraftSave();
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
    refreshStatus();
    if (!quiet) toast(r.deferred ? "Saved. It will show when the alert ends."
      : r.pending ? `Still uploading to the sign (${r.pending} packet${r.pending === 1 ? "" : "s"} to go). ` +
        "Big animations take a while; it starts by itself when done."
      : `Sent (${r.packets} packet${r.packets === 1 ? "" : "s"} → ${r.target})`);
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
  $("btn-pageupdate").onclick = commitPageEdit;
  $("btn-pagecancel").onclick = cancelPageEdit;
  $("btn-addpage").onclick = () => {
    if (editingPage) return commitPageEdit();
    const r = formRequest(false);
    const st = requestToState(r);
    const secs = parseDuration($("pl-seconds").value);
    st.pages.forEach((pg, k) => { if (secs && k === 0) pg.duration = secs; });
    playlist.push(...st.pages);
    renderPlaylist();
  };
  $("btn-pl-applyall").onclick = () => {
    if (!playlist.length) return toast("The playlist is empty", true);
    const secs = parseDuration($("pl-seconds").value);
    playlist.forEach((p, i) => {
      const paired = p.position === "bottom" && playlist[i - 1]?.position === "top";
      p.duration = paired ? null : secs;
    });
    renderPlaylist();
    toast(secs ? `Every page shows for ${secs} s` : "Pages use the sign's own timing");
  };
  $("btn-pl-replace-open").onclick = () => {
    const box = $("pl-replace");
    box.classList.toggle("hidden");
    $("btn-pl-replace-open").setAttribute("aria-expanded", String(!box.classList.contains("hidden")));
    if (!box.classList.contains("hidden")) $("pl-rep-from").focus();
  };
  $("btn-pl-replace").onclick = replaceAnimation;
  $("btn-clearplaylist").onclick = () => {
    if (playlist.length && !confirm("Remove every page from the playlist?")) return;
    playlist = []; editingPage = null; sch.unload(); renderPlaylist();
  };
  $("btn-pvplaylist").onclick = async () => {
    if (!playlist.length) return toast("The playlist is empty", true);
    await ab.prefetch(playlist.map((p) => p.anim).filter(Boolean)); // all frames, not just the thumbnail
    document.querySelector("input[name=pvsrc][value=editor]").checked = true;
    previewSource = "editor";
    previewState({ kind: "text", pages: playlist });
    lastEditorFrame = "";
    $("pv-caption").textContent = "Playlist preview. Edit the message to go back to the editor preview.";
  };
  $("btn-sendplaylist").onclick = (e) => {
    if (!playlist.length) return toast("Add at least one page", true);
    if (editingPage) commitPageEdit(); // include the page being edited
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
  $("btn-timing-test").onclick = (e) => withBusy(e.target, async () => {
    // ten Hold pages with no seconds: the sign shows each for its own pause
    const pages = Array.from({ length: 10 }, (_, i) => ({ text: String(i + 1), mode: "hold" }));
    applyDisplay((await api("POST", "/api/display", { pages })).display);
    toast("Timing test on the sign: time from 1 to 10");
  });
  $("btn-timing-save").onclick = (e) => withBusy(e.target, async () => {
    const total = parseFloat($("timing-measured").value);
    if (!(total >= 4.5)) { toast("Enter the seconds from 1 to 10"); return; }
    const t = await api("PUT", "/api/sign/timing", { hold_seconds: Math.round((total / 9) * 10) / 10 });
    $("timing-measured").value = "";
    renderTiming(t);
    if (lastStatus) lastStatus.timing = t;
    renderPlaylist();
    toast(`Saved: ${t.hold_seconds}s per page`);
  });
  $("btn-nohold-test").onclick = (e) => withBusy(e.target, async () => {
    // 41 no-hold pages: the sign shows each as briefly as it can
    const pages = Array.from({ length: 41 }, (_, i) => ({ text: `{nohold}${i + 1}`, mode: "hold" }));
    applyDisplay((await api("POST", "/api/display", { pages })).display);
    toast("Fast-frame test on the sign: time from 1 to 41");
  });
  $("btn-nohold-save").onclick = (e) => withBusy(e.target, async () => {
    const total = parseFloat($("nohold-measured").value);
    if (!(total >= 0.8)) { toast("Enter the seconds from 1 to 41"); return; }
    const t = await api("PUT", "/api/sign/timing", { nohold_seconds: Math.round((total / 40) * 100) / 100 });
    $("nohold-measured").value = "";
    renderTiming(t);
    if (lastStatus) lastStatus.timing = t;
    toast(`Saved: ${t.nohold_seconds}s per fast frame`);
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
  scheduleDraftSave();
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
  scheduleDraftSave();
  sch.playlistChanged();
  const ol = $("playlist");
  ol.innerHTML = "";
  renderReplaceControl();
  schedulePlanCheck();
  if (!playlist.length) {
    ol.innerHTML = '<li class="empty">Empty. Add pages to build a rotation of messages.</li>';
    updatePageEditUI();
    updateSeamlessHint([]);
    return;
  }
  // One row per screen: a top line followed by a bottom line shows together,
  // so the pair is edited, timed, moved, copied and removed as one page.
  const groups = playlistGroups();
  groups.forEach((g, n) => {
    const p = playlist[g.start];
    const bottom = g.count === 2 ? playlist[g.start + 1] : null;
    const li = document.createElement("li");
    li.dataset.screen = n;
    if (p === editingPage) li.classList.add("editing-row");
    li.innerHTML = `<button type="button" class="drag-handle" title="Drag to reorder (or focus and press Alt+↑ / Alt+↓)"
         aria-label="Reorder page ${n + 1}: Alt+Up or Alt+Down moves it">☰</button>
      <span class="swatch"></span><div class="grow"><div class="meta"></div></div>
      <label class="dur"><input type="number" min="1" max="3600" step="1" placeholder="auto"
         aria-label="Seconds to show page ${n + 1}"> s</label>
      <label class="rep"><input type="checkbox" aria-label="Repeat the transition of page ${n + 1}">↻</label>
      <button type="button" class="small-btn" data-act="edit" title="Edit this page in the editor above">Edit</button>
      <button type="button" class="small-btn ghost" data-act="dup" title="Duplicate: insert a copy below"
         aria-label="Duplicate page ${n + 1}">⧉</button>
      <button type="button" class="small-btn ghost" data-act="up" title="Move up" aria-label="Move page ${n + 1} up">↑</button>
      <button type="button" class="small-btn ghost" data-act="rm" title="Remove" aria-label="Remove page ${n + 1}">✕</button>`;
    li.querySelector(".swatch").style.background = cssOf(p.color || defaults().color);
    const extra = p.position !== "middle" && !bottom ? ` · ${p.position}` : "";
    const icons = [p.icon, bottom?.icon].filter(Boolean).map(gfx.iconLabel);
    const iconTxt = icons.length ? `[${[...new Set(icons)].join(", ")}] ` : "";
    li.querySelector(".meta").textContent = p.anim ? `[animation: ${ab.animLabel(p.anim)}] · ${p.mode || "hold"}` : bottom
      ? `${iconTxt}${p.text || "(blank)"} / ${bottom.text || "(blank)"} · ${p.mode} · 2 lines`
      : `${iconTxt}${p.text || "(blank)"} · ${p.mode}${extra}`;
    const dur = li.querySelector(".dur input");
    dur.value = p.duration ?? "";
    dur.addEventListener("change", () => {
      p.duration = parseDuration(dur.value);
      if (bottom) bottom.duration = null;
      dur.value = p.duration ?? "";
      scheduleDraftSave();
      updateSeamlessHint(playlistGroups());
      schedulePlanCheck(); // keep focus: no full re-render
    });
    const rep = li.querySelector(".rep input");
    const cont = isContinuous(p) || (bottom && isContinuous(bottom));
    rep.checked = cont || !!p.repeat;
    rep.disabled = cont;
    rep.parentElement.classList.toggle("disabled", cont);
    rep.parentElement.title = cont
      ? `"${p.mode.replace("_", " ")}" is a continuous effect, so it always repeats`
      : "Ticked: replay the transition for the whole time. Unticked: play it once, then hold the message.";
    if (p.anim) rep.parentElement.classList.add("hidden"); // an animation's repeat is set in the builder
    rep.addEventListener("change", () => {
      p.repeat = rep.checked || undefined;
      if (bottom) bottom.repeat = p.repeat;
      renderPlaylist();
    });
    const btn = (act) => li.querySelector(`[data-act=${act}]`);
    const editBtn = btn("edit");
    editBtn.onclick = () => (p.anim ? ab.editAnimation(p.anim) : editPlaylistPage(g.start));
    if (p.anim) {
      editBtn.title = "Edit this animation in the animation builder";
      if (!ab.findAnim(p.anim)) li.querySelector(".meta").textContent += " (deleted: shows nothing)";
    }
    btn("dup").onclick = () => duplicateScreen(n);
    btn("up").onclick = () => { if (n) moveScreen(n, n - 1); };
    btn("rm").onclick = () => {
      if (p === editingPage) editingPage = null;
      playlist.splice(g.start, g.count);
      renderPlaylist();
    };
    const handle = li.querySelector(".drag-handle");
    handle.addEventListener("keydown", (e) => {
      if (!e.altKey || !["ArrowUp", "ArrowDown"].includes(e.key)) return;
      e.preventDefault();
      const to = n + (e.key === "ArrowUp" ? -1 : 1);
      if (to < 0 || to >= groups.length) return;
      moveScreen(n, to);
      $("playlist").querySelector(`li[data-screen="${to}"] .drag-handle`)?.focus();
    });
    handle.addEventListener("pointerdown", (e) => startDrag(e, li, n));
    ol.append(li);
  });
  updatePageEditUI();
  updateSeamlessHint(groups);
}

// The pages of each screen, as arrays (the page objects themselves, not copies:
// editingPage is tracked by identity and must follow its screen).
const screenSlices = () => playlistGroups().map((g) => playlist.slice(g.start, g.start + g.count));

/** Move screen `from` so it ends up at screen index `to` (a pair moves as one). */
function moveScreen(from, to) {
  const slices = screenSlices();
  if (from === to || from < 0 || from >= slices.length) return;
  const [moved] = slices.splice(from, 1);
  slices.splice(Math.max(0, Math.min(to, slices.length)), 0, moved);
  playlist.splice(0, playlist.length, ...slices.flat());
  renderPlaylist();
}

/** Insert a deep copy of screen n right below it. Animation pages copy only
 *  their {anim} reference, so the frames (and their upload) stay shared. */
function duplicateScreen(n) {
  const slices = screenSlices();
  const copy = slices[n].map((pg) => structuredClone(pg));
  slices.splice(n + 1, 0, copy);
  playlist.splice(0, playlist.length, ...slices.flat());
  renderPlaylist();
  toast(`Page ${n + 1} duplicated as page ${n + 2}`);
}

// ---- drag a row by its ☰ handle (pointer events: mouse, pen and touch)
let drag = null;
function startDrag(e, li, from) {
  if (e.button !== 0 && e.pointerType === "mouse") return;
  e.preventDefault(); // no text selection; the handle has touch-action: none, so no page scroll
  const handle = e.currentTarget;
  handle.setPointerCapture(e.pointerId);
  const ol = $("playlist");
  const line = document.createElement("div");
  line.className = "drop-line";
  ol.append(line);
  li.classList.add("dragging");
  drag = { from, to: from, li, ol, line, handle, id: e.pointerId, startY: e.clientY, moved: false };
  const move = (ev) => {
    if (!drag || ev.pointerId !== drag.id) return;
    if (Math.abs(ev.clientY - drag.startY) > 4) drag.moved = true;
    const rows = [...ol.querySelectorAll(":scope > li[data-screen]")];
    let slot = rows.length; // insertion point between rows (0..n)
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i].getBoundingClientRect();
      if (ev.clientY < r.top + r.height / 2) { slot = i; break; }
    }
    const olTop = ol.getBoundingClientRect().top;
    const ref = rows[slot] ? rows[slot].getBoundingClientRect().top : rows[rows.length - 1].getBoundingClientRect().bottom;
    line.style.top = `${ref - olTop - 5}px`; // in the 6px gap between rows
    line.classList.toggle("show", drag.moved && slot !== drag.from && slot !== drag.from + 1);
    drag.to = slot > drag.from ? slot - 1 : slot; // final index once the row is taken out
    // keep the drop point visible when dragging near the edge of the screen
    if (ev.clientY < 60) window.scrollBy(0, -12);
    else if (ev.clientY > window.innerHeight - 60) window.scrollBy(0, 12);
  };
  const end = (ev) => {
    if (!drag || ev.pointerId !== drag.id) return;
    const d = drag;
    drag = null;
    handle.removeEventListener("pointermove", move);
    handle.removeEventListener("pointerup", end);
    handle.removeEventListener("pointercancel", end);
    line.remove();
    li.classList.remove("dragging");
    if (ev.type === "pointerup" && d.moved && d.to !== d.from) moveScreen(d.from, d.to);
  };
  handle.addEventListener("pointermove", move);
  handle.addEventListener("pointerup", end);
  handle.addEventListener("pointercancel", end);
}

// ---- replace one animation with another on every page that uses it
// Pages store the animation's id (as a string). Older pages may hold its
// name: findAnim() reads both, and a replacement always writes the id.
const animKey = (ref) => { const a = ab.findAnim(ref); return a ? `id:${a.id}` : `ref:${ref}`; };

function renderReplaceControl() {
  const from = $("pl-rep-from"), to = $("pl-rep-to"), toggle = $("btn-pl-replace-open");
  const used = new Map(); // key -> {label, count}
  for (const p of playlist) {
    if (!p.anim) continue;
    const k = animKey(p.anim);
    const u = used.get(k) || { label: ab.animLabel(p.anim) + (ab.findAnim(p.anim) ? "" : " (deleted)"), count: 0 };
    u.count++;
    used.set(k, u);
  }
  toggle.disabled = !used.size;
  toggle.title = used.size ? "Swap an animation on every playlist page that uses it" : "No playlist page is an animation";
  if (!used.size) $("pl-replace").classList.add("hidden");
  const keepFrom = from.value, keepTo = to.value;
  from.innerHTML = "";
  for (const [k, u] of used) from.add(new Option(`${u.label} (${u.count} page${u.count > 1 ? "s" : ""})`, k));
  if ([...from.options].some((o) => o.value === keepFrom)) from.value = keepFrom;
  to.innerHTML = "";
  for (const a of ab.anims.list) to.add(new Option(a.name, String(a.id)));
  if ([...to.options].some((o) => o.value === keepTo)) to.value = keepTo;
  $("btn-pl-replace").disabled = !used.size || !to.options.length;
}

function replaceAnimation() {
  const fromKey = $("pl-rep-from").value, toId = $("pl-rep-to").value;
  const target = ab.findAnim(toId);
  if (!fromKey || !target) return toast("Choose both animations", true);
  if (fromKey === `id:${target.id}`) return toast("That's the same animation", true);
  let n = 0;
  for (const p of playlist) {
    if (p.anim && animKey(p.anim) === fromKey) { p.anim = String(target.id); n++; }
  }
  renderPlaylist();
  toast(`Replaced on ${n} page${n === 1 ? "" : "s"} with “${target.name}”`);
}

// ---- ask the Pi which way it would play the playlist (dry run, writes nothing)
let planTimer = null, planSeq = 0, lastPlan = null;
function schedulePlanCheck() {
  clearTimeout(planTimer);
  planTimer = setTimeout(checkPlan, 250);
}
async function checkPlan() {
  const seq = ++planSeq;
  const warn = $("pl-warning");
  if (playlist.length < 2) { lastPlan = null; warn.classList.add("hidden"); return; }
  let plan;
  try {
    plan = await api("POST", "/api/playlist/plan", { pages: playlist });
  } catch (err) {
    plan = { path: "invalid", reason: err.detail ? String(err.detail?.message || err.detail) : err.message };
  }
  if (seq !== planSeq) return; // a newer change is already being checked
  lastPlan = plan;
  updateSeamlessHint(playlistGroups());
  warn.classList.toggle("hidden", !["pi", "invalid"].includes(plan.path) || !plan.reason);
  if (plan.path === "pi") {
    warn.textContent = `⚠ The Pi will switch these pages itself (the sign blanks briefly between pages, ` +
      `and animation frames are uploaded again each time): ${plan.reason}.`;
  } else if (plan.path === "invalid") {
    warn.textContent = `⚠ The sign can't show this playlist: ${plan.reason}`;
  }
}

// Mirrors display.loops(): effects with nothing to "play once" (scrolling text, animations)
function isContinuous(p) {
  const m = p.mode || "hold";
  return (cat?.continuous_modes || []).includes(m) ||
    (m === "special" && (cat?.continuous_specials || []).includes(p.special));
}

// Mirrors DisplayManager._seamless_plan: can the Pi switch pages with STRING
// swaps only (no blank)? Server-side checks (slot count, length) are final.
const NON_STYLE_TAG = /\{(flash|\/flash|wide|\/wide|nl|page|time|nohold|speed:\d)\}/i;
function seamlessReason(groups) {
  if (groups.length < 2) return null;
  const pages = playlist;
  if (!pages.some((p) => p.duration)) return "sign-timed"; // no seconds set: the sign rotates by itself
  const shapes = new Set(groups.map((g) => pages.slice(g.start, g.start + g.count).map((p) => p.position).join("+")));
  if (pages.some((p) => p.anim)) return "a page is an animation";
  if (shapes.size > 1) return "pages mix 1-line and 2-line layouts";
  const modes = new Set(pages.map((p) => `${p.mode || "hold"}:${p.special || ""}`));
  if (modes.size > 1) return "pages use different transitions";
  const mode = (pages[0].mode || "hold");
  if (!["hold", "flash"].includes(mode)) return `pages use the "${mode.replace("_", " ")}" transition`;
  if (pages.some((p) => NON_STYLE_TAG.test((p.text || "").replace(/\{\{/g, "")))) return "a page uses {flash}, {wide}, {time} or similar tags";
  // icons are part of the frame: same icon layout on every page (mirrors _seamless_plan)
  const iconLayouts = new Set(groups.map((g) => pages.slice(g.start, g.start + g.count)
    .map((p) => (p.icon ? `${p.icon_pos || "left"}:${(gfx.iconRows(p.icon, p.icon_size, p.position === "middle" ? "middle" : "top") || []).length}` : "-")).join("+")));
  if (iconLayouts.size > 1) return "some pages have an icon and others don't (or in a different place or size)";
  const iconSets = new Set(groups.map((g) => pages.slice(g.start, g.start + g.count).map((p) => `${p.icon || ""}:${p.icon_size || ""}`).join("+")));
  if (iconSets.size > 1 && lastStatus?.limits.picture_upload_blanks !== false) return "pages show different icons";
  return "";
}

function updateSeamlessHint(groups) {
  const el = $("pl-seamless");
  const reason = seamlessReason(groups);
  if (lastPlan?.path === "pi" && reason !== null && reason !== "sign-timed") {
    el.className = "small pl-seamless warn";
    el.textContent = "⚠ Pi-switched: the Pi writes one page at a time, so the sign blanks briefly between pages.";
    return;
  }
  el.classList.toggle("hidden", reason === null || reason === "sign-timed");
  if (reason === null || reason === "sign-timed") return;
  // Mirrors DisplayManager._sequence: any play-once page -> the sign runs the playlist itself
  const someOnce = groups.some((g) => playlist.slice(g.start, g.start + g.count).every((p) => !p.repeat && !isContinuous(p)));
  const ok = !reason || someOnce;
  el.className = `small pl-seamless ${ok ? "ok" : "warn"}`;
  if (!reason) el.textContent = "✓ Pages switch in place, without the sign going blank. Seconds are exact.";
  else if (someOnce) {
    const hold = lastStatus?.timing?.hold_seconds;
    el.textContent = "✓ Each page plays its transition once, stays up, then the next page transitions in over it " +
      "(no blanking). The sign runs this itself, so seconds are approximate" +
      (hold ? ` (based on a ${hold}s pause per page; measure it under Sign timing).` : ".") +
      " A very long playlist may not fit; then the Pi switches pages with a brief blank.";
  } else {
    el.textContent = `⚠ The sign will blank briefly between pages because ${reason} and every page repeats. ` +
      "Untick ↻ on a page, or use Hold on every page with the same 1- or 2-line layout, for blank-free switching.";
  }
}

// [{start, count}] screens: count 2 for a top line followed by a bottom line
function playlistGroups() {
  const groups = [];
  for (let i = 0; i < playlist.length; ) {
    const count = playlist[i].position === "top" && playlist[i + 1]?.position === "bottom" ? 2 : 1;
    groups.push({ start: i, count });
    i += count;
  }
  return groups;
}

// ------------------------------------------------------------------ edit a playlist page
let editingPage = null; // the playlist page object (top line of a pair) loaded in the editor

function pageNumber(page) {
  const idx = playlist.indexOf(page);
  return playlistGroups().findIndex((g) => g.start === idx) + 1;
}

function editPlaylistPage(i) {
  const p = playlist[i];
  const b = p.position === "top" && playlist[i + 1]?.position === "bottom" ? playlist[i + 1] : null;
  editingPage = p;
  loadRequest(b
    ? { layout: "double", text: p.text, text2: b.text, color: p.color, color2: b.color,
        font: p.font, mode: p.mode, special: p.special,
        icon: p.icon, icon2: b.icon, icon_size: p.icon_size ?? b.icon_size, icon_pos: p.icon_pos || b.icon_pos }
    : { layout: "single", text: p.text, color: p.color, font: p.font, mode: p.mode, special: p.special,
        icon: p.icon, icon_size: p.icon_size, icon_pos: p.icon_pos });
  renderPlaylist();
  $("compose").scrollIntoView({ behavior: "smooth", block: "start" });
  $("text1").focus({ preventScroll: true });
}

function commitPageEdit() {
  const idx = playlist.indexOf(editingPage);
  if (idx < 0) { editingPage = null; renderPlaylist(); return false; }
  const n = pageNumber(editingPage);
  const old = playlist[idx];
  const count = old.position === "top" && playlist[idx + 1]?.position === "bottom" ? 2 : 1;
  const pages = requestToState(formRequest(false)).pages;
  pages[0].duration = old.duration ?? null; // keep its seconds
  if (old.repeat) pages.forEach((pg) => { pg.repeat = true; });
  if (pages.length === 1 && count === 1 && !["top", "bottom"].includes(old.position)) pages[0].position = old.position;
  playlist.splice(idx, count, ...pages);
  editingPage = null;
  renderPlaylist();
  toast(`Page ${n} updated`);
  return true;
}

function cancelPageEdit() {
  editingPage = null;
  renderPlaylist();
}

function updatePageEditUI() {
  if (editingPage && !playlist.includes(editingPage)) editingPage = null;
  const n = editingPage ? pageNumber(editingPage) : 0;
  $("page-editing").classList.toggle("hidden", !editingPage);
  if (editingPage) {
    $("page-editing-name").textContent = `page ${n}`;
    $("btn-pageupdate").textContent = `Update page ${n}`;
  }
  $("btn-addpage").textContent = editingPage ? `✓ Update page ${n}` : "+ Add current as page";
  $("btn-addpage").classList.toggle("primary", !!editingPage);
}

function parseDuration(v) {
  const n = Math.round(Number(v));
  if (!v || !Number.isFinite(n) || n < 1) return null;
  return Math.min(n, 3600);
}

function summarize(req) {
  if (!req.pages && (hasDyn(req.text) || hasDyn(req.text2))) {
    return `⟳ ${req.live ? "live · " : ""}${req.text ?? ""}${req.text2 ? " / " + req.text2 : ""}`;
  }
  if (req.pages) {
    const timed = req.pages.some((p) => p.duration) ? " (timed)" : "";
    return `${req.pages.length}-page rotation${timed}: ${req.pages.map((p) => p.text + (p.duration ? ` ${p.duration}s` : "")).join(" | ")}`;
  }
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

function rotationSummary(r) {
  if (r.sign_timed) {
    return `about page ${r.index + 1} of ${r.count} · ~${r.seconds}s on this page · run by the sign, transitions play once · no blanking`;
  }
  return `page ${r.index + 1} of ${r.count} · this page ${r.seconds}s · next in ${Math.ceil(r.next_in)}s · ` +
    (r.seamless ? "no blanking" : "blanks between pages");
}

function renderTiming(t) {
  if (!t) return;
  $("timing-now").textContent = `Current: the sign pauses about ${t.hold_seconds}s per page ` +
    `(transitions take about ${t.transition_seconds}s; fast animation frames about ${t.nohold_seconds}s).`;
}

let lastOff = null;
function pill(el, text, cls) { el.textContent = text; el.className = `pill ${cls}`; }

function renderStatus() {
  const s = lastStatus;
  const ser = s.serial;
  pill($("pill-serial"),
    ser.connected ? `Serial ● ${ser.port}` : ser.mode === "mock" ? "Serial: mock"
      : `Serial: not connected (${ser.last_error || `${ser.port} absent`}), retrying`,
    ser.connected ? "ok" : ser.mode === "serial" ? "bad" : "warn");
  const m = s.mqtt;
  pill($("pill-mqtt"), !m.enabled ? "MQTT off" : m.connected ? `MQTT ● ${m.base_topic}` : "MQTT connecting…",
    !m.enabled ? "" : m.connected ? "ok" : "bad");
  const a = s.display.alert;
  $("pill-alert").classList.toggle("hidden", !a);
  if (a) $("pill-alert").textContent = `ALERT ${Math.ceil(a.remaining)}s`;
  const off = s.display.blank;
  $("pill-off").classList.toggle("hidden", !off);
  if (off) {
    $("pill-off").textContent = off.until
      ? `OFF until ${new Date(off.until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : "OFF";
  }
  if (!!off !== !!lastOff) sch.refreshSchedules(); // the off period started or ended
  lastOff = off;

  const sh = s.display.showing;
  const desc = sh.kind === "text" ? sh.pages.map((p) => p.text).join(" | ")
    : sh.kind === "live" ? sh.lines.join(" / ") : off && !a ? "(blank: scheduled off time)" : "(blank)";
  const rows = [
    ["Showing", `${a ? "ALERT: " : ""}${sh.kind}: ${desc}`],
    ["Source", a ? a.source : s.display.source],
    s.display.rotation && !a && ["Rotation", rotationSummary(s.display.rotation)],
    ["Updated", new Date(s.display.updated_at * 1000).toLocaleTimeString()],
    ["Serial", `${ser.target} · ${ser.baudrate} 8N1 · ${ser.packets_sent} pkts · queue ${ser.queue_depth}`],
    ser.last_error && ["Serial error", ser.last_error],
    ["MQTT", m.enabled ? `${m.host}:${m.port} · ${m.messages_received} msgs` : "disabled"],
    m.last_error && ["MQTT error", m.last_error],
    ["Weather", weatherSummary(s.weather)],
    ["Saved data", s.storage?.db_path],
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
  sch.syncFromStatus(s.playlists);
  renderRecent(s.recent || []);
  renderWeather(s.weather);
  renderTiming(s.timing);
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


// ------------------------------------------------------------------ content builders
const EVENTS = [
  ["Christmas", "12-25"], ["New Year", "01-01"], ["Valentine's Day", "02-14"],
  ["St. Patrick's Day", "03-17"], ["Independence Day", "07-04"], ["Halloween", "10-31"],
];
const DW_ITEMS = [
  ["date", "Date"], ["forecast", "Today's forecast"], ["now", "Current temperature"],
  ["hilo", "High / low"], ["conditions", "Conditions only"], ["datetemp", "Date + temperature"], ["none", "(nothing)"],
];
const DATE_FMTS = ["%a %b %-d", "%A, %B %-d", "%a %m/%d", "%m/%d/%Y", "%b %-d, %Y", "%A"];

const contentType = () => document.querySelector("input[name=ctype]:checked").value;
function setContentType(v) {
  document.querySelector(`input[name=ctype][value=${v}]`).checked = true;
  $("panel-countdown").classList.toggle("hidden", v !== "countdown");
  $("panel-datewx").classList.toggle("hidden", v !== "datewx");
}

function nextOccurrence(mmdd) {
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const [m, d] = mmdd.split("-").map(Number);
  let y = now.getFullYear();
  if (new Date(y, m - 1, d) < today) y++;
  return `${y}-${mmdd}`;
}

function setLayout(v) {
  document.querySelector(`input[name=layout][value=${v}]`).checked = true;
}

function buildCountdown() {
  const date = $("cd-date").value;
  if (!date) return;
  const name = $("cd-name").value.trim() || "the big day";
  const arg = $("cd-yearly").checked ? date.slice(5) : date;
  const n = `{days_until:${arg}}`, label = `{days_label:${arg}}`;
  $("text1").value = {
    until: `${n} ${label} until ${name}`,
    to: `${n} ${label} to ${name}`,
    in: `${name} in ${n} ${label}`,
    number: n,
  }[$("cd-style").value];
  setLayout("single");
  onEdit();
}

function buildDateWx() {
  const fmt = $("dw-datefmt").value;
  const item = (k) => ({
    date: `{date:${fmt}}`, forecast: "{forecast}", now: "Now {temp}{unit}", hilo: "Hi {high} Lo {low}",
    conditions: "{conditions}", datetemp: `{date:${fmt}} {temp}{unit}`, none: "",
  })[k];
  const l1 = item($("dw-line1").value), l2 = item($("dw-line2").value);
  if (l1 && l2) {
    setLayout("double");
    $("text1").value = l1;
    $("text2").value = l2;
  } else {
    setLayout("single");
    $("text1").value = l1 || l2;
  }
  onEdit();
}

async function setupBuilders() {
  // countdown
  const quick = $("cd-quick");
  for (const [name, mmdd] of EVENTS) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = name;
    b.onclick = () => {
      $("cd-name").value = name;
      $("cd-date").value = nextOccurrence(mmdd);
      $("cd-yearly").checked = true;
      buildCountdown();
    };
    quick.append(b);
  }
  $("cd-date").value = nextOccurrence("12-25");
  for (const id of ["cd-name", "cd-date", "cd-style", "cd-yearly"]) {
    $(id).addEventListener(id === "cd-name" ? "input" : "change", buildCountdown);
  }

  // date & weather
  for (const sel of [$("dw-line1"), $("dw-line2")]) for (const [v, l] of DW_ITEMS) sel.append(new Option(l, v));
  $("dw-line1").value = "date";
  $("dw-line2").value = "forecast";
  // example labels computed by the Pi so they match what the sign will show
  let examples = DATE_FMTS;
  try {
    examples = (await api("POST", "/api/resolve", { texts: DATE_FMTS.map((f) => `{date:${f}}`) })).texts;
  } catch { /* fall back to raw formats */ }
  DATE_FMTS.forEach((f, i) => $("dw-datefmt").append(new Option(examples[i], f)));
  for (const id of ["dw-line1", "dw-line2", "dw-datefmt"]) $(id).addEventListener("change", buildDateWx);

  document.querySelectorAll("input[name=ctype]").forEach((r) =>
    r.addEventListener("change", (e) => {
      setContentType(e.target.value);
      if (e.target.value === "countdown") buildCountdown();
      if (e.target.value === "datewx") buildDateWx();
    }));

  $("btn-wx-set").onclick = (e) => {
    const query = $("wx-query").value.trim();
    if (!query) return toast("Enter a city, ZIP/postcode or lat,lon", true);
    withBusy(e.target, async () => {
      const w = await api("PUT", "/api/weather/location", { query, units: $("wx-units").value });
      toast(w.error ? `Location set, but ${w.error}` : `Weather location: ${w.location.name}`, !!w.error);
      $("wx-query").value = "";
      await refreshStatus();
      updateEditorPreview();
    });
  };
}

function weatherSummary(w) {
  if (!w?.enabled) return "disabled";
  if (!w.location) return "no location set";
  const d = w.data;
  const base = w.location.name;
  if (!d) return `${base} · ${w.error || "loading…"}`;
  return `${base} · ${d.conditions}, Hi ${d.high} Lo ${d.low}, now ${d.temp}${d.unit}` +
    (w.error ? ` · ${w.error}` : "");
}

let wxUnitsInit = false;
function renderWeather(w) {
  if (!w) return;
  if (!wxUnitsInit) { $("wx-units").value = w.units; wxUnitsInit = true; }
  let text;
  if (!w.enabled) text = "Weather is disabled in config.yaml (weather.enabled).";
  else if (!w.location) text = "No location set yet. Weather values show \"--\" until you set one.";
  else {
    const d = w.data;
    const when = d ? ` · updated ${new Date(d.updated_at * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : "";
    text = `📍 ${weatherSummary(w)}${when}`;
  }
  $("wx-info").textContent = text;
  $("wx-query").placeholder = w.location ? `Currently: ${w.location.name}` : "City, ZIP/postcode, or lat,lon";
}

// ------------------------------------------------------------------ autosave (draft on the Pi)
// The editor, playlist and alert fields are saved on the Pi as you work, so a
// reload, reboot or update never loses them, and any device sees the same draft.
let draftTimer = null, draftReady = false, restoringDraft = false, pendingEditId = null;

function collectDraft() {
  const v = (id) => $(id).value;
  return {
    v: 1,
    ctype: contentType(), layout: layout(),
    text1: v("text1"), text2: v("text2"),
    color: v("color"), color2: v("color2"), font: v("font"), mode: v("mode"), special: v("special"),
    playlist, plSeconds: v("pl-seconds"),
    alert: { text: v("a-text"), seconds: v("a-seconds"), color: v("a-color"), mode: v("a-mode") },
    countdown: { name: v("cd-name"), date: v("cd-date"), style: v("cd-style"), yearly: $("cd-yearly").checked },
    datewx: { line1: v("dw-line1"), line2: v("dw-line2"), datefmt: v("dw-datefmt") },
    iconPicker: gfx.pickerDraft(),
    iconEditor: gfx.iconEditorDraft(),
    animBuilder: ab.builderDraft(),
    schedule: sch.draft(),
    tab: currentTab,
    editingPresetId: editingPreset?.id ?? null,
    editingPageIndex: editingPage ? playlist.indexOf(editingPage) : null,
    saved_at: Date.now(),
  };
}

function setDraftStatus(text, err = false) {
  const el = $("draft-status");
  el.textContent = text;
  el.classList.toggle("err", err);
}

function scheduleDraftSave() {
  if (!draftReady || restoringDraft) return;
  setDraftStatus("Saving…");
  clearTimeout(draftTimer);
  draftTimer = setTimeout(saveDraft, 600);
}

async function saveDraft() {
  draftTimer = null;
  try {
    await api("PUT", "/api/draft", collectDraft());
    setDraftStatus("✓ Saved on the Pi");
  } catch (e) {
    setDraftStatus(`Not saved: ${e.message}`, true);
  }
}

// Save immediately if the tab is closed/reloaded while a save is pending.
function flushDraft() {
  if (!draftTimer) return;
  clearTimeout(draftTimer);
  draftTimer = null;
  fetch("/api/draft", {
    method: "PUT", keepalive: true,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(collectDraft()),
  }).catch(() => {});
}
window.addEventListener("pagehide", flushDraft);
document.addEventListener("visibilitychange", () => document.visibilityState === "hidden" && flushDraft());
// Any field edited by hand (text, selects, playlist seconds, alert, builders) autosaves.
document.addEventListener("input", (e) => e.target.closest("main") && e.target.id !== "restore-file" && scheduleDraftSave());
document.addEventListener("change", (e) => e.target.closest("main") && e.target.id !== "restore-file" && scheduleDraftSave());

function applyDraft(d) {
  restoringDraft = true;
  try {
    const set = (id, val) => { if (val !== undefined && val !== null) $(id).value = val; };
    for (const k of ["text1", "text2", "color", "color2", "font", "mode", "special"]) set(k, d[k]);
    if (d.layout) setLayout(d.layout);
    if (d.countdown) {
      set("cd-name", d.countdown.name); set("cd-date", d.countdown.date); set("cd-style", d.countdown.style);
      $("cd-yearly").checked = d.countdown.yearly !== false;
    }
    if (d.datewx) { set("dw-line1", d.datewx.line1); set("dw-line2", d.datewx.line2); set("dw-datefmt", d.datewx.datefmt); }
    setContentType(["text", "countdown", "datewx"].includes(d.ctype) ? d.ctype : "text");
    if (Array.isArray(d.playlist)) playlist = d.playlist;
    gfx.applyPickerDraft(d.iconPicker);
    gfx.applyIconEditorDraft(d.iconEditor);
    ab.applyBuilderDraft(d.animBuilder);
    sch.applyDraft(d.schedule);
    // a link to #graphics / #messages wins over the saved tab
    const hashTab = location.hash.slice(1);
    setTab(["messages", "graphics"].includes(hashTab) ? hashTab : d.tab, { save: false });
    editingPage = Number.isInteger(d.editingPageIndex) ? playlist[d.editingPageIndex] ?? null : null;
    set("pl-seconds", d.plSeconds);
    if (d.alert) {
      set("a-text", d.alert.text); set("a-color", d.alert.color); set("a-mode", d.alert.mode);
      if (d.alert.seconds) { set("a-seconds", d.alert.seconds); $("a-seconds").dataset.init = 1; }
    }
    pendingEditId = d.editingPresetId ?? null;
    syncFormVisibility();
    renderPlaylist();
  } finally {
    restoringDraft = false;
  }
}

async function loadDraft() {
  try {
    const d = await api("GET", "/api/draft");
    if (d && Object.keys(d).length) {
      applyDraft(d);
      setDraftStatus("✓ Restored from the Pi");
    }
  } catch (e) {
    setDraftStatus(`Couldn't load saved draft: ${e.message}`, true);
  }
  draftReady = true;
}

// ------------------------------------------------------------------ recent messages
let lastRecentJson = "";
function renderRecent(items) {
  // resume "Editing <preset>" from the saved draft once presets are known
  if (pendingEditId != null && lastStatus?.presets) {
    const p = lastStatus.presets.find((x) => x.id === pendingEditId);
    pendingEditId = null;
    if (p) { restoringDraft = true; setEditing(p); restoringDraft = false; }
  }
  const json = JSON.stringify(items);
  if (json === lastRecentJson) return;
  lastRecentJson = json;
  const ul = $("recent");
  ul.innerHTML = "";
  if (!items.length) {
    ul.innerHTML = '<li class="empty">Messages you send show up here</li>';
    return;
  }
  for (const item of items) {
    const req = item.request;
    const li = document.createElement("li");
    li.innerHTML = `<span class="swatch"></span><div class="grow"><div class="meta"></div><div class="meta when"></div></div>
      <button type="button" class="small-btn primary">Show</button>
      <button type="button" class="small-btn">Edit</button>
      <button type="button" class="small-btn ghost" title="Save as preset">★</button>`;
    li.querySelector(".swatch").style.background = cssOf(req.color || req.pages?.[0]?.color || defaults().color);
    li.querySelector(".meta").textContent = summarize(req);
    const when = new Date(item.ts * 1000);
    li.querySelector(".when").textContent = when.toDateString() === new Date().toDateString()
      ? when.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
      : when.toLocaleDateString([], { month: "short", day: "numeric" });
    const [show, editBtn, star] = li.querySelectorAll("button");
    show.onclick = (e) => send(structuredClone(req), e.target);
    editBtn.onclick = () => {
      setEditing(null);
      playlist = [];
      renderPlaylist();
      loadRequest(structuredClone(req));
      document.querySelector("input[name=pvsrc][value=editor]").checked = true;
      previewSource = "editor";
      updateEditorPreview();
      $("text1").focus();
    };
    star.onclick = (e) => {
      const name = prompt("Save as preset named:");
      if (!name) return;
      withBusy(e.target, async () => {
        await api("POST", "/api/presets", { name, request: req });
        toast(`Saved preset "${name}"`);
        refreshStatus();
      });
    };
    ul.append(li);
  }
}

$("btn-clearrecent").onclick = (e) => {
  if (!confirm("Clear the list of recent messages? Presets are not affected.")) return;
  withBusy(e.target, async () => { await api("DELETE", "/api/recent"); refreshStatus(); });
};

// ------------------------------------------------------------------ backup / restore
$("restore-file").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  let data;
  try {
    data = JSON.parse(await file.text());
  } catch {
    return toast("That file isn't a valid backup (not JSON)", true);
  }
  const n = data.presets?.length ?? 0;
  if (!confirm(`Restore ${n} preset${n === 1 ? "" : "s"}, the message editor and recent messages from this backup?\nPresets with the same name are replaced.`)) return;
  try {
    const r = await api("POST", "/api/backup", data);
    lastPresetsJson = lastRecentJson = "";
    draftReady = false;
    await loadDraft();
    await refreshStatus();
    updateEditorPreview();
    toast(`Restored ${r.presets} preset${r.presets === 1 ? "" : "s"} and ${r.recent} recent message${r.recent === 1 ? "" : "s"}`);
  } catch (err) {
    toast(`Restore failed: ${err.message}`, true);
  }
});
document.querySelector("label.btn[tabindex]").addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("restore-file").click(); }
});

renderPlaylist();
init().catch((e) => toast(`Failed to load: ${e.message}`, true));
