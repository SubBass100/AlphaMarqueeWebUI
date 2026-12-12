// Saved playlists (in the playlist section) and the Schedule card (playlist
// rules + "off" time). State the user would miss after a reload (which saved
// playlist is open, the rule form) goes into the dashboard draft via
// draft()/applyDraft().

let ctx; // { api, toast, withBusy, applyDisplay, getPlaylist, setPlaylist, scheduleDraftSave, onChange }
const $ = (id) => document.getElementById(id);
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

let saved = []; // [{id, name, pages, count, schedules}]
let loadError = null; // why the saved playlists couldn't be loaded
let loaded = null; // {id, name, snapshot}: the saved playlist open in the editor
let overview = null; // GET /api/schedules
let editingRule = null; // id of the rule loaded in the form

// ------------------------------------------------------------------ setup
let lastStatusRef = null;
export async function setupSchedule(c) {
  ctx = c;
  lastStatusRef = c.getStatus;
  const days = $("sch-days");
  DAYS.forEach((d, i) => {
    const l = document.createElement("label");
    l.className = "day";
    l.innerHTML = `<input type="checkbox" value="${i}"><span>${d}</span>`;
    days.append(l);
  });
  for (const b of document.querySelectorAll("#sch-quick button")) {
    b.onclick = () => {
      const set = { all: [0, 1, 2, 3, 4, 5, 6], week: [0, 1, 2, 3, 4], weekend: [5, 6] }[b.dataset.days];
      setDays(set);
      ctx.scheduleDraftSave();
    };
  }
  for (const r of document.querySelectorAll("input[name=sch-action]")) r.onchange = syncForm;
  $("btn-sch-save").onclick = saveRule;
  $("btn-sch-cancel").onclick = () => { resetForm(); ctx.scheduleDraftSave(); };
  $("btn-sch-wake").onclick = (e) => ctx.withBusy(e.target, async () => {
    const r = await ctx.api("POST", "/api/schedules/wake");
    ctx.applyDisplay(r.display);
    ctx.toast(r.woke ? "Sign back on until the next off time" : "The sign isn't in an off period");
    await refreshSchedules();
  });
  $("btn-pl-save").onclick = saveAs;
  $("btn-pl-new").onclick = newPlaylist;
  $("sw-select").onchange = () => { switchTouched = true; };
  $("btn-sw-show").onclick = (e) => {
    const p = saved.find((x) => String(x.id) === $("sw-select").value);
    if (p) showOnSign(p, e.target);
  };
  $("btn-sw-load").onclick = () => {
    const p = saved.find((x) => String(x.id) === $("sw-select").value);
    if (p) load(p);
  };
  $("btn-pl-update").onclick = (e) => ctx.withBusy(e.target, () => saveTo(loaded.id, loaded.name));
  resetForm();
  await Promise.all([refreshPlaylists(), refreshSchedules()]);
  setInterval(refreshSchedules, 15000);
}

// ------------------------------------------------------------------ saved playlists
// Compare playlists ignoring empty fields, so "modified" means a real change.
const canon = (pages) => JSON.stringify(pages, (k, v) => (v === null || v === undefined ? undefined : v));

export async function refreshPlaylists() {
  try {
    saved = await ctx.api("GET", "/api/playlists");
    loadError = null;
  } catch (err) {
    loadError = err.message; // e.g. the service hasn't been restarted after an update
  }
  if (loaded && !saved.some((p) => p.id === loaded.id)) loaded = null; // deleted elsewhere
  renderPlaylists();
  fillPlaylistSelect();
  fillSwitcher();
  renderOnSign(lastStatusRef?.());
}

/** "Empty" starts a new playlist: it is no longer the saved one. */
export function unload() {
  loaded = null;
  renderLoaded();
}

/** The status poll lists saved playlists: refresh when another client changed them. */
let lastNames = "";
export function syncFromStatus(list) {
  const key = JSON.stringify(list || []);
  if (key === lastNames) return;
  const first = !lastNames;
  lastNames = key;
  if (!first || key !== JSON.stringify(saved.map((p) => ({ id: p.id, name: p.name })))) refreshPlaylists();
}

/** Called by app.js whenever the playlist changes. */
export function playlistChanged() {
  renderLoaded();
}

