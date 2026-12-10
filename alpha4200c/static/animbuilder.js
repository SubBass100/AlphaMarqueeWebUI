// Animation builder: frames drawn on the 200x16 sign (or a smaller area),
// saved as alpha-anim documents (docs/animation-format.md) and played by the
// sign from picture files. See DisplayManager._anim_segments for playback.

import { PixelEditor, blank, drawLed, resize, toolbar } from "./pixeleditor.js";
import { animLine } from "./preview.js";
import { exportJson, imageImportBox, importBox } from "./graphics.js";

const $ = (id) => document.getElementById(id);
const SIGN_W = 200, SIGN_H = 16, MAX_FRAMES = 64;
let ctx; // { api, toast, cat, scheduleDraftSave, showPreview, addPage, send, onLibrary }
let ed;

// ------------------------------------------------------------------ state
const st = {
  name: "", w: SIGN_W, h: SIGN_H, x: 0, y: 0,
  frames: [{ rows: blank(SIGN_W, SIGN_H), delay_ms: 200 }], cur: 0,
  loop: true, times: 1, holdLast: 10, text: [], editingId: null, onion: true,
};

export const anims = { list: [], docs: new Map() }; // summaries; id -> {updated_at, data}

export function docFromState() {
  const d = {
    format: "alpha-anim", version: 1, kind: "animation", name: st.name.trim() || undefined,
    width: st.w, height: st.h, x: st.x, y: st.y, default_delay_ms: 200,
    repeat: st.loop ? 0 : st.times,
    frames: st.frames.map((f) => ({ delay_ms: f.delay_ms, rows: f.rows })),
  };
  if (!st.loop) d.hold_last_ms = Math.round(st.holdLast * 1000);
  if (st.text.length) d.text = st.text.map((t) => ({ ...t }));
  return d;
}

function loadNormalized(n, { id = null, name } = {}) {
  st.w = n.width; st.h = n.height; st.x = n.x || 0; st.y = n.y || 0;
  st.frames = n.frames.map((f) => ({ rows: f.rows, delay_ms: f.delay_ms }));
  st.cur = 0;
  st.loop = !n.repeat;
  st.times = n.repeat || 1;
  st.holdLast = n.hold_last_ms ? n.hold_last_ms / 1000 : 10;
  st.text = (n.text || []).map((t) => ({ ...t }));
  st.name = name ?? n.name ?? st.name;
  st.editingId = id;
  syncAll();
}

// ------------------------------------------------------------------ rendering
function syncFields() {
  $("ab-name").value = st.name;
  const full = st.w === SIGN_W && st.h === SIGN_H && !st.x && !st.y;
  $("ab-area").value = full ? "full" : "custom";
  for (const k of ["w", "h", "x", "y"]) { $(`ab-${k}`).value = st[k]; $(`ab-${k}`).disabled = full; }
  $("ab-loop").value = st.loop ? "loop" : "times";
  $("ab-times").value = st.times;
  $("ab-holdlast").value = st.holdLast;
  $("ab-times-row").classList.toggle("hidden", st.loop);
  $("ab-onion").checked = st.onion;
  $("ab-delay").value = st.frames[st.cur].delay_ms;
  $("ab-save").textContent = st.editingId ? "Update animation" : "Save animation";
  $("ab-editing").textContent = st.editingId ? `Editing “${st.name}”. Update changes it everywhere it's used.` : "";
}

function loadFrame() {
  ed.onion = st.onion && st.cur > 0 ? st.frames[st.cur - 1].rows : null;
  ed.setRows(st.frames[st.cur].rows, { silent: true });
  $("ab-delay").value = st.frames[st.cur].delay_ms;
  $("ab-frame-no").textContent = `Frame ${st.cur + 1} of ${st.frames.length}`;
}

function renderStrip() {
  const strip = $("ab-strip");
  strip.innerHTML = "";
  const pitch = Math.max(1, Math.min(3, Math.floor(120 / st.w))) || 1;
  st.frames.forEach((f, i) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "ab-thumb" + (i === st.cur ? " current" : "");
    b.title = `Frame ${i + 1}: ${f.delay_ms} ms`;
    const cv = document.createElement("canvas");
    drawLed(cv, f.rows, { pitch: st.w > 60 ? 1 : pitch });
    const cap = document.createElement("span");
    cap.textContent = `${i + 1} · ${f.delay_ms}ms`;
    b.append(cv, cap);
    b.onclick = () => { st.cur = i; loadFrame(); renderStrip(); changed(false); };
    strip.append(b);
  });
}

