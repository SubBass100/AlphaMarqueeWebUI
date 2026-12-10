// Icons (and, further down, animations) for the dashboard.
// Everything here is plain ES modules; no build step.

import { PixelEditor, blank, drawLed, resize, toolbar } from "./pixeleditor.js";

const $ = (id) => document.getElementById(id);
let ctx; // { api, toast, scheduleDraftSave, onLibrary, getStatus }

// ------------------------------------------------------------------ library
export const lib = { builtin: [], saved: [] };

export async function loadLibrary() {
  const [builtin, saved] = await Promise.all([ctx.api("GET", "/api/icons/builtin"), ctx.api("GET", "/api/icons")]);
  lib.builtin = builtin;
  lib.saved = saved;
  fillIconSelect($("icon"));
  renderIconList();
  ctx.onLibrary?.();
}

/** Mirror of GraphicsLibrary.icon: saved icon (id or name) first, then built-in. */
export function iconRows(ref, size, band = "middle") {
  if (!ref) return null;
  const s = String(ref);
  const saved = lib.saved.find((g) => String(g.id) === s) || lib.saved.find((g) => g.name.toLowerCase() === s.toLowerCase());
  if (saved) return saved.data.rows;
  const name = s.toLowerCase().replace(/^builtin:/, "");
  const b = lib.builtin.find((x) => x.name === name);
  if (!b) return null;
  const sz = [16, 8, 7].includes(Number(size)) ? Number(size) : band === "top" || band === "bottom" ? 8 : 16;
  return b.sizes[String(sz)];
}

export function iconLabel(ref) {
  if (!ref) return "";
  const s = String(ref);
  const saved = lib.saved.find((g) => String(g.id) === s);
  if (saved) return saved.name;
  const b = lib.builtin.find((x) => x.name === s.replace(/^builtin:/, ""));
  return b ? b.label : s;
}

function fillIconSelect(sel) {
  const keep = sel.value;
  sel.innerHTML = "";
  sel.append(new Option("(none)", ""));
  const gb = document.createElement("optgroup");
  gb.label = "Built-in";
  for (const b of lib.builtin) gb.append(new Option(b.label, `builtin:${b.name}`));
  sel.append(gb);
  if (lib.saved.length) {
    const gs = document.createElement("optgroup");
    gs.label = "My icons";
    for (const g of lib.saved) {
      const r = g.data.rows;
      gs.append(new Option(`${g.name} (${r[0].length}×${r.length})`, String(g.id)));
    }
    sel.append(gs);
  }
  if ([...sel.options].some((o) => o.value === keep)) sel.value = keep;
}

// ------------------------------------------------------------------ message editor picker
/** Icon fields for a request, from the picker. */
export function pickerFields(double) {
  const ic = $("icon").value;
  if (!ic) return {};
  const out = { icon_pos: $("icon-pos").value };
  if (ic.startsWith("builtin:") && $("icon-size").value) out.icon_size = Number($("icon-size").value);
  if (double) {
    const lines = $("icon-lines").value;
    out.icon = lines !== "bottom" ? ic : null;
    out.icon2 = lines !== "top" ? ic : null;
  } else out.icon = ic;
  return out;
}

export function loadPicker(req) {
  const ic = req.icon || req.icon2 || "";
  const sel = $("icon");
  if (ic && ![...sel.options].some((o) => o.value === String(ic))) {
    // a name (MQTT/API) rather than an id: show it as-is
    sel.append(new Option(iconLabel(ic) || String(ic), String(ic)));
  }
  sel.value = ic ? String(ic) : "";
  $("icon-size").value = req.icon_size ? String(req.icon_size) : "";
  $("icon-pos").value = req.icon_pos || "left";
  $("icon-lines").value = req.icon && req.icon2 ? "both" : req.icon2 ? "bottom" : "top";
  syncPicker();
}