function isModified() {
  return !!loaded && canon(ctx.getPlaylist()) !== loaded.snapshot;
}

function renderLoaded() {
  const lbl = $("pl-loaded"), upd = $("btn-pl-update");
  upd.classList.toggle("hidden", !loaded);
  if (!loaded) { lbl.textContent = ""; return; }
  const mod = isModified();
  lbl.textContent = `Open: “${loaded.name}”${mod ? " (changed)" : ""}`;
  upd.textContent = `Save “${loaded.name}”`;
  upd.disabled = !mod;
  for (const li of document.querySelectorAll("#saved-playlists li[data-id]")) {
    li.classList.toggle("editing-row", Number(li.dataset.id) === loaded.id);
  }
}

function renderPlaylists() {
  const ul = $("saved-playlists");
  ul.innerHTML = "";
  if (loadError) {
    const li = document.createElement("li");
    li.className = "empty load-error";
    li.textContent = `⚠ Couldn't load saved playlists. ${loadError}`;
    ul.append(li);
    renderLoaded();
    return;
  }
  if (!saved.length) {
    ul.innerHTML = '<li class="empty">No saved playlists yet. Build one above, then “Save as…”.</li>';
    renderLoaded();
    return;
  }
  for (const p of saved) {
    const li = document.createElement("li");
    li.dataset.id = p.id;
    li.innerHTML = `<div class="grow"><div class="name"></div><div class="meta"></div></div>
      <button type="button" class="small-btn" data-act="load" title="Open it in the playlist editor">Load</button>
      <button type="button" class="small-btn primary" data-act="show" title="Switch the sign to this playlist now">Show on sign</button>
      <button type="button" class="small-btn ghost" data-act="rm" title="Delete" aria-label="Delete playlist ${p.name}">✕</button>`;
    li.querySelector(".name").textContent = p.name;
    const badge = document.createElement("span");
    badge.className = "on-sign-badge hidden";
    badge.textContent = "● On sign";
    li.querySelector(".name").append(" ", badge);
    const screens = screensOf(p.pages);
    const used = p.schedules?.length ? ` · in ${p.schedules.length} schedule rule${p.schedules.length > 1 ? "s" : ""}` : "";
    li.querySelector(".meta").textContent = `${screens} page${screens === 1 ? "" : "s"}${used} · ` +
      p.pages.map((pg) => (pg.anim ? "[animation]" : pg.text || "(blank)")).join(" | ");
    li.querySelector("[data-act=load]").onclick = () => load(p);
    li.querySelector("[data-act=show]").onclick = (e) => showOnSign(p, e.target);
    li.querySelector("[data-act=rm]").onclick = (e) => {
      const n = p.schedules?.length || 0;
      if (!confirm(`Delete playlist “${p.name}”?` + (n ? `\n${n} schedule rule(s) use it and will stop working.` : ""))) return;
      ctx.withBusy(e.target, async () => {
        await ctx.api("DELETE", `/api/playlists/${p.id}`);
        if (loaded?.id === p.id) loaded = null;
        await refreshPlaylists();
        await refreshSchedules();
        ctx.scheduleDraftSave();
      });
    };
    ul.append(li);
  }
  renderLoaded();
}

/** Switch the sign to a saved playlist (manual switching). */
async function showOnSign(p, btn) {
  await ctx.withBusy(btn, async () => {
    const r = await ctx.api("POST", `/api/playlists/${p.id}/show`);
    ctx.applyDisplay(r.display);
    switchTouched = false;
    ctx.toast(r.display.blank ? `“${p.name}” will show when the off time ends`
      : r.deferred ? `“${p.name}” will show when the alert ends` : `The sign now shows “${p.name}”`);
    ctx.onChange?.();
  });
}