function renderText() {
  const box = $("ab-text");
  box.innerHTML = "";
  if (!st.text.length) {
    box.innerHTML = '<p class="muted small">No text. “Over” text is drawn into the frames by the Pi; ' +
      "“beside” text is the sign's own text next to a smaller picture.</p>";
  }
  st.text.forEach((t, i) => {
    const row = document.createElement("div");
    row.className = "ab-textrow";
    row.innerHTML = `
      <input class="t-text" type="text" maxlength="200" placeholder="text" aria-label="Text ${i + 1}">
      <label>x <input class="t-x" type="number" min="-200" max="200"></label>
      <label>y <input class="t-y" type="number" min="-16" max="16"></label>
      <select class="t-color" aria-label="Colour"><option>red</option><option>green</option><option>amber</option></select>
      <select class="t-font" aria-label="Font"><option>5high</option><option>7high</option><option>10high</option></select>
      <select class="t-mode" aria-label="Kind"><option value="over">over picture</option><option value="area">beside picture</option></select>
      <button type="button" class="small-btn ghost" title="Remove this text">✕</button>`;
    const q = (s) => row.querySelector(s);
    q(".t-text").value = t.text; q(".t-x").value = t.x; q(".t-y").value = t.y;
    q(".t-color").value = t.color; q(".t-font").value = t.font; q(".t-mode").value = t.mode;
    const upd = () => {
      Object.assign(t, {
        text: q(".t-text").value, x: parseInt(q(".t-x").value, 10) || 0, y: parseInt(q(".t-y").value, 10) || 0,
        color: q(".t-color").value, font: q(".t-font").value, mode: q(".t-mode").value,
      });
      changed();
    };
    row.querySelectorAll("input,select").forEach((el) => el.addEventListener("input", upd));
    q("button").onclick = () => { st.text.splice(i, 1); renderText(); changed(); };
    box.append(row);
  });
}

function syncAll() {
  if (ed.width !== st.w || ed.height !== st.h) ed.setRows(blank(st.w, st.h), { silent: true });
  syncFields();
  loadFrame();
  renderStrip();
  renderText();
  changed();
}

// ------------------------------------------------------------------ report (server check)
let reportTimer = null, reportSeq = 0;
function changed(report = true) {
  ctx.scheduleDraftSave();
  ctx.onEdit?.();
  if (!report) return;
  clearTimeout(reportTimer);
  reportTimer = setTimeout(checkOnServer, 700);
}

async function checkOnServer() {
  const seq = ++reportSeq;
  let r;
  try { r = await ctx.api("POST", "/api/graphics/validate", docFromState()); } catch (e) { return; }
  if (seq !== reportSeq) return;
  const el = $("ab-report");
  el.innerHTML = "";
  const add = (text, cls) => { const p = document.createElement("div"); p.className = cls; p.textContent = text; el.append(p); };
  if (!r.ok) { for (const e of r.errors) add(e.message, "err"); return; }
  const s = r.sign, stt = r.stats;
  if (!s) return;
  for (const e of s.errors) add(`✕ ${e}`, "err");
  if (s.fits) {
    add(`✓ Fits: ${s.distinct_frames} different frame${s.distinct_frames === 1 ? "" : "s"} of ${s.pool} animation files ` +
      `(${s.picture} each). Upload ≈ ${s.upload_seconds} s, only when frames change. ` +
      `One cycle ≈ ${s.cycle_seconds} s on the sign (${(stt.cycle_ms / 1000).toFixed(2)} s asked). ` +
      `${s.pages} pages, ${s.text_bytes} bytes of TEXT.`, "ok");
  }
  for (const w of [...(r.warnings || []).map((x) => x.message || x), ...s.warnings]) add(`⚠ ${w}`, "warn");
}

