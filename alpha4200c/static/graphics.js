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
  $("ie-new").onclick = () => { iconEd.clear(); $("ie-name").value = ""; setEditing(null); };
  importBox($("ie-io"), {
    kinds: ["icon"],
    onLoad: loadIconResult,
    onExport: () => { const n = $("ie-name").value.trim() || "icon"; exportJson(iconDoc(n, iconEd.rows()), n); },
  });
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