export function syncPicker(double = document.querySelector("input[name=layout]:checked")?.value === "double") {
  const ic = $("icon").value;
  $("icon-size").disabled = !ic || !ic.startsWith("builtin:");
  $("icon-pos").disabled = !ic;
  $("icon-lines").disabled = !ic;
  const rows = ic ? iconRows(ic, $("icon-size").value, double ? "top" : "middle") : null;
  const thumb = $("icon-thumb");
  thumb.classList.toggle("hidden", !rows);
  if (rows) drawLed(thumb, rows, { pitch: 3 });
}

export const pickerDraft = () => ({
  icon: $("icon").value, size: $("icon-size").value, pos: $("icon-pos").value, lines: $("icon-lines").value,
});
export function applyPickerDraft(d) {
  if (!d) return;
  if ([...$("icon").options].some((o) => o.value === d.icon)) $("icon").value = d.icon;
  $("icon-size").value = d.size ?? "";
  $("icon-pos").value = d.pos || "left";
  $("icon-lines").value = d.lines || "top";
  syncPicker();
}

// ------------------------------------------------------------------ icon editor
let iconEd, editingIconId = null;
const ieSize = () => Number(document.querySelector("input[name=ie-size]:checked").value);

function setIeSize(n) {
  document.querySelector(`input[name=ie-size][value="${n}"]`).checked = true;
}

function iconChanged() {
  drawLed($("ie-led"), iconEd.rows(), { pitch: 5 });
  ctx.scheduleDraftSave();
  ctx.onIconEdit?.();
}

function setEditing(id, name) {
  editingIconId = id;
  $("ie-editing").textContent = id ? `Editing “${name}”. Save updates it everywhere it's used.` : "";
  $("ie-save").textContent = id ? "Update icon" : "Save icon";
  renderIconList();
}

function renderIconList() {
  const ul = $("ie-list");
  if (!ul) return;
  ul.innerHTML = "";
  if (!lib.saved.length) {
    ul.innerHTML = '<li class="empty">No icons yet. Draw one above and press Save.</li>';
    return;
  }
  for (const g of lib.saved) {
    const li = document.createElement("li");
    if (g.id === editingIconId) li.classList.add("editing-row");
    const cv = document.createElement("canvas");
    drawLed(cv, g.data.rows, { pitch: 2 });
    const name = document.createElement("span");
    name.className = "grow";
    name.textContent = `${g.name} · ${g.data.rows[0].length}×${g.data.rows.length}`;
    const mk = (label, title, fn, cls = "small-btn") => {
      const b = document.createElement("button");
      b.type = "button"; b.className = cls; b.textContent = label; b.title = title; b.onclick = fn;
      return b;
    };
    li.append(cv, name,
      mk("Use", "Show this icon in the message editor", () => {
        $("icon").value = String(g.id); syncPicker(); ctx.onPick?.();
        $("compose").scrollIntoView({ behavior: "smooth", block: "start" });
      }),
      mk("Edit", "Load into the icon editor", () => {
        const r = g.data.rows;
        const sz = [16, 8, 7].includes(r.length) && r.length === r[0].length ? r.length : 16;
        setIeSize(sz);
        iconEd.setRows(resize(r, sz, sz));
        $("ie-name").value = g.name;
        setEditing(g.id, g.name);
      }),
      mk("Export", "Download as alpha-anim JSON", () => exportJson(iconDoc(g.name, g.data.rows), g.name), "small-btn ghost"),
      mk("✕", "Delete", async () => {
        if (!confirm(`Delete icon “${g.name}”? Messages that use it will show without it.`)) return;
        await ctx.api("DELETE", `/api/icons/${g.id}`);
        if (editingIconId === g.id) setEditing(null);
        await loadLibrary();
      }, "small-btn ghost"));
    ul.append(li);
  }
}

async function saveIcon() {
  const name = $("ie-name").value.trim();
  if (!name) { ctx.toast("Give the icon a name", true); $("ie-name").focus(); return; }
  const body = { name, rows: iconEd.rows() };
  const g = editingIconId
    ? await ctx.api("PUT", `/api/icons/${editingIconId}`, body)
    : await ctx.api("POST", "/api/icons", body);
  setEditing(g.id, g.name);
  await loadLibrary();
  ctx.toast(`Icon “${g.name}” saved`);
  return g;
}