// ---- which saved playlist is on the sign (from the status poll's source)
let onSign = null; // {name, via} or null
let switchTouched = false; // the user picked something in the switcher: don't override it
export function renderOnSign(status) {
  const d = status?.display;
  const m = /(?:^|\s)(playlist|schedule):(.+)$/.exec(d?.source || "");
  onSign = m && d.base?.kind === "text" ? { name: m[2], via: d.source.startsWith("mqtt") ? "MQTT"
    : m[1] === "schedule" ? "the schedule" : "" } : null;
  const known = onSign && saved.find((p) => p.name === onSign.name);
  for (const li of document.querySelectorAll("#saved-playlists li[data-id]")) {
    const on = !!known && Number(li.dataset.id) === known.id;
    li.classList.toggle("on-sign", on);
    li.querySelector(".on-sign-badge")?.classList.toggle("hidden", !on);
  }
  const now = $("sw-now");
  if (now) {
    const blank = d?.blank, alert = d?.alert;
    now.textContent = !onSign ? "On sign: a message that isn't a saved playlist."
      : `On sign: “${onSign.name}”${onSign.via ? ` (from ${onSign.via})` : ""}` +
        (blank ? " · paused for off time" : alert ? " · an alert is showing" : "");
  }
  const sel = $("sw-select");
  if (sel && known && !switchTouched && document.activeElement !== sel) sel.value = String(known.id);
}

function fillSwitcher() {
  const sel = $("sw-select");
  const keep = sel.value;
  sel.innerHTML = "";
  if (!saved.length) sel.add(new Option(loadError ? "(couldn't load)" : "(no saved playlists yet)", ""));
  for (const p of saved) sel.add(new Option(`${p.name} (${screensOf(p.pages)} page${screensOf(p.pages) === 1 ? "" : "s"})`, String(p.id)));
  if ([...sel.options].some((o) => o.value === keep)) sel.value = keep;
  $("btn-sw-show").disabled = !saved.length;
}

/** "New playlist": a blank playlist in the editor (asks first if the current one has unsaved work). */
export function newPlaylist() {
  const cur = ctx.getPlaylist();
  if (hasUnsaved() && !confirm("Start a new, blank playlist? The current one has unsaved changes.\n" +
      "(Use “Save as…” first to keep it.)")) return false;
  loaded = null;
  ctx.setPlaylist([]);
  renderLoaded();
  ctx.toast(cur.length ? "New blank playlist. Add pages above, then “Save as…”." : "The playlist is already blank");
  return true;
}

function hasUnsaved() {
  const cur = ctx.getPlaylist();
  return !!cur.length && (loaded ? isModified() : !saved.some((s) => canon(s.pages) === canon(cur)));
}

const screensOf = (pages) => pages.filter((pg, i) => !(pg.position === "bottom" && pages[i - 1]?.position === "top")).length;

function load(p) {
  if (hasUnsaved() && !confirm(`Replace the current playlist with “${p.name}”? Unsaved changes to it are lost.`)) return;
  const pages = structuredClone(p.pages);
  loaded = { id: p.id, name: p.name, snapshot: canon(pages) };
  ctx.setPlaylist(pages); // re-renders and autosaves
  ctx.toast(`Loaded “${p.name}”`);
}

async function saveTo(id, name) {
  const pages = ctx.getPlaylist();
  const r = await ctx.api("PUT", `/api/playlists/${id}`, { name, pages });
  loaded = { id: r.id, name: r.name, snapshot: canon(pages) };
  ctx.toast(`Saved “${r.name}”`);
  await refreshPlaylists();
  ctx.scheduleDraftSave();
}

async function saveAs(e) {
  const pages = ctx.getPlaylist();
  if (!pages.length) return ctx.toast("The playlist is empty", true);
  const name = prompt("Save this playlist as:", loaded?.name || "")?.trim();
  if (!name) return;
  if (/^\d+$/.test(name)) return ctx.toast("Use a name with letters (numbers alone are ids)", true);
  await ctx.withBusy(e.target, async () => {
    const same = saved.find((p) => p.name.toLowerCase() === name.toLowerCase());
    if (same) {
      if (!confirm(`A playlist named “${same.name}” exists. Replace it?`)) return;
      return saveTo(same.id, same.name);
    }
    const r = await ctx.api("POST", "/api/playlists", { name, pages });
    loaded = { id: r.id, name: r.name, snapshot: canon(pages) };
    ctx.toast(`Saved “${r.name}”`);
    await refreshPlaylists();
    ctx.scheduleDraftSave();
  });
}

// ------------------------------------------------------------------ schedule
export async function refreshSchedules() {
  try {
    overview = await ctx.api("GET", "/api/schedules");
  } catch (err) {
    const ul = $("schedules");
    ul.innerHTML = "";
    const li = document.createElement("li");
    li.className = "empty load-error";
    li.textContent = `⚠ Couldn't load the schedule. ${err.message}`;
    ul.append(li);
    return;
  }
  renderRules();
}

