// 200x16 tri-color LED matrix simulator for the Alpha 4200C.
// Approximation only: a 5x7 bitmap font scaled to each Alpha font height,
// with simple animations per transition mode.

// Classic 5x7 font, ASCII 0x20..0x7E, column-major, bit 0 = top row.
const FONT = (
  "0000000000 00005f0000 0007000700 147f147f14 242a7f2a12 2313086462 3649552250 0005030000 " +
  "001c224100 0041221c00 082a1c2a08 08083e0808 0050300000 0808080808 0060600000 2010080402 " +
  "3e5149453e 00427f4000 4261514946 2141454b31 1814127f10 2745454539 3c4a494930 0171090503 " +
  "3649494936 064949291e 0036360000 0056360000 0008142241 1414141414 4122140800 0201510906 " +
  "324979413e 7e1111117e 7f49494936 3e41414122 7f4141221c 7f49494941 7f09090101 3e41415132 " +
  "7f0808087f 00417f4100 2040413f01 7f08142241 7f40404040 7f0204027f 7f0408107f 3e4141413e " +
  "7f09090906 3e4151215e 7f09192946 4649494931 01017f0101 3f4040403f 1f2040201f 7f2018207f " +
  "6314081463 0304780403 6151494543 00007f4141 0204081020 41417f0000 0402010204 4040404040 " +
  "0001020400 2054545478 7f48444438 3844444420 384444487f 3854545418 087e090102 081454543c " +
  "7f08040478 00447d4000 2040443d00 007f102844 00417f4000 7c04180478 7c08040478 3844444438 " +
  "7c14141408 081414187c 7c08040408 4854545420 043f444020 3c4040207c 1c2040201c 3c4030403c " +
  "4428102844 0c5050503c 4464544c44 0008364100 00007f0000 0041360800 1008081008"
).split(" ").map((h) => [0, 2, 4, 6, 8].map((i) => parseInt(h.slice(i, i + 2), 16)));