// ------------------------------------------------------------------ frames
function frameOp(op) {
  const f = st.frames;
  const cur = f[st.cur];
  if (op === "add" || op === "dup") {
    if (f.length >= MAX_FRAMES) return ctx.toast(`At most ${MAX_FRAMES} frames`, true);
    const nf = { rows: op === "dup" ? [...cur.rows] : blank(st.w, st.h), delay_ms: cur.delay_ms };
    f.splice(st.cur + 1, 0, nf);
    st.cur++;
  } else if (op === "remove") {
    if (f.length === 1) { cur.rows = blank(st.w, st.h); }
    else { f.splice(st.cur, 1); st.cur = Math.min(st.cur, f.length - 1); }
  } else if (op === "left" && st.cur > 0) {
    [f[st.cur - 1], f[st.cur]] = [f[st.cur], f[st.cur - 1]]; st.cur--;
  } else if (op === "right" && st.cur < f.length - 1) {
    [f[st.cur + 1], f[st.cur]] = [f[st.cur], f[st.cur + 1]]; st.cur++;
  }
  loadFrame();
  renderStrip();
  changed();
}

function setArea() {
  const full = $("ab-area").value === "full";
  const n = (id, lo, hi) => Math.max(lo, Math.min(hi, parseInt($(id).value, 10) || 0));
  let w = full ? SIGN_W : n("ab-w", 1, SIGN_W), h = full ? SIGN_H : n("ab-h", 1, SIGN_H);
  let x = full ? 0 : n("ab-x", 0, SIGN_W - 1), y = full ? 0 : n("ab-y", 0, SIGN_H - 1);
  w = Math.min(w, SIGN_W - x); h = Math.min(h, SIGN_H - y);
  if (w !== st.w || h !== st.h) for (const f of st.frames) f.rows = resize(f.rows, w, h);
  Object.assign(st, { w, h, x, y });
  syncAll();
}

// ------------------------------------------------------------------ save / list
function showErrors(e) {
  const el = $("ab-report");
  el.innerHTML = "";
  const errs = e.detail?.errors || [{ message: e.message }];
  for (const x of errs) { const p = document.createElement("div"); p.className = "err"; p.textContent = x.message; el.append(p); }
}

async function save() {
  if (!st.name.trim()) { ctx.toast("Give the animation a name", true); $("ab-name").focus(); return null; }
  try {
    const g = st.editingId
      ? await ctx.api("PUT", `/api/animations/${st.editingId}`, docFromState())
      : await ctx.api("POST", "/api/animations", docFromState());
    st.editingId = g.id; st.name = g.name;
    syncFields();
    await loadAnimations();
    ctx.toast(`Animation “${g.name}” saved`);
    ctx.scheduleDraftSave();
    return g;
  } catch (e) { showErrors(e); ctx.toast(e.message, true); return null; }
}

export async function loadAnimations() {
  try { anims.list = await ctx.api("GET", "/api/animations"); } catch { anims.list = []; }
  renderList();
  ctx.onLibrary?.();
}

async function fullDoc(id) {
  const g = await ctx.api("GET", `/api/animations/${id}`);
  anims.docs.set(g.id, { updated_at: g.updated_at, data: g.data });
  return g;
}

function renderList() {
  const ul = $("anim-list");
  if (!ul) return;
  ul.innerHTML = "";
  if (!anims.list.length) {
    ul.innerHTML = '<li class="empty">No animations yet. Build one below, or import a file.</li>';
    return;
  }
  for (const a of anims.list) {
    const li = document.createElement("li");
    if (a.id === st.editingId) li.classList.add("editing-row");
    const cv = document.createElement("canvas");
    drawLed(cv, a.thumb, { pitch: a.width > 60 ? 1 : 2 });
    const name = document.createElement("span");
    name.className = "grow";
    name.textContent = `${a.name} · ${a.frames} frame${a.frames === 1 ? "" : "s"} · ${a.width}×${a.height}` +
      (a.repeat ? ` · ×${a.repeat}` : " · loops");
    const mk = (label, title, fn, cls = "small-btn") => {
      const b = document.createElement("button");
      b.type = "button"; b.className = cls; b.textContent = label; b.title = title; b.onclick = fn;
      return b;
    };
    li.append(cv, name,
      mk("Show", "Show it on the sign now", (e) => ctx.send({ anim: String(a.id) }, e.target)),
      mk("+ Playlist", "Add it as a playlist page", () => ctx.addPage({ anim: String(a.id), text: "", mode: "hold", position: "middle" })),
      mk("Edit", "Load into the animation builder", () => editAnimation(a.id)),
      mk("Export", "Download as alpha-anim JSON", async () => {
        exportJson(await ctx.api("GET", `/api/animations/${a.id}/export`), a.name);
      }, "small-btn ghost"),
      mk("✕", "Delete", async () => {
        if (!confirm(`Delete animation “${a.name}”? Playlist pages that use it will show nothing.`)) return;
        await ctx.api("DELETE", `/api/animations/${a.id}`);
        if (st.editingId === a.id) { st.editingId = null; syncFields(); }
        await loadAnimations();
      }, "small-btn ghost"));
    ul.append(li);
  }
}