const hhmm = (iso) => iso?.slice(11, 16);
function whenLabel(iso) {
  if (!iso || !overview) return "";
  const d = new Date(iso), now = new Date(overview.now);
  const day = (x) => Math.floor(new Date(x.getFullYear(), x.getMonth(), x.getDate()) / 864e5);
  const diff = day(d) - day(now);
  const name = diff === 0 ? "today" : diff === 1 ? "tomorrow" : DAYS[(d.getDay() + 6) % 7];
  return `${name} ${hhmm(iso)}`;
}

function renderRules() {
  const o = overview;
  $("sch-clock").textContent = `Pi clock: ${DAYS[o.weekday]} ${hhmm(o.now)}`;
  const offBox = $("sch-off");
  offBox.classList.toggle("hidden", !o.off);
  if (o.off) $("sch-off-text").textContent = `The sign is off (scheduled) until ${whenLabel(o.off.until)}.`;
  const ul = $("schedules");
  ul.innerHTML = "";
  if (!o.rules.length) ul.innerHTML = '<li class="empty">No rules yet</li>';
  for (const r of o.rules) {
    const li = document.createElement("li");
    li.dataset.id = r.id;
    if (r.id === editingRule) li.classList.add("editing-row");
    if (r.active) li.classList.add("sch-active");
    li.innerHTML = `<label class="sch-on" title="On / off"><input type="checkbox" aria-label="Rule enabled"></label>
      <div class="grow"><div class="name"></div><div class="meta"></div></div>
      ${r.action === "playlist" ? '<button type="button" class="small-btn" data-act="run" title="Run it now">Run</button>' : ""}
      <button type="button" class="small-btn" data-act="edit">Edit</button>
      <button type="button" class="small-btn ghost" data-act="rm" title="Delete" aria-label="Delete rule">✕</button>`;
    const title = r.action === "off"
      ? `Off · ${r.days_label} ${r.time}–${r.until}${r.until <= r.time ? " (next day)" : ""}`
      : `${r.days_label} ${r.time} → ${r.playlist_name ? `“${r.playlist_name}”` : "(deleted playlist)"}`;
    li.querySelector(".name").textContent = (r.name ? `${r.name}: ` : "") + title;
    const meta = r.missing ? "⚠ its playlist was deleted: pick another" + (r.enabled ? "" : " · paused")
      : !r.enabled ? "paused"
      : r.woken ? `turned on early; next off: ${whenLabel(r.next_run)}`
      : r.active ? `active now, sign off until ${whenLabel(r.active_until)}`
      : `next: ${whenLabel(r.next_run)}`;
    li.querySelector(".meta").textContent = meta + (r.last_error && !r.missing ? ` · ⚠ last run: ${r.last_error}` : "");
    li.classList.toggle("sch-error", !!(r.missing || r.last_error));
    const on = li.querySelector(".sch-on input");
    on.checked = r.enabled;
    on.onchange = () => ctx.withBusy(on, async () => {
      await ctx.api("PUT", `/api/schedules/${r.id}`, { ...ruleBody(r), enabled: on.checked });
      await refreshSchedules();
      ctx.onChange?.();
    });
    li.querySelector("[data-act=run]")?.addEventListener("click", (e) => ctx.withBusy(e.target, async () => {
      const res = await ctx.api("POST", `/api/schedules/${r.id}/run`);
      ctx.applyDisplay(res.display);
      ctx.toast(res.display.blank ? "Will show when the off time ends" : `Showing “${r.playlist_name}”`);
    }));
    li.querySelector("[data-act=edit]").onclick = () => editRule(r);
    li.querySelector("[data-act=rm]").onclick = (e) => {
      if (!confirm("Delete this schedule rule?")) return;
      ctx.withBusy(e.target, async () => {
        await ctx.api("DELETE", `/api/schedules/${r.id}`);
        if (editingRule === r.id) resetForm();
        await refreshSchedules();
        await refreshPlaylists();
        ctx.onChange?.();
      });
    };
    ul.append(li);
  }
}

const ruleBody = (r) => ({ action: r.action, playlist: r.playlist, days: r.days, time: r.time,
  until: r.until, enabled: r.enabled, name: r.name || "" });