const TAG_RE = /\{\{|\{([A-Za-z0-9_/]+)(?::([A-Za-z0-9_]+))?\}/g;
const COLS = 200;
const ROWS = 16;

export const TRI = { red: "#ff2a14", green: "#2bff3a", amber: "#ffa000", yellow: "#ffe21a", orange: "#ff6a00" };
const RAINBOW = [TRI.red, TRI.orange, TRI.yellow, TRI.green, TRI.amber];

function glyph(ch) {
  const c = ch.charCodeAt(0);
  return FONT[c - 32] || FONT[31]; // '?' fallback
}

// Rasterise text with inline {tags} into columns at a given base font.
// Returns { h, cols: [{ bits:[bool x h], color, flash }] }
export function rasterize(text, { color, font }, cat) {
  const fonts = Object.fromEntries(cat.fonts.map((f) => [f.name, f]));
  const colorNames = new Set(cat.colors.map((c) => c.name));
  let cur = { color, h: fonts[font]?.height || 7, wide: !!fonts[font]?.wide, flash: false };
  const runs = [];
  const push = (s) => s && runs.push({ s, ...cur });
  let last = 0;
  text = text || "";
  for (const m of text.matchAll(TAG_RE)) {
    push(text.slice(last, m.index));
    last = m.index + m[0].length;
    if (m[0] === "{{") { push("{"); continue; }
    const name = m[1].toLowerCase(), arg = m[2]?.toLowerCase();
    if (colorNames.has(name)) cur = { ...cur, color: name };
    else if (name === "color" && colorNames.has(arg)) cur = { ...cur, color: arg };
    else if (fonts[name] || (name === "font" && fonts[arg])) {
      const f = fonts[name] || fonts[arg];
      cur = { ...cur, h: f.height, wide: f.wide };
    } else if (name === "flash") cur = { ...cur, flash: true };
    else if (name === "/flash") cur = { ...cur, flash: false };
    else if (name === "wide") cur = { ...cur, wide: true };
    else if (name === "/wide") cur = { ...cur, wide: false };
    else if (name === "nl" || name === "page") push(" ");
    else if (name === "time") push(new Date().toTimeString().slice(0, 5));
    else if (["speed", "nohold", "string"].includes(name)) { /* no visual */ }
    else push(m[0]);
  }
  push(text.slice(last));

  const H = Math.max(...runs.map((r) => r.h), fonts[font]?.height || 7);
  const cols = [];
  let ci = 0;
  for (const r of runs) {
    const h = r.h;
    const w = Math.max(3, Math.round((5 * h) / 7)) * (r.wide ? 2 : 1);
    const gap = h >= 14 ? 2 : 1;
    for (const ch of r.s.normalize("NFKD")) {
      const code = ch.charCodeAt(0);
      if (code < 32 || code > 126) continue;
      const g = glyph(ch);
      const mixColor = ["red", "green", "amber"][ci++ % 3];
      for (let x = 0; x < w; x++) {
        const src = g[Math.floor((x * 5) / w)];
        const bits = new Array(H).fill(false);
        for (let y = 0; y < h; y++) bits[H - h + y] = !!(src & (1 << Math.floor((y * 7) / h)));
        cols.push({ bits, color: r.color === "mix" ? mixColor : r.color, flash: r.flash });
      }
      for (let k = 0; k < gap; k++) cols.push({ bits: new Array(H).fill(false), color: r.color, flash: false });
    }
  }
  if (cols.length) cols.length -= 1; // trailing gap
  return { h: H, cols };
}

// ---------------------------------------------------------------- pictures
const PIX = { ".": null, R: "red", G: "green", A: "amber" };

/** Picture rows ('.RGA') -> raster columns with a colour per pixel. */
export function pictureRaster(rows) {
  const h = rows.length, w = rows[0]?.length || 0;
  const cols = [];
  for (let x = 0; x < w; x++) {
    const pix = [], bits = [];
    for (let y = 0; y < h; y++) { const c = PIX[rows[y][x]] || null; pix.push(c); bits.push(!!c); }
    cols.push({ bits, pix, color: "amber", flash: false });
  }
  return { h, cols };
}

/** Put an icon left/right/both sides of a text raster (vertically centred). */
export function withIcon(raster, rows, pos = "left") {
  if (!rows?.length) return raster;
  const ic = pictureRaster(rows);
  const H = Math.max(raster.h, ic.h);
  const pad = (col, h) => {
    const off = Math.floor((H - h) / 2);
    const bits = new Array(H).fill(false);
    const pix = col.pix ? new Array(H).fill(null) : null;
    for (let y = 0; y < h; y++) { bits[off + y] = col.bits[y]; if (pix) pix[off + y] = col.pix[y]; }
    return { ...col, bits, pix };
  };
  const text = raster.cols.map((c) => pad(c, raster.h));
  const icon = ic.cols.map((c) => pad(c, ic.h));
  const gap = text.length ? [{ bits: new Array(H).fill(false), color: "amber", flash: false }] : [];
  const cols = [
    ...(pos !== "right" ? [...icon, ...gap] : []),
    ...text,
    ...(pos !== "left" ? [...gap, ...icon] : []),
  ];
  return { h: H, cols };
}

// ---------------------------------------------------------------- animations
const PIX_CHAR = { red: "R", green: "G", amber: "A" };

/** Draw "over" text layers into frame rows (approximation of the Pi's bake). */
export function bakeOver(doc, cat) {
  const over = (doc.text || []).filter((t) => t.mode === "over");
  if (!over.length) return doc.frames.map((f) => f.rows);
  const layers = over.map((t) => ({ t, r: rasterize(t.text, { color: t.color, font: t.font }, cat) }));
  return doc.frames.map((f) => {
    const g = f.rows.map((r) => r.split(""));
    for (const { t, r } of layers) {
      const ox = t.x - (doc.x || 0), oy = t.y - (doc.y || 0);
      r.cols.forEach((col, i) => col.bits.forEach((b, y) => {
        const X = ox + i, Y = oy + y;
        if (b && Y >= 0 && Y < g.length && X >= 0 && X < g[0].length) g[Y][X] = PIX_CHAR[col.color] || "A";
      }));
    }
    return g.map((r) => r.join(""));
  });
}

/** Preview line for an animation document (normalized alpha-anim shape). */
export function animLine(doc, cat, { mode = "hold" } = {}) {
  const frames = bakeOver(doc, cat);
  const area = (doc.text || []).find((t) => t.mode === "area");
  const x = doc.x || 0, y = doc.y || 0;
  const rasters = frames.map((rows) => {
    if (!area) { // full sign: exact position
      const full = Array.from({ length: ROWS }, (_, Y) => {
        const r = rows[Y - y];
        return r ? (".".repeat(x) + r + ".".repeat(COLS)).slice(0, COLS) : ".".repeat(COLS);
      });
      return pictureRaster(full);
    }
    const H = ROWS, oy = Math.min(y, H - rows.length);
    const padded = Array.from({ length: H }, (_, Y) => rows[Y - oy] || ".".repeat(rows[0].length));
    const right = area.x >= x + doc.width;
    return withIcon(rasterize(area.text, { color: area.color, font: area.font }, cat), padded, right ? "left" : "right");
  });
  const delays = doc.frames.map((f) => f.delay_ms || doc.default_delay_ms || 200);
  return {
    raster: rasters[0], mode, band: "middle",
    anim: { rasters, delays, repeat: doc.repeat || 0, holdLast: doc.hold_last_ms || 10000 },
  };
}

function animRaster(a, t) {
  const cycle = a.delays.reduce((s, d) => s + d, 0) || 1;
  if (a.repeat && t >= cycle * a.repeat) return a.rasters[a.rasters.length - 1];
  let r = t % cycle, i = 0;
  while (i < a.delays.length - 1 && r >= a.delays[i]) r -= a.delays[i++];
  return a.rasters[i];
}

// ---------------------------------------------------------------- programs
// state (server shape) -> [{ lines:[{raster, mode, band}] }]
export function stateToProgram(state, cat, defaults = {}) {
  if (!state || state.kind === "clear") return [{ lines: [] }];
  const dc = defaults.color || "amber";
  const icon = (ref, size, band) => (ref && defaults.icon ? defaults.icon(ref, size, band) : null);
  if (state.kind === "live") {
    const mk = (text, color, band, ref) => ({
      raster: withIcon(rasterize(text, { color: color || dc, font: state.font }, cat),
        icon(ref, state.icon_size, band), state.icon_pos),
      mode: state.mode, band,
    });
    if (state.layout === "double")
      return [{ lines: [mk(state.lines[0], state.color, "top", state.icon),
        mk(state.lines[1] || "", state.color2 || state.color, "bottom", state.icon2)] }];
    return [{ lines: [mk(state.lines[0], state.color, "middle", state.icon)] }];
  }
  const screens = [];
  const pages = state.pages || [];
  for (let i = 0; i < pages.length; i++) {
    const p = pages[i];
    const line = (pg) => {
      const band = pg.position === "top" ? "top" : pg.position === "bottom" ? "bottom" : "middle";
      const al = pg.anim && defaults.anim ? defaults.anim(pg.anim, pg.mode || "hold") : null;
      if (al) return al;
      return {
        raster: withIcon(rasterize(pg.text, { color: pg.color || dc, font: pg.font || defaults.font }, cat),
          icon(pg.icon, pg.icon_size, band), pg.icon_pos),
        mode: pg.mode || "hold",
        band,
      };
    };
    if (p.position === "top" && pages[i + 1]?.position === "bottom") {
      const secs = Math.max(p.duration || 0, pages[i + 1].duration || 0);
      screens.push({ lines: [line(p), line(pages[i + 1])], duration: secs || null });
      i++;
    } else screens.push({ lines: [line(p)], duration: p.duration || null });
  }
  // Pi-timed rotation: once any page sets seconds, untimed pages use the server default
  if (screens.length > 1 && screens.some((s) => s.duration)) {
    for (const s of screens) s.duration ||= defaults.rotationSeconds || 5;
  } else {
    for (const s of screens) s.duration = null;
  }
  return screens.length ? screens : [{ lines: [] }];
}

// ---------------------------------------------------------------- timing
const SCROLL_PX_PER_MS = 0.06;
const TRANSITION_MS = 700;
const HOLD_MS = 2800;
const SCROLLERS = new Set(["rotate", "scroll", "compressed_rotate"]);

function lineDuration(line) {
  if (line.anim) {
    const cycle = line.anim.delays.reduce((s, d) => s + d, 0);
    return line.anim.repeat ? cycle * line.anim.repeat + line.anim.holdLast : Math.max(cycle, 1500);
  }
  const W = line.raster.cols.length;
  if (SCROLLERS.has(line.mode) || (line.mode === "hold" && W > COLS)) return (COLS + W) / SCROLL_PX_PER_MS;
  if (line.mode === "hold" || line.mode === "flash" || line.mode === "clock") return HOLD_MS + TRANSITION_MS;
  return TRANSITION_MS + HOLD_MS;
}

function hash(x, y) {
  let h = (x * 374761393 + y * 668265263) ^ 0x5bd1e995;
  h = (h ^ (h >>> 13)) * 1274126177;
  return ((h ^ (h >>> 16)) >>> 0) / 4294967295;
}

// ---------------------------------------------------------------- matrix
export class LedMatrix {
  constructor(canvas, cat, { pitch = 6 } = {}) {
    this.canvas = canvas;
    this.cat = cat;
    this.pitch = pitch;
    this.css = Object.fromEntries(cat.colors.map((c) => [c.name, c.css]));
    this.program = [{ lines: [] }];
    this.t0 = performance.now();
    this.fb = new Array(COLS * ROWS);
    this._setupCanvas();
    this._loop = this._loop.bind(this);
    requestAnimationFrame(this._loop);
  }

  _setupCanvas() {
    const dpr = window.devicePixelRatio || 1;
    const p = this.pitch;
    this.canvas.width = COLS * p * dpr;
    this.canvas.height = ROWS * p * dpr;
    this.ctx = this.canvas.getContext("2d");
    this.ctx.scale(dpr, dpr);
    // pre-render the "off" LED grid
    this.bg = document.createElement("canvas");
    this.bg.width = this.canvas.width;
    this.bg.height = this.canvas.height;
    const b = this.bg.getContext("2d");
    b.scale(dpr, dpr);
    b.fillStyle = "#0b0605";
    b.fillRect(0, 0, COLS * p, ROWS * p);
    b.fillStyle = "#2a1612";
    for (let y = 0; y < ROWS; y++)
      for (let x = 0; x < COLS; x++) {
        b.beginPath();
        b.arc(x * p + p / 2, y * p + p / 2, p * 0.36, 0, Math.PI * 2);
        b.fill();
      }
  }

  /** keepTime: don't restart animations (mirrors a zero-flicker STRING update). */
  setProgram(program, { keepTime = false } = {}) {
    this.program = program;
    if (!keepTime) this.t0 = performance.now();
  }

  _resolve(color, x, t) {
    if (color === "rainbow" || color === "rainbow2") {
      const step = color === "rainbow" ? 6 : 12;
      return RAINBOW[Math.floor((x + t / 40) / step) % RAINBOW.length];
    }
    const css = this.css[color];
    return css && css.startsWith("#") ? css : TRI.amber;
  }

  _drawLine(line, t, now) {
    const { mode, band } = line;
    const raster = line.anim ? animRaster(line.anim, t) : line.raster;
    const W = raster.cols.length;
    const h = raster.h;
    const [by0, bh] = band === "top" ? [0, 8] : band === "bottom" ? [8, 8] : [0, 16];
    const baseY = by0 + Math.max(0, Math.floor((bh - h) / 2));
    const centerX = Math.floor((COLS - Math.min(W, COLS)) / 2);
    const p = Math.min(1, t / TRANSITION_MS); // transition progress
    let x0 = centerX, dy = 0, visible = true, mask = null;

    const scroll = SCROLLERS.has(mode) || (mode === "hold" && W > COLS && !line.anim);
    if (scroll) x0 = Math.round(COLS - t * SCROLL_PX_PER_MS);
    else switch (mode) {
      case "flash": visible = Math.floor(t / 450) % 2 === 0; break;
      case "roll_up": dy = Math.round((1 - p) * bh); break;
      case "roll_down": dy = -Math.round((1 - p) * bh); break;
      case "roll_left": x0 = Math.round(centerX + (1 - p) * (COLS - centerX)); break;
      case "roll_right": x0 = Math.round(centerX - (1 - p) * (centerX + W)); break;
      case "roll_in": dy = 0; mask = (x) => Math.abs(x - COLS / 2) <= p * COLS / 2; break;
      case "roll_out": mask = (x) => Math.abs(x - COLS / 2) >= (1 - p) * COLS / 2; break;
      case "wipe_up": mask = (x, y) => y >= by0 + bh * (1 - p); break;
      case "wipe_down": mask = (x, y) => y < by0 + bh * p; break;
      case "wipe_left": mask = (x) => x >= COLS * (1 - p); break;
      case "wipe_right": mask = (x) => x < COLS * p; break;
      case "wipe_in": mask = (x) => Math.abs(x - COLS / 2) >= (1 - p) * COLS / 2; break;
      case "wipe_out": mask = (x) => Math.abs(x - COLS / 2) <= p * COLS / 2; break;
      case "explode": case "special": case "automode":
        mask = (x, y) => hash(x, y) < p * 1.05; break;
    }
    if (mode === "special" && t > TRANSITION_MS) {
      mask = (x, y) => hash(x + Math.floor(now / 120), y) > 0.08; // twinkle
    }
    if (!visible) return;
    const blinkOff = Math.floor(now / 400) % 2 === 1;
    for (let i = 0; i < W; i++) {
      const X = x0 + i;
      if (X < 0 || X >= COLS) continue;
      const col = raster.cols[i];
      if (col.flash && blinkOff) continue;
      for (let r = 0; r < h; r++) {
        if (!col.bits[r]) continue;
        const Y = baseY + r + dy;
        if (Y < by0 || Y >= by0 + bh || Y >= ROWS) continue;
        if (mask && !mask(X, Y)) continue;
        this.fb[Y * COLS + X] = this._resolve(col.pix ? col.pix[r] : col.color, X, now);
      }
    }
  }

  _frame(now) {
    this.fb.fill(null);
    const prog = this.program;
    const durations = prog.map((s) =>
      s.duration ? s.duration * 1000 : Math.max(1500, ...s.lines.map(lineDuration)));
    const total = durations.reduce((a, b) => a + b, 0);
    let t = (now - this.t0) % total;
    let idx = 0;
    while (t >= durations[idx]) t -= durations[idx++];
    for (const line of prog[idx].lines) this._drawLine(line, t, now);
  }

  _loop(now) {
    this._frame(now);
    const { ctx, pitch: p } = this;
    ctx.drawImage(this.bg, 0, 0, COLS * p, ROWS * p);
    const groups = new Map();
    this.fb.forEach((c, i) => {
      if (!c) return;
      if (!groups.has(c)) groups.set(c, []);
      groups.get(c).push(i);
    });
    for (const [color, idxs] of groups) {
      ctx.fillStyle = color;
      ctx.shadowColor = color;
      ctx.shadowBlur = p * 0.8;
      ctx.beginPath();
      for (const i of idxs) {
        const x = (i % COLS) * p + p / 2, y = Math.floor(i / COLS) * p + p / 2;
        ctx.moveTo(x + p * 0.4, y);
        ctx.arc(x, y, p * 0.4, 0, Math.PI * 2);
      }
      ctx.fill();
    }
    ctx.shadowBlur = 0;
    requestAnimationFrame(this._loop);
  }
}
