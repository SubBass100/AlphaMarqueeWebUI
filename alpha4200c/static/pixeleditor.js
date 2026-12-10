// Pixel editor for sign pictures (icons and animation frames).
// Pixels use the project palette: "." off, "R" red, "G" green, "A" amber.

export const PAL = { ".": null, R: "#ff2a14", G: "#2bff3a", A: "#ffa000" };
export const BRUSHES = [
  { ch: ".", label: "Off" }, { ch: "R", label: "Red" }, { ch: "G", label: "Green" }, { ch: "A", label: "Amber" },
];

export const blank = (w, h) => Array.from({ length: h }, () => ".".repeat(w));

/** Resize rows to w x h, keeping the top-left content. */
export function resize(rows, w, h) {
  return Array.from({ length: h }, (_, y) => {
    const r = rows[y] || "";
    return (r + ".".repeat(w)).slice(0, w);
  });
}

/** Draw pixel rows as LEDs (the "true LED look"). */
export function drawLed(canvas, rows, { pitch = 4, offColor = "#2a1612", bg = "#0b0605", dpr = window.devicePixelRatio || 1 } = {}) {
  const h = rows.length, w = rows[0]?.length || 0;
  canvas.width = Math.max(1, w * pitch * dpr);
  canvas.height = Math.max(1, h * pitch * dpr);
  canvas.style.width = `${w * pitch}px`;
  canvas.style.height = `${h * pitch}px`;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w * pitch, h * pitch);
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      const c = PAL[rows[y][x]];
      ctx.fillStyle = c || offColor;
      ctx.beginPath();
      ctx.arc(x * pitch + pitch / 2, y * pitch + pitch / 2, pitch * (c ? 0.42 : 0.34), 0, Math.PI * 2);
      ctx.fill();
    }
}

/** Click/drag pixel editor on a <canvas>. */
export class PixelEditor {
  constructor(canvas, { width = 16, height = 16, maxCell = 22, minCell = 3, onchange = () => {} } = {}) {
    this.canvas = canvas;
    this.maxCell = maxCell;
    this.minCell = minCell;
    this.onchange = onchange;
    this.brush = "R";
    this.tool = "paint"; // paint | fill
    this.onion = null; // rows of a previous frame, drawn faintly
    this.grid = blank(width, height).map((r) => r.split(""));
    this._painting = false;
    canvas.style.touchAction = "none";
    canvas.addEventListener("pointerdown", (e) => this._down(e));
    canvas.addEventListener("pointermove", (e) => this._move(e));
    window.addEventListener("pointerup", () => this._up());
    new ResizeObserver(() => this.render()).observe(canvas.parentElement);
    this.render();
  }

  get width() { return this.grid[0]?.length || 0; }
  get height() { return this.grid.length; }
  rows() { return this.grid.map((r) => r.join("")); }

  setRows(rows, { silent = false } = {}) {
    this.grid = rows.map((r) => r.split(""));
    this.render();
    if (!silent) this.onchange();
  }

  setSize(w, h) { this.setRows(resize(this.rows(), w, h)); }
  clear() { this.setRows(blank(this.width, this.height)); }
  flipH() { this.setRows(this.rows().map((r) => [...r].reverse().join(""))); }
  flipV() { this.setRows([...this.rows()].reverse()); }

  /** Move the picture by dx, dy pixels (pixels that fall off are lost). */
  shift(dx, dy) {
    const w = this.width, h = this.height, src = this.rows();
    const out = blank(w, h).map((r) => r.split(""));
    for (let y = 0; y < h; y++)
      for (let x = 0; x < w; x++) {
        const X = x + dx, Y = y + dy;
        if (X >= 0 && X < w && Y >= 0 && Y < h) out[Y][X] = src[y][x];
      }
    this.setRows(out.map((r) => r.join("")));
  }

  fill(x, y) {
    const target = this.grid[y][x];
    if (target === this.brush) return;
    const stack = [[x, y]];
    while (stack.length) {
      const [cx, cy] = stack.pop();
      if (cx < 0 || cy < 0 || cx >= this.width || cy >= this.height || this.grid[cy][cx] !== target) continue;
      this.grid[cy][cx] = this.brush;
      stack.push([cx + 1, cy], [cx - 1, cy], [cx, cy + 1], [cx, cy - 1]);
    }
    this.render();
    this.onchange();
  }