export function setupIcons() {
  iconEd = new PixelEditor($("ie-canvas"), { width: 16, height: 16, maxCell: 20, onchange: iconChanged });
  $("ie-tools").append(toolbar(iconEd).el);
  for (const r of document.querySelectorAll("input[name=ie-size]"))
    r.addEventListener("change", () => { iconEd.setSize(ieSize(), ieSize()); });
  const bsel = $("ie-builtin");
  bsel.append(new Option("(choose…)", ""));
  for (const b of lib.builtin) bsel.append(new Option(b.label, b.name));
  bsel.onchange = () => {
    const b = lib.builtin.find((x) => x.name === bsel.value);
    if (b) { iconEd.setRows(b.sizes[String(ieSize())]); if (!$("ie-name").value) $("ie-name").value = `${b.label} copy`; }
    bsel.value = "";
  };
  $("ie-save").onclick = () => saveIcon().catch((e) => ctx.toast(e.message, true));
  $("ie-show").onclick = async (e) => {
    // saves first: the sign shows saved icons (by id) beside the message text
    const g = await saveIcon().catch((err) => { ctx.toast(err.message, true); return null; });
    if (!g) return;
    const text = $("text1").value.trim() || g.name;
    ctx.send({ text, icon: String(g.id), icon_size: ieSize() }, e.target);
  };
  $("ie-new").onclick = () => { iconEd.clear(); $("ie-name").value = ""; setEditing(null); };
  importBox($("ie-io"), {
    kinds: ["icon"],
    onLoad: loadIconResult,
    onExport: () => { const n = $("ie-name").value.trim() || "icon"; exportJson(iconDoc(n, iconEd.rows()), n); },
  });
  const iconImg = imageImportBox($("ie-img"), {
    target: () => ({ kind: "icon", width: ieSize(), height: ieSize() }),
    onUse: loadIconResult,
    label: "Make an icon from a picture (PNG / GIF)",
  });
  for (const r of document.querySelectorAll("input[name=ie-size]")) r.addEventListener("change", iconImg.refresh);
  iconChanged();
}

export const iconEditorDraft = () => ({ size: ieSize(), rows: iconEd.rows(), name: $("ie-name").value, editingId: editingIconId });
export function applyIconEditorDraft(d) {
  if (!d?.rows) return;
  const sz = [16, 8, 7].includes(d.size) ? d.size : 16;
  setIeSize(sz);
  iconEd.setRows(resize(d.rows, sz, sz), { silent: true });
  $("ie-name").value = d.name || "";
  const g = lib.saved.find((x) => x.id === d.editingId);
  setEditing(g ? g.id : null, g?.name);
  drawLed($("ie-led"), iconEd.rows(), { pitch: 5 });
}

// ------------------------------------------------------------------ alpha-anim JSON (see docs/animation-format.md)
export function iconDoc(name, rows) {
  return {
    format: "alpha-anim", version: 1, kind: "icon", name,
    width: rows[0].length, height: rows.length,
    palette: { ".": "off", R: "red", G: "green", A: "amber" },
    frames: [{ rows }],
  };
}