export async function editAnimation(ref) {
  const a = findAnim(ref);
  if (!a) return ctx.toast("That animation no longer exists", true);
  const g = await fullDoc(a.id);
  loadNormalized(g.data, { id: g.id, name: g.name });
  renderList();
  $("anim-card").scrollIntoView({ behavior: "smooth", block: "start" });
}

export function findAnim(ref) {
  if (ref == null || ref === "") return null;
  const s = String(ref);
  return anims.list.find((a) => String(a.id) === s) || anims.list.find((a) => a.name.toLowerCase() === s.toLowerCase());
}

export const animLabel = (ref) => findAnim(ref)?.name || `#${ref}`;

/** Fetch the full frames of these animations (for an accurate preview). */
export async function prefetch(refs) {
  await Promise.all(refs.map(findAnim).filter(Boolean).map((a) => {
    const c = anims.docs.get(a.id);
    return c && c.updated_at === a.updated_at ? null : fullDoc(a.id).catch(() => {});
  }));
}

// Preview line for a playlist/sign page with `anim` (frames fetched once, then cached).
const fetching = new Set();
export function previewLine(ref, mode) {
  const a = findAnim(ref);
  if (!a) return null;
  const cached = anims.docs.get(a.id);
  if (cached && cached.updated_at === a.updated_at) return animLine(cached.data, ctx.cat, { mode });
  if (!fetching.has(a.id)) {
    fetching.add(a.id);
    fullDoc(a.id).then(() => ctx.onLibrary?.()).catch(() => {}).finally(() => fetching.delete(a.id));
  }
  return animLine({ width: a.width, height: a.height, x: a.x, y: a.y, frames: [{ rows: a.thumb, delay_ms: 1000 }] },
    ctx.cat, { mode });
}

// ------------------------------------------------------------------ draft
export const builderDraft = () => ({ ...st, frames: st.frames, text: st.text });
export function applyBuilderDraft(d) {
  if (!d || !Array.isArray(d.frames) || !d.frames.length) return;
  Object.assign(st, {
    name: d.name || "", w: d.w || SIGN_W, h: d.h || SIGN_H, x: d.x || 0, y: d.y || 0,
    frames: d.frames.map((f) => ({ rows: resize(f.rows, d.w || SIGN_W, d.h || SIGN_H), delay_ms: f.delay_ms || 200 })),
    cur: Math.min(d.cur || 0, d.frames.length - 1), loop: d.loop !== false, times: d.times || 1,
    holdLast: d.holdLast || 10, text: Array.isArray(d.text) ? d.text : [], onion: d.onion !== false,
    editingId: anims.list.some((a) => a.id === d.editingId) ? d.editingId : null,
  });
  syncAll();
  renderList();
}