// ---- the add / edit form
function action() { return document.querySelector("input[name=sch-action]:checked").value; }
function setDays(days) {
  for (const cb of $("sch-days").querySelectorAll("input")) cb.checked = days.includes(Number(cb.value));
}
function getDays() {
  return [...$("sch-days").querySelectorAll("input:checked")].map((cb) => Number(cb.value));
}
function syncForm() {
  const off = action() === "off";
  $("sch-pl-field").classList.toggle("hidden", off);
  $("sch-until-field").classList.toggle("hidden", !off);
  $("sch-time-label").textContent = off ? "Off from" : "At";
  $("btn-sch-save").textContent = editingRule ? "Update rule" : off ? "Add off time" : "Add rule";
  $("btn-sch-cancel").classList.toggle("hidden", !editingRule);
}

function fillPlaylistSelect() {
  const sel = $("sch-playlist"), keep = sel.value;
  sel.innerHTML = "";
  if (!saved.length) sel.add(new Option("(save a playlist first)", ""));
  for (const p of saved) sel.add(new Option(p.name, String(p.id)));
  if ([...sel.options].some((o) => o.value === keep)) sel.value = keep;
}

function resetForm() {
  editingRule = null;
  document.querySelector("input[name=sch-action][value=playlist]").checked = true;
  $("sch-time").value = "07:00";
  $("sch-until").value = "06:00";
  $("sch-name").value = "";
  setDays([0, 1, 2, 3, 4]);
  syncForm();
  if (overview) renderRules();
}

function editRule(r) {
  editingRule = r.id;
  document.querySelector(`input[name=sch-action][value=${r.action}]`).checked = true;
  $("sch-time").value = r.time;
  $("sch-until").value = r.until || "06:00";
  $("sch-name").value = r.name || "";
  if (r.playlist != null) $("sch-playlist").value = String(r.playlist);
  setDays(r.days);
  syncForm();
  renderRules();
  $("sch-form").scrollIntoView({ behavior: "smooth", block: "nearest" });
  ctx.scheduleDraftSave();
}

async function saveRule(e) {
  const days = getDays();
  if (!days.length) return ctx.toast("Pick at least one day", true);
  const off = action() === "off";
  const body = {
    action: action(), days, time: $("sch-time").value, name: $("sch-name").value.trim(),
    playlist: off ? null : $("sch-playlist").value, until: off ? $("sch-until").value : null,
  };
  if (!body.time) return ctx.toast("Set a time", true);
  if (!off && !body.playlist) return ctx.toast("Save a playlist first, then pick it here", true);
  if (off && body.until === body.time) return ctx.toast("The off time needs different start and end times", true);
  await ctx.withBusy(e.target, async () => {
    if (editingRule) {
      const cur = overview.rules.find((r) => r.id === editingRule);
      await ctx.api("PUT", `/api/schedules/${editingRule}`, { ...body, enabled: cur ? cur.enabled : true });
      ctx.toast("Rule updated");
    } else {
      await ctx.api("POST", "/api/schedules", body);
      ctx.toast(off ? `Sign turns off ${body.time}–${body.until}` : "Rule added");
    }
    resetForm();
    await refreshSchedules();
    await refreshPlaylists();
    ctx.scheduleDraftSave();
    ctx.onChange?.();
  });
}

// ------------------------------------------------------------------ draft
export function draft() {
  return {
    loaded,
    form: { action: action(), time: $("sch-time").value, until: $("sch-until").value,
            name: $("sch-name").value, playlist: $("sch-playlist").value, days: getDays(), editing: editingRule },
  };
}

export function applyDraft(d) {
  if (!d) return;
  if (d.loaded && d.loaded.id != null) loaded = d.loaded;
  const f = d.form;
  if (f) {
    const radio = document.querySelector(`input[name=sch-action][value=${f.action}]`);
    if (radio) radio.checked = true;
    if (f.time) $("sch-time").value = f.time;
    if (f.until) $("sch-until").value = f.until;
    $("sch-name").value = f.name || "";
    if (f.playlist) $("sch-playlist").value = f.playlist;
    if (Array.isArray(f.days)) setDays(f.days);
    editingRule = f.editing ?? null;
    syncForm();
  }
  renderLoaded();
}