  _cellAt(e) {
    const r = this.canvas.getBoundingClientRect();
    const x = Math.floor(((e.clientX - r.left) / r.width) * this.width);
    const y = Math.floor(((e.clientY - r.top) / r.height) * this.height);
    return x >= 0 && y >= 0 && x < this.width && y < this.height ? [x, y] : null;
  }

  _down(e) {
    const c = this._cellAt(e);
    if (!c) return;
    e.preventDefault();
    if (this.tool === "fill") return this.fill(...c);
    this._painting = true;
    this.canvas.setPointerCapture?.(e.pointerId);
    this._paint(c);
  }

  _move(e) {
    if (!this._painting) return;
    const c = this._cellAt(e);
    if (c) this._paint(c);
  }

  _up() {
    if (this._painting) {
      this._painting = false;
      this.onchange();
    }
  }

  _paint([x, y]) {
    if (this.grid[y][x] === this.brush) return;
    this.grid[y][x] = this.brush;
    this.render();
  }

  render() {
    const w = this.width, h = this.height;
    const avail = (this.canvas.parentElement?.clientWidth || 400) - 4;
    const cell = Math.max(this.minCell, Math.min(this.maxCell, Math.floor(avail / w)));
    const dpr = window.devicePixelRatio || 1;
    this.canvas.width = w * cell * dpr;
    this.canvas.height = h * cell * dpr;
    this.canvas.style.width = `${w * cell}px`;
    this.canvas.style.height = `${h * cell}px`;
    const ctx = this.canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#0b0605";
    ctx.fillRect(0, 0, w * cell, h * cell);
    for (let y = 0; y < h; y++)
      for (let x = 0; x < w; x++) {
        const ch = this.grid[y][x];
        let color = PAL[ch];
        if (!color && this.onion?.[y]?.[x] && PAL[this.onion[y][x]]) {
          ctx.globalAlpha = 0.25;
          ctx.fillStyle = PAL[this.onion[y][x]];
          ctx.fillRect(x * cell + 1, y * cell + 1, cell - 2, cell - 2);
          ctx.globalAlpha = 1;
          continue;
        }
        ctx.fillStyle = color || "#24130f";
        ctx.fillRect(x * cell + 1, y * cell + 1, cell - 2, cell - 2);
      }
    if (cell >= 6) { // 8-pixel guides
      ctx.strokeStyle = "rgba(255,255,255,0.12)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 8; x < w; x += 8) { ctx.moveTo(x * cell + 0.5, 0); ctx.lineTo(x * cell + 0.5, h * cell); }
      for (let y = 8; y < h; y += 8) { ctx.moveTo(0, y * cell + 0.5); ctx.lineTo(w * cell, y * cell + 0.5); }
      ctx.stroke();
    }
  }
}

/** Brush/tool toolbar wired to an editor. Returns { el, sync }. */
export function toolbar(editor, { onTool } = {}) {
  const el = document.createElement("div");
  el.className = "px-toolbar";
  const btns = [];
  const mk = (label, title, fn, cls = "") => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `small-btn ${cls}`;
    b.textContent = label;
    b.title = title;
    b.onclick = fn;
    el.append(b);
    return b;
  };
  for (const br of BRUSHES) {
    const b = mk(br.label, `${br.label} brush`, () => { editor.brush = br.ch; sync(); }, "brush");
    b.dataset.brush = br.ch;
    b.style.setProperty("--sw", PAL[br.ch] || "#24130f");
    btns.push(b);
  }
  const fillBtn = mk("Fill", "Fill an area with the brush colour (click a pixel)", () => {
    editor.tool = editor.tool === "fill" ? "paint" : "fill"; sync(); onTool?.();
  });
  mk("Clear", "Clear all pixels", () => editor.clear());
  mk("⇋", "Flip left-right", () => editor.flipH(), "ghost");
  mk("⇵", "Flip upside down", () => editor.flipV(), "ghost");
  mk("←", "Shift left", () => editor.shift(-1, 0), "ghost");
  mk("→", "Shift right", () => editor.shift(1, 0), "ghost");
  mk("↑", "Shift up", () => editor.shift(0, -1), "ghost");
  mk("↓", "Shift down", () => editor.shift(0, 1), "ghost");
  function sync() {
    for (const b of btns) b.classList.toggle("active", b.dataset.brush === editor.brush);
    fillBtn.classList.toggle("active", editor.tool === "fill");
  }
  sync();
  return { el, sync };
}