// ------------------------------------------------------------------ setup
export async function setupAnimations(context) {
  ctx = context;
  ed = new PixelEditor($("ab-canvas"), {
    width: st.w, height: st.h, maxCell: 18, minCell: 3,
    onchange: () => { st.frames[st.cur].rows = ed.rows(); renderStrip(); changed(); },
  });
  const tb = toolbar(ed);
  $("ab-tools").append(tb.el);
  $("ab-onion").onchange = () => { st.onion = $("ab-onion").checked; loadFrame(); changed(false); };
  $("ab-name").addEventListener("input", () => { st.name = $("ab-name").value; changed(false); });
  for (const id of ["ab-area", "ab-w", "ab-h", "ab-x", "ab-y"]) $(id).addEventListener("change", setArea);
  $("ab-add").onclick = () => frameOp("add");
  $("ab-dup").onclick = () => frameOp("dup");
  $("ab-remove").onclick = () => frameOp("remove");
  $("ab-left").onclick = () => frameOp("left");
  $("ab-right").onclick = () => frameOp("right");
  $("ab-delay").addEventListener("change", () => {
    st.frames[st.cur].delay_ms = Math.max(10, Math.min(600000, parseInt($("ab-delay").value, 10) || 200));
    $("ab-delay").value = st.frames[st.cur].delay_ms;
    renderStrip(); changed();
  });
  $("ab-delay-all").onclick = () => {
    const d = st.frames[st.cur].delay_ms;
    for (const f of st.frames) f.delay_ms = d;
    renderStrip(); changed();
  };
  $("ab-loop").onchange = () => { st.loop = $("ab-loop").value === "loop"; syncFields(); changed(); };
  $("ab-times").addEventListener("change", () => { st.times = Math.max(1, Math.min(100, parseInt($("ab-times").value, 10) || 1)); syncFields(); changed(); });
  $("ab-holdlast").addEventListener("change", () => { st.holdLast = Math.max(1, Math.min(3600, parseFloat($("ab-holdlast").value) || 10)); syncFields(); changed(); });
  $("ab-text-over").onclick = () => { st.text.push({ text: "HI", x: st.x + 1, y: st.y + 1, color: "amber", font: "7high", mode: "over" }); renderText(); changed(); };
  $("ab-text-area").onclick = () => {
    if (st.text.some((t) => t.mode === "area")) return ctx.toast("Only one text can go beside the picture", true);
    // the sign's own text needs room: a full-width picture is narrowed first
    if ($("ab-area").value === "full") { $("ab-area").value = "custom"; $("ab-w").value = 32; setArea(); }
    st.text.push({ text: "HI", x: Math.min(199, st.x + st.w + 2), y: 4, color: "amber", font: "7high", mode: "area" });
    renderText(); changed();
  };
  $("ab-play").onclick = () => ctx.showPreview([{ lines: [animLine(docFromState(), ctx.cat)] }]);
  $("ab-save").onclick = () => save();
  $("ab-new").onclick = () => {
    if (!confirm("Start a new, empty animation? (Saved animations are kept.)")) return;
    Object.assign(st, { name: "", w: SIGN_W, h: SIGN_H, x: 0, y: 0, frames: [{ rows: blank(SIGN_W, SIGN_H), delay_ms: 200 }],
      cur: 0, loop: true, times: 1, holdLast: 10, text: [], editingId: null });
    syncAll(); renderList();
  };
  $("ab-show").onclick = async (e) => { const g = await save(); if (g) ctx.send({ anim: String(g.id) }, e.target); };
  $("ab-playlist").onclick = async () => {
    const g = await save();
    if (g) ctx.addPage({ anim: String(g.id), text: "", mode: "hold", position: "middle" });
  };
  importBox($("ab-io"), {
    kinds: ["animation"],
    onLoad: (r) => loadNormalized(r.normalized, { id: null }),
    onExport: () => exportJson(docFromState(), st.name || "animation"),
  });
  const img = imageImportBox($("ab-img"), {
    target: () => ({ kind: "animation", width: st.w, height: st.h, x: st.x, y: st.y }),
    onUse: (r) => {
      if (st.frames.length > 1 || st.frames[0].rows.some((row) => /[RGA]/.test(row))) {
        if (!confirm("Replace the frames in the builder with the image's frames?")) return;
      }
      st.frames = r.normalized.frames.map((f) => ({ rows: f.rows, delay_ms: f.delay_ms }));
      st.cur = 0;
      syncAll();
    },
    label: "Import a GIF / PNG into the current area",
  });
  for (const id of ["ab-area", "ab-w", "ab-h", "ab-x", "ab-y"]) $(id).addEventListener("change", img.refresh);
  await loadAnimations();
  syncAll();
}