export function exportJson(doc, name) {
  const blob = new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${(name || doc.kind).replace(/[^\w.-]+/g, "_")}.alpha-anim.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// Import box: file picker + paste area, validated by the server
// (POST /api/graphics/validate saves nothing). onLoad(result) gets
// {normalized, preview, stats, warnings} for a document of an accepted kind.
export function importBox(host, { kinds, onLoad, onExport }) {
  host.classList.add("io-box");
  host.innerHTML = `
    <div class="row">
      <button type="button" class="small-btn ghost io-export">Export JSON</button>
      <label class="btn small-btn io-file-btn" style="background:transparent">Import file<input type="file" accept=".json,application/json" hidden></label>
      <button type="button" class="small-btn ghost io-toggle">Paste JSON…</button>
    </div>
    <div class="io-paste" hidden>
      <textarea rows="6" spellcheck="false" placeholder='{"format": "alpha-anim", "version": 1, ...}  (see docs/animation-format.md)'></textarea>
      <div class="row"><button type="button" class="small-btn io-load">Check &amp; load</button></div>
    </div>
    <ul class="io-errors"></ul>`;
  const q = (s) => host.querySelector(s);
  const errs = q(".io-errors");
  const show = (items, cls) => {
    errs.innerHTML = "";
    for (const it of items) {
      const li = document.createElement("li");
      li.className = cls;
      const msg = it.message || String(it);
      li.textContent = it.path && !msg.startsWith(it.path) ? `${it.path}: ${msg}` : msg;
      errs.append(li);
    }
  };
  async function check(text) {
    let doc;
    try { doc = JSON.parse(text); } catch (e) { show([{ message: `Not valid JSON: ${e.message}` }], "err"); return; }
    let r;
    try { r = await ctx.api("POST", "/api/graphics/validate", doc); } catch (e) { show([{ message: e.message }], "err"); return; }
    if (!r.ok) { show(r.errors, "err"); return; }
    if (!kinds.includes(r.normalized.kind)) {
      show([{ message: `This is an ${r.normalized.kind}; load it in the ${r.normalized.kind} editor instead.` }], "err");
      return;
    }
    show(r.warnings || [], "warn");
    onLoad(r);
    ctx.toast(`Loaded ${r.normalized.kind}${r.normalized.name ? ` “${r.normalized.name}”` : ""}`);
  }
  q(".io-export").onclick = onExport;
  q(".io-toggle").onclick = () => { q(".io-paste").hidden = !q(".io-paste").hidden; };
  q(".io-load").onclick = () => check(q("textarea").value);
  const file = q("input[type=file]");
  file.onchange = async () => {
    const f = file.files[0];
    file.value = "";
    if (f) check(await f.text());
  };
  return { check };
}

// GIF/PNG import panel (POST /api/graphics/import-image, saves nothing).
// target() -> {kind, width, height, x, y}; onUse(result) loads the frames.
export function imageImportBox(host, { target, onUse, label = "Import GIF / PNG" }) {
  host.innerHTML = `
    <details class="img-import"><summary>${label}</summary>
      <div class="row ii-opts">
        <label class="btn small-btn" style="background:transparent">Choose image…<input type="file" accept="image/gif,image/png,image/jpeg,image/webp" hidden></label>
        <span class="ii-file muted small">no image</span>
      </div>
      <div class="row ii-opts">
        <label>Size <select class="ii-fit"><option value="fit">fit</option><option value="fill">fill</option><option value="stretch">stretch</option></select></label>
        <label>Scale <input class="ii-scale" type="number" min="0.1" max="10" step="0.1" value="1"></label>
        <label>Move x <input class="ii-ox" type="number" min="-400" max="400" value="0"></label>
        <label>y <input class="ii-oy" type="number" min="-64" max="64" value="0"></label>
      </div>
      <div class="row ii-opts">
        <label>Dark below <input class="ii-thr" type="range" min="0" max="255" value="60"> <span class="ii-thr-v">60</span></label>
        <label class="check"><input class="ii-inv" type="checkbox"> Invert</label>
        <label>Max frames <input class="ii-max" type="number" min="1" max="64" value="64"></label>
      </div>
      <div class="ii-preview"><canvas></canvas></div>
      <div class="ii-report small"></div>
      <button type="button" class="small-btn ii-use" disabled>Use these frames</button>
    </details>`;
  const q = (s) => host.querySelector(s);
  let dataUrl = null, result = null, timer = null, seq = 0, anim = null;
  const play = (frames, delays) => {
    clearTimeout(anim);
    const cv = q(".ii-preview canvas");
    const pitch = Math.max(1, Math.min(8, Math.floor(560 / frames[0][0].length)));
    let i = 0;
    const step = () => {
      if (!host.isConnected || !q("details").open) return;
      drawLed(cv, frames[i], { pitch });
      anim = setTimeout(() => { i = (i + 1) % frames.length; step(); }, frames.length > 1 ? delays[i] || 100 : 60000);
    };
    step();
  };
  const report = (lines) => {
    const el = q(".ii-report");
    el.innerHTML = "";
    for (const [text, cls] of lines) { const d = document.createElement("div"); d.className = cls; d.textContent = text; el.append(d); }
  };
  async function run() {
    if (!dataUrl) return;
    const t = target();
    const body = {
      data: dataUrl, kind: t.kind, width: t.width, height: t.height, x: t.x || 0, y: t.y || 0,
      fit: q(".ii-fit").value, scale: parseFloat(q(".ii-scale").value) || 1,
      offset_x: parseInt(q(".ii-ox").value, 10) || 0, offset_y: parseInt(q(".ii-oy").value, 10) || 0,
      threshold: parseInt(q(".ii-thr").value, 10), invert: q(".ii-inv").checked,
      max_frames: Math.max(1, Math.min(64, parseInt(q(".ii-max").value, 10) || 64)),
    };
    const my = ++seq;
    report([["Converting…", "muted"]]);
    let r;
    try { r = await ctx.api("POST", "/api/graphics/import-image", body); } catch (e) {
      if (my === seq) { report([[e.message, "err"]]); q(".ii-use").disabled = true; }
      return;
    }
    if (my !== seq) return;
    result = r.ok ? r : null;
    q(".ii-use").disabled = !r.ok;
    if (!r.ok) return report(r.errors.map((e) => [e.message, "err"]));
    play(r.preview.frames, r.preview.delays);
    const lines = [[`${r.stats.frames} frame${r.stats.frames === 1 ? "" : "s"} at ${t.width}×${t.height}` +
      (t.kind === "animation" ? `, ${(r.stats.cycle_ms / 1000).toFixed(2)} s per cycle` : ""), "ok"]];
    if (r.sign) {
      lines.push(r.sign.fits
        ? [`Uses ${r.sign.distinct_frames} of ${r.sign.pool} animation files; upload ≈ ${r.sign.upload_seconds} s.`, "ok"]
        : [`✕ ${r.sign.errors.join(" ")}`, "err"]);
      for (const w of r.sign.warnings) lines.push([`⚠ ${w}`, "warn"]);
    }
    for (const w of r.warnings || []) lines.push([`⚠ ${w.message || w}`, "warn"]);
    report(lines);
  }
  const schedule = () => { clearTimeout(timer); timer = setTimeout(run, 350); };
  host.querySelectorAll(".ii-opts input:not([type=file]), .ii-opts select").forEach((el) => el.addEventListener("input", (e) => {
    e.stopPropagation(); // options are not part of the saved draft
    q(".ii-thr-v").textContent = q(".ii-thr").value;
    schedule();
  }));
  host.querySelectorAll(".ii-opts input, .ii-opts select").forEach((el) => el.addEventListener("change", (e) => e.stopPropagation()));
  q("details").addEventListener("toggle", () => { if (q("details").open && result) play(result.preview.frames, result.preview.delays); });
  const file = q("input[type=file]");
  file.addEventListener("change", (e) => {
    e.stopPropagation();
    const f = file.files[0];
    if (!f) return;
    if (f.size > 8 * 1024 * 1024) return ctx.toast("That image is over 8 MB", true);
    q(".ii-file").textContent = `${f.name} (${Math.round(f.size / 1024)} KB)`;
    const rd = new FileReader();
    rd.onload = () => { dataUrl = rd.result; run(); };
    rd.readAsDataURL(f);
    file.value = "";
  });
  q(".ii-use").onclick = () => { if (result) { onUse(result); ctx.toast("Image frames loaded into the editor"); } };
  return { refresh: schedule };
}

function loadIconResult(r) {
  const n = r.normalized;
  const rows = n.frames[0].rows;
  const sz = [16, 8, 7].includes(n.width) && n.width === n.height ? n.width : 16;
  setIeSize(sz);
  iconEd.setRows(resize(rows, sz, sz));
  if (n.name) $("ie-name").value = n.name;
  setEditing(null);
}

// ------------------------------------------------------------------ setup
export async function setupGraphics(context) {
  ctx = context;
  await loadLibrary();
  setupIcons();
  for (const id of ["icon", "icon-size", "icon-pos", "icon-lines"])
    $(id).addEventListener("change", () => { syncPicker(); ctx.onPick?.(); });
  syncPicker();
}

export { blank };
