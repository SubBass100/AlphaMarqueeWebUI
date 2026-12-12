# CLAUDE.md — Alpha 4200C LED Sign Controller

Notes for future Claude sessions (and humans). Read this before you change the
serial or protocol code. The hardware facts below were **verified on the real
device**. Anything marked *(unverified)* comes from the protocol spec and has
not been checked on this sign yet.

## What this project is

A Python service that drives an **Adaptive Micro Systems Alpha 4200C** LED
marquee over RS-485 and exposes it through:

- a FastAPI REST API (`/api/...`)
- a vanilla HTML/CSS/JS dashboard with a 200x16 LED preview (served at `/`)
- an MQTT bridge (`<base>/text|live|alert|clear|preset|playlist` in, `<base>/status` out)
- a weekly scheduler (saved playlists at set times, "off" time that blanks the sign)

```
alpha4200c/            Python package
  protocol.py          pure functions: framing, control codes, tag translation (no I/O)
  transport.py         SerialLink: THE ONLY code that touches /dev/ttyUSB0 (queue + writer thread)
  sign.py              AlphaSign: protocol commands -> SerialLink (allocate, write text/string)
  display.py           DisplayManager: state, zero-flicker live frame, alerts, persistence
  dynamic.py           Resolver: {date} {days_until:MM-DD} {forecast}... tokens (pure, clock injectable)
  weather.py           WeatherService: Open-Meteo fetch + cache thread, location (SQLite kv)
  models.py            pydantic request/state models
  presets.py           SQLite preset store + key/value store (last state)
  mqtt_bridge.py       paho-mqtt v2 client
  scheduler.py         Scheduler thread: playlist rules + off periods (Pi local clock, injectable)
  api.py               FastAPI app factory + routes + static UI
  config.py            config.yaml + .env + ALPHA_* env overrides
  graphics.py          Picture, built-in icons, GraphicsLibrary, PictureSlots (upload cache), anim_program
  graphics_format.py   alpha-anim JSON validation/normalization/bake (docs/animation-format.md)
  bitmapfont.py        5/7/10-high bitmap fonts for "over" text baked into frames
  imageimport.py       GIF/PNG -> alpha-anim frames (Pillow)
  static/              index.html, style.css, app.js, preview.js (LED simulator),
                       graphics.js (icons, import/export), pixeleditor.js, animbuilder.js,
                       schedule.js (saved playlists + Schedule card)
scripts/setup_pi.sh    creates .venv, installs deps, optional systemd install
scripts/send_raw.py    CLI for hardware debugging (bypasses the web service)
deploy/                systemd unit + optional udev rule
tests/                 pytest (runs without hardware, mock transport)
```

## Hardware (verified)

| Item | Value |
|---|---|
| Host | Raspberry Pi 3, 64-bit Raspberry Pi OS |
| Adapter | HU-107 FTDI USB-to-RS485, at `/dev/ttyUSB0` |
| Serial | **9600 baud, 8N1**, no flow control |
| Sign jack | Bottom RJ12 (6P6C), labelled `RS-485 IN OR RS-232 IN` |
| Display | Alpha 4200C, 200x16 px, tri-color (red, green, amber), 1-line or 2-line |

Wiring (tested and working):

| RJ12 pin | HU-107 terminal | Signal |
|---|---|---|
| 2 | `1` | `T/R+` / `A` |
| 5 | `2` | `T/R-` / `B` |
| 1 (optional) | `5` | `GND` |

- The HU-107 switches RS-485 direction by itself. The service **only writes**
  and never reads the sign back, so treat every write as fire-and-forget. The
  service cannot tell whether the sign accepted a packet, or whether the sign
  was power-cycled (which wipes its memory). `POST /api/reinit` allocates the
  memory again and redraws the current state.
- The user running the service must be in the `dialout` group.
- If the device path moves between `ttyUSB0` and `ttyUSB1`, use
  `deploy/99-alpha-sign.rules` to get a stable `/dev/alpha-sign` symlink.

## Python environment rules (Raspberry Pi OS)

- **Never run `pip install` globally.** Raspberry Pi OS (Bookworm+) enforces
  PEP 668 and refuses with `externally-managed-environment`. Always use the
  project `.venv`: `./scripts/setup_pi.sh` creates it, or run
  `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
- `python3-serial` is installed via apt system-wide. The venv installs its own
  `pyserial` from `requirements.txt` (pure Python), so it does not need
  `--system-site-packages`.
- `python3-venv` must be installed via apt (the setup script does this).

## Alpha Sign Communications Protocol: what we use

### Packet framing (`protocol.frame`)

```
NUL x5+  SOH  'Z'  '00'  STX  <command payload>  EOT
\x00*5   \x01  Z    00   \x02   ...               \x04
```
- At least 5 NULs let the sign auto-baud and sync. `serial.wakeup_nuls` can
  raise this, but never set it below 5.
- Type `Z` means all sign types. Address `00` means broadcast. Both are
  configurable (`sign.type_code`, `sign.address`).
- No checksum is used. The optional ETX + checksum form exists but is not needed.

### Commands used

| Command | Payload | Purpose |
|---|---|---|
| Write SPECIAL / memory config | `E$` + entries | Allocate files. **Wipes all sign files.** |
| Write TEXT | `A` + label + `ESC pos mode` + text ... | Normal message, restarts animation |
| Write STRING | `G` + label + text | Updates in place, **no animation restart** |

Memory configuration entries (`protocol.memory_config`):
- TEXT file: `label 'A' 'U' SSSS 'FF00'` (unlocked; start `FF` = always)
- STRING file: `label 'B' 'L' SSSS '0000'` (locked)
- `SSSS` = size in bytes as 4 uppercase hex digits. The maximum STRING size is
  **125 (0x007D)**.

Files allocated at startup (`sign.allocate_on_startup: true`):
- TEXT `A`: the only text file. It holds normal messages, rotations, alerts,
  and the live frame. Size `sign.text_file_size` (default 1024).
- STRING `1`: live line 1 (or the only line). STRING `2`: live line 2.
  Size `sign.string_size` (default 64, max 125).
- STRING pool `3`..`9`, `B`.. (first `sign.string_pool_size`, default 8):
  used by blank-free playlists (see Rotation playlists).

- SMALL DOTS PICTURE pools: icons `O`.. (first `sign.icon_pool_size`, default
  8, each 16x16), then animation frames (`sign.anim_pool_size`, default 0,
  each `anim_frame_height` x `anim_frame_width`). Labels `O`..`Z` then
  `a`..`u` (33 in total, `sign.PICTURE_LABELS`). With both pools at 0 the
  allocation is byte-for-byte the one earlier versions sent.

The sign silently ignores writes to labels that were not allocated. If text
stops appearing after a sign power cycle, call `POST /api/reinit`.

### Pictures: SMALL DOTS PICTURE files

Codes are from the Alpha protocol spec as implemented by the `alphasign` and
`alphasignpy` libraries (the spec PDF could not be fetched from the dev
container). Byte-exact tests: `tests/test_pictures_protocol.py`.

**Verified on the real 4200C** (`send_raw.py --icon-test`, label `O`): the
memory entry, the write command with the 100 ms pause, the pixel codes and
orientation (row 0 = top, column 0 = left), the `\x14` call, and a 16x16
icon lining up well beside 5-high, 7-high, 10-high and full-height text.
**Still unverified:** whether re-uploading a visible picture blanks the
sign (so `picture_upload_blanks` stays `true`), lowercase labels `a`..`u`
(run `--icon-test --label a`), an 8x8 picture in a 16x16 file, animations
and the no-hold timing.

| What | Bytes |
|---|---|
| Memory-config entry | label `D` `L` HH WW `2000` (HH/WW = height/width, 2 hex each; `2000` = tri-colour, `1000` = mono) |
| Write picture | `I` label HH WW, **pause >= 100 ms**, then one row per line of pixel chars, each row ended by CR (`\x0d`) |
| Pixel chars | `0` off, `1` red, `2` green, `3` amber (`4`-`8` exist on 8-colour signs) |
| Show in TEXT | `\x14` + label, inline with the text |

- Limits: height 1..31 (0x1F), width 1..255.
- The 100 ms pause between the header and the rows is sent by
  `SerialLink` (`submit(list_of_chunks, chunk_pause=...)`, built by
  `protocol.frame_parts`). The rest of the code never sleeps mid-packet.
- Internally pixels are the 1-char palette `.` off, `R` red, `G` green,
  `A` amber (also the `alpha-anim` JSON format); `protocol.write_picture`
  translates to the sign's digits.
- Upload cost at 9600 baud: about 0.3 s for 16x16, 3.4 s for 200x16
  (`protocol.picture_bytes` / `upload_seconds`).
- Hardware test: `scripts/send_raw.py --icon-test` (stop the service first).
  It checks that pictures display, the colour codes and orientation, how
  icons align with each font, whether re-uploading a visible picture blanks
  the sign, and whether an 8x8 picture fits in a 16x16 file. Record the
  results here and set `sign.picture_upload_blanks` accordingly.

### Icons beside text (`graphics.py`, `DisplayManager`)

- References: `icon` / `icon2` (bottom line) on requests, `icon` on pages
  and live states: a saved icon's id or name (SQLite `graphics` table, kind
  `icon`, data `{"rows": [...]}`), else a built-in name (`sun`, `cloud`,
  `rain`, `snow`, `tree`, `heart`, `arrow_left`, `arrow_right`, `coffee`,
  `bell`, `star`, `warning`; `builtin:` prefix optional). `icon_size` 16/8/7
  picks the built-in size (default 16 on one line, 8 on two lines);
  `icon_pos` left/right/both. A 2-line page with a >8-high icon is a 422.
  The state stores the reference; it is resolved at render time (a deleted
  icon just disappears).
- Frames: TEXT `ESC pos mode [\x14 L] colour font text [\x14 L]`; live
  `[\x14 L] colour font \x10 1 [\x14 L]`, so live/dynamic text still only
  sends `G1...` (`_render_live` frame key is the frame itself).
- `PictureSlots` (one per pool) remembers which picture is in which file
  (`on_sign`, keyed by a hash of the pixels). `plan()` reuses a file that
  already holds the picture (no upload), else picks an empty or least
  recently used file **not on screen** (`_visible_icons`). Pictures are
  uploaded before the TEXT that calls them. `_allocate` resets the cache.
- Seamless playlists: the icon is part of the frame, so every screen must
  have the same icon layout (place and size) per line. Different pictures in
  the same place are swapped by re-uploading the visible file, which is only
  done when `sign.picture_upload_blanks` is false; otherwise the planner
  returns None and the play-once sequence (all icons in their own files) or
  Pi switching is used. The sequence needs every icon of the playlist in
  the pool at once (`PoolFull` -> Pi switching).
- Saving a changed icon calls `DisplayManager.redraw()` (uploads only what
  changed; a rotation restarts).
- Dashboard: `static/graphics.js` (library, picker, icon editor),
  `static/pixeleditor.js` (shared canvas editor + LED renderer),
  `preview.js` `withIcon()` draws icons in the simulator. Picker values and
  the icon editor are part of the autosaved draft.

### `alpha-anim` JSON format (`graphics_format.py`, `bitmapfont.py`)

- Spec for users/AIs: `docs/animation-format.md`. Keep it and
  `graphics_format.validate` in step (`tests/test_format.py` checks every
  example in the doc validates).
- `validate(doc)` returns a normalized dict (frames with explicit `rows` and
  `delay_ms`, sprites expanded, palette aliases resolved to `.RGA`) or raises
  `FormatError(errors=[{path, message}])`; messages name frame, row and
  column. Unknown keys are warnings, not errors. Stand-in pixel characters
  (`FALLBACK_CHARS`: `Y`/`y` yellow -> amber, lower-case `r g a`, space,
  the sign digits `0-3`) are accepted with one warning each when the
  palette doesn't define them (AIs often write `Y` for yellow).
- `bake()` draws "over" text layers into the frames with `bitmapfont`
  (approximations of the sign's 5/7/10-high fonts, *not* pixel-exact).
  "area" text is sent as real sign text beside the picture.
- `POST /api/graphics/validate` returns `{ok, errors, warnings, normalized,
  stats, preview}` and never saves. The dashboard's `importBox()`
  (`graphics.js`) uses it for file import and pasted JSON.

### Animations (`graphics.anim_program`, `DisplayManager._anim_segments`)

- Stored in the `graphics` table (kind `animation`, data = the normalized
  `alpha-anim` document). `GET/POST /api/animations`, `GET/PUT/DELETE
  /api/animations/{id}`, `GET /api/animations/{id}/export`. Shown with
  `{"anim": id-or-name}` on `/api/display` (and MQTT `<base>/text` JSON) or
  as a playlist page `{"anim": ...}`. Off until `sign.anim_pool_size` > 0.
- Frames go into the anim picture pool (its own `PictureSlots`; keys are
  namespaced `anim:` so they never mix with icons). Distinct frames are
  uploaded once; identical frames share a file. With no "area" text and
  200x16 frame files a frame is padded to the whole sign (exact x/y);
  otherwise it keeps its width, is padded to 16 rows at its y, and the
  sign's own text goes beside it.
- The sign plays it from TEXT `A`: one hold-mode page per frame step,
  each `[\x09] \x14 L [area text]`. A frame's delay becomes n hold pages
  (`hold_seconds` each) + m no-hold pages (`\x09`, `nohold_seconds` each,
  *unverified* default 0.25 s; the dashboard has a fast-frame test).
  So timing is approximate and frames shorter than `nohold_seconds` play
  slower (`anim_report` warns). The page's mode/special applies to the
  first page (transition in).
- `repeat` 0: one cycle, the sign loops it. `repeat` N shown alone: N cycles
  then the last frame for `hold_last_ms` (default
  `sign.anim_hold_last_seconds`), then a timer (`_arm_anim`/`_settle_anim`)
  rewrites TEXT with only the last frame (hold replacing identical hold:
  invisible). In a timed playlist: enough cycles to fill the page's
  seconds (repeat 0), or N cycles then last-frame hold pages. Animation
  pages are never seamless (STRING swaps can't carry pictures) and use the
  sign-run sequence, falling back to Pi switching when all frames of the
  playlist don't fit the pool at once.
- `DisplayManager.anim_report(doc)` (in `/api/graphics/validate` as `sign`,
  and in animation responses): fits, errors (pool off, too many frames,
  frame size, TEXT size), warnings (too fast, timing off by >25%), upload
  seconds, pages, cycle seconds.
- Dashboard tabs: "Messages" and "Icons & animations" (`setTab` in `app.js`;
  `#messages`/`#graphics` in the URL, saved in the draft as `tab`). On the
  graphics tab the preview card is sticky and follows the editor being used
  (`graphicsPreview`): the animation plays live as it is drawn, an icon is
  shown beside the message text. "Show on sign" saves first, then sends.
- Dashboard: `static/animbuilder.js` (builder, saved list, preview lines;
  the builder state is in the draft as `animBuilder`), `preview.js`
  `animLine()`/`bakeOver()` (approximate client-side bake for the preview).
- Tests: `tests/test_animations.py` (byte-exact frames and pages).

### GIF/PNG import (`imageimport.py`, `POST /api/graphics/import-image`)

- Body: `{data: base64 or data: URL, kind, width, height, x, y, fit
  (fit|fill|stretch), scale, offset_x, offset_y, threshold, invert,
  max_frames, repeat, name}`. Returns the same report as
  `/api/graphics/validate` (plus image warnings); saves nothing. The
  dashboard's `imageImportBox()` (icon editor and animation builder) then
  loads `normalized` frames into the editor.
- Each frame is composited on black (transparent = off), scaled (NEAREST
  when enlarging, BOX when shrinking), centred plus offset. Pixels: max(r,g,b)
  below `threshold` -> off; saturation < 0.25 -> amber; else nearest hue of
  red 0, amber 40, green 120 degrees. GIF delays are kept (min 20 ms);
  frames that look identical on the sign are merged (delays add up).
- Needs Pillow (`requirements.txt`); on the Pi it comes as a wheel, so
  `pip install -r requirements.txt` in the venv is enough.

### Zero-flicker live updates (`DisplayManager._render_live`)

1. Write TEXT `A` **once**, as a "frame" that holds the position, mode, color
   and font, and then embeds the string with `\x10` + label:
   - single line: `AA ESC ' ' 'b' <color><font> \x10 '1'`
   - two lines: `AA ESC '"' 'b' <c1><f> \x10 '1'  ESC '&' 'b' <c2><f> \x10 '2'`
2. For every update after that, send only `G1<text>` (and `G2<text>`). The sign
   swaps characters in place, so there is no flicker and no restart of the
   scroll or transition.
3. `DisplayManager` caches the frame it last wrote (`_frame_on_sign`) and the
   string contents. It rewrites the TEXT frame only when the layout, color,
   font or mode changes. Unchanged strings are not resent.
4. Any normal TEXT write, a clear, an alert, or a re-allocate invalidates the
   cached frame, so the next live update rewrites it first.

Constraints:
- **STRING files hold printable ASCII only.** Color and font come from the
  TEXT frame. `{tags}` in live text are removed, not translated.
- In a live update, an omitted `color`, `font`, `mode` or `layout` field
  **inherits from the current live frame**. A bare text update is therefore
  always the zero-flicker path. This is what plain-text MQTT `<base>/live`
  relies on.

### Display positions (byte after ESC)

`' '` middle/single line, `'"'` top line, `'&'` bottom line, `'0'` fill,
`'1'` left, `'2'` right. A top segment followed by a bottom segment in the
same TEXT file is shown at the same time on two-line signs *(behavior
unverified on this unit)*.

### Control-code tables (single source of truth: `protocol.py`)

UI dropdowns, tag parsing, and the preview metadata (`GET /api/catalog`) all
come from the `COLORS`, `FONTS`, `MODES` and `SPECIAL_MODES` dictionaries in
`protocol.py`. To fix a code, edit it there, nowhere else.

**Discrepancies between the original project brief and the published spec.**
The code follows the spec. Check each one on the sign and update `protocol.py`
if the hardware disagrees:

| Brief said | Spec / this code | Notes |
|---|---|---|
| `\x1c8` = Rainbow | `\x1c8` = **Yellow**, `\x1c9` = Rainbow 1, `\x1cA` = Rainbow 2 | `rainbow` -> `\x1c9` |
| `\x1a6` = 16-high full height | `\x1a6` = **10-high std**, `\x1a9` = full height std, `\x1a8` = full height fancy | `full` -> `\x1a9`, `10high` -> `\x1a6` |
| `\x1b o` = Compressed Rotate | `o` = **Automode**, `t` = Compressed Rotate | `compressed_rotate` -> `t`, `automode` -> `o` |

Colors (`\x1c` + code): `1` red, `2` green, `3` amber, `4` dim red, `5` dim
green, `6` brown, `7` orange, `8` yellow, `9` rainbow1, `A` rainbow2, `B` color
mix, `C` autocolor. On a tri-color sign, yellow, orange and brown are red/green
mixes.

Fonts (`\x1a` + code): `1` 5-high, `2` 5 stroke, `3` 7-high, `4` 7 stroke,
`5` 7 fancy, `6` 10-high, `7` 7 shadow, `8` full fancy, `9` full std,
`:` 7 shadow fancy, `;` 5 wide, `<` 7 wide, `=` 7 fancy wide, `>` 5 wide stroke.
In a two-line layout, use 7-high or smaller fonts.

Modes (after `ESC pos`): `a` rotate, `b` hold, `c` flash, `e` roll up,
`f` roll down, `g` roll left, `h` roll right, `i`/`j`/`k`/`l` wipe
up/down/left/right, `m` scroll, `o` automode, `p` roll in, `q` roll out,
`r` wipe in, `s` wipe out, `t` compressed rotate, `u` explode, `v` clock,
`n`+X special (`0` twinkle, `1` sparkle, `2` snow, `3` interlock, `4` switch,
`5` slide, `6` spray, `7` starburst, `8` welcome, `9` slot machine, ...).

Other in-text codes: `\x0d` newline, `\x0c` new page, `\x13` call time,
`\x10X` call string X, `\x15`..`\x19` speed 1-5, `\x09` no-hold,
`\x071`/`\x070` flash chars on/off, `\x12`/`\x11` wide on/off.

### User markup tags (`protocol.translate_tags`)

User text never carries raw control bytes. `protocol.sanitize` drops every byte
outside printable ASCII, which prevents injecting `E$` or other packets.
Formatting goes through `{tags}`: `{red}` `{green}` `{amber}` `{yellow}`
`{orange}` `{rainbow}` `{mix}` ..., fonts `{7high}` or `{font:7high}`,
`{speed:1-5}`, `{nohold}`, `{flash}`/`{/flash}`, `{wide}`/`{/wide}`, `{nl}`,
`{page}`, `{time}`. Write `{{` for a literal `{`. Unknown tags stay as literal
text.

## Dynamic content (`dynamic.py`, `weather.py`)

Dynamic tokens are a **second, separate tag namespace**. They are replaced with
text on the Pi before `protocol.translate_tags`, so they never reach the sign
as codes:
`{date[:strftime]}`, `{days_until:MM-DD|YYYY-MM-DD}`, `{days_label:...}`,
`{days_since:...}`, `{temp}` `{high}` `{low}` `{unit}` `{conditions}` `{rain}`
`{forecast}`. A bad argument resolves to `??`; missing weather resolves to `--`.

- State stores the **template**. Tokens are resolved at render time in
  `DisplayManager` (`_page_segment` for TEXT, `_live_lines` for live strings,
  where tags are stripped and the text truncated *after* resolution).
  `snapshot()["rendered"]` holds the resolved view that the dashboard's
  "On sign" preview and MQTT status use. `snapshot()["dynamic"]` flags
  templates.
- `DisplayManager.start_ticker()` calls `refresh_dynamic()` every
  `sign.dynamic_refresh_seconds` (default 20 s). It renders with `force=False`:
  TEXT is rewritten only if the resolved segments differ from `_text_on_sign`,
  and live strings only if they changed (the existing zero-flicker cache).
  Static messages are therefore never resent. Explicit user sends always
  write (`force=True`).
- Dates use the **Pi's local clock and timezone**. Make sure NTP and the
  timezone are right (`timedatectl`). `%-d` (no zero padding) is used by
  default; `_strftime` emulates it where libc lacks it.
- Weather: Open-Meteo forecast + geocoding (no key). The Pi needs outbound
  HTTPS to `api.open-meteo.com` and `geocoding-api.open-meteo.com`. Data is
  cached and refreshed every `weather.refresh_minutes` (2 min retry after an
  error). Resolution only reads the cache and never blocks. A location set
  from the dashboard (`PUT /api/weather/location`) is stored in SQLite kv
  `weather_location` and overrides `config.yaml`.
- Tests inject a fake fetcher (`create_app(cfg, weather_fetch=...)`,
  `WeatherService(fetch=...)`) and a fake clock (`Resolver(now=...)`). Never
  hit the network in tests.
- A forecast line can exceed 200 px in hold mode (≈33 chars at 5x7). Suggest
  Rotate, or the "High / low" item, for long conditions.

## Serial concurrency (`transport.SerialLink`)

- **Exactly one writer thread** owns the port. Everything (REST handlers, MQTT
  callbacks, alert timers) goes through `SerialLink.submit()`, which puts the
  packet on a `queue.Queue` and returns a `concurrent.futures.Future`. Never
  open the port anywhere else, and never write to it outside this thread.
- `DisplayManager` enqueues while holding its own `RLock`, so packet order on
  the wire matches the order of state changes.
- Write timeout: each write gets `max(serial.write_timeout, 1.5 x wire time
  + 1 s)` (`SerialLink.write_timeout_for`). A full-width picture is ~3.3 KB,
  ~3.4 s at 9600 baud; with a flat 3 s timeout it timed out, the link
  dropped to mock, reopened and re-initialised the sign (E$) in a loop:
  the animation showed its first frame, blanked, and started over
  (**seen on the real 4200C**).
- API handlers wait at most `api.WRITE_TIMEOUT` (20 s) for their writes,
  then answer `ok` with `pending` = writes still queued (they keep going;
  the dashboard says "still uploading"). A 10-frame full-width animation is
  ~36 s of uploads; this used to be a 504 "timed out".
- Pacing: `serial.inter_packet_delay` (default 0.15 s) after every packet;
  `serial.allocate_delay` (default 1.5 s) after `E$`. The sign drops packets
  that arrive too fast.
- `serial.mode`:
  - `auto` (default): use the real port if it opens; if not, use **mock**
    (packets logged, nothing sent) and retry every `reconnect_interval`. When
    the real port comes back, the `on_reconnect` callback allocates memory
    again and redraws the state.
  - `serial`: real port only. Writes fail while it is missing.
  - `mock`: never touch hardware. Use this for local development.
- Recent packets (hex + decoded) are in `GET /api/debug/packets` and in the
  dashboard's "Packet log".

## Rotation playlists and per-page seconds

`pages` in one request is a rotation, which works in one of two ways:
- **Sign-timed** (no page has `duration`): every page goes in one TEXT file
  and the sign cycles them on its own transition timing. This is the native
  protocol, but the hold time per page cannot be set.
- **Pi-timed** (any page has `duration`, 1-3600 s, and there are 2+ pages):
  `DisplayManager._render_rotation` writes **one screen at a time** to TEXT
  `A` and a `threading.Timer` advances to the next screen. Pages with no
  `duration` use `sign.rotation_default_seconds` (5). A `top` page followed by
  a `bottom` page is one screen; it uses the larger of their durations.
  Long scrolling text can be cut off if its duration is shorter than the
  scroll.
- **Seamless (no-blank) switching** (`_seamless_plan` / `_seamless_step`).
  Writing a TEXT file makes the sign blank before it redraws, so a playlist
  that rewrote TEXT `A` on every page flashed black between pages. When every
  screen has the same shape (single, or top+bottom) and a mode in
  `SEAMLESS_MODES` (hold, flash), the Pi instead writes **one TEXT frame for
  the whole rotation** and switches pages with STRING writes only:
  - `protocol.style_runs` splits each line into (color, font, text) runs.
    Per line, the slots are the shortest common supersequence of every
    screen's run styles, so pages with different colors share one frame.
  - Each slot is a STRING file from the pool `sign.POOL_LABELS`
    (`3`..`9`, `B`..`N`; `sign.string_pool_size`, default 8, is how many are
    allocated). Frame segment: `<color><font>\x10<label>` per slot.
  - A page switch sends the strings that go empty first, then the ones that
    get text, back to back (`delay_after=0`) so both land in the same instant.
  - Falls back to one TEXT write per screen (which blanks) when shapes or
    modes differ, a line uses non-style tags (`{flash}`, `{nl}`, ...), a run is
    longer than `string_size`, there are not enough pool slots, or
    `string_pool_size` is 0. `snapshot()["rotation"]["seamless"]` reports which
    path is active, and the dashboard shows it under the playlist.
  - The first page still blanks once, because the frame has to be written.
- **Play the transition once** (`Page.repeat`, default false; `_sequence`).
  The sign loops a TEXT file forever, so a roll-up page left on screen rolls
  in, pauses, rolls in again... For timed playlists that are not seamless and
  have at least one play-once screen, the Pi writes **one TEXT file for the
  whole playlist** and the sign runs it: each screen is its transition page
  followed by n hold-mode copies of the same message (`_filler`), which
  replace it invisibly. The next page's transition then plays over the held
  message (a real transition out) and nothing blanks.
  - n comes from the sign's own pause per page, `hold_seconds` (config
    default 4 s, *unverified*), and `transition_seconds` (1 s). The dashboard's
    Sign timing test shows ten Hold pages "1".."10"; the user times them and
    the hold is total/9, saved in kv `sign_timing` (overrides config, included
    in backups; `GET/PUT /api/sign/timing`). Timing is therefore
    **approximate**, and `snapshot()["rotation"]` estimates the page from the
    elapsed time (`sign_timed`, `approximate`).
  - `repeat: true` screens get n copies of their own page instead. Modes in
    `protocol.CONTINUOUS_MODES`/`CONTINUOUS_SPECIALS` (rotate, automode,
    clock, canned animations, ...) always loop (`display.loops`).
  - If the file would exceed `text_file_size`, it falls back to Pi switching;
    each screen is then padded with hold copies (`_screen_segments`) so the
    transition still plays once, but the sign blanks between pages.
  - A Hold page replacing an identical Hold page is invisible on the sign
    (**verified on the real 4200C**: play-once playlists run smoothly).
- Order of preference for a timed playlist: seamless STRING swaps (exact
  timing) > sign-run sequence (approximate) > Pi-timed TEXT writes.
- The rotation is bound to the state object (`_rot_state`). Any new state,
  clear, live update or alert stops it (`_stop_rotation`), and timer
  callbacks for a stale state are ignored. A sign-run sequence has no timer. When an alert ends, the rotation
  restarts at page 1. The dynamic ticker (`force=False`) only refreshes the
  current screen's text and does not touch the timer.
- `snapshot()["rotation"]` = `{index, count, seconds, next_in}` or null.
- Dashboard playlist (`app.js`): one row per *screen*. `playlistGroups()`
  groups a top+bottom pair, so ☰, Edit, ⧉, ↑, ✕ and seconds act on the pair
  (the duration lives on the top page). Reordering and copying go through
  `screenSlices()` + `moveScreen()` / `duplicateScreen()`, which rebuild the
  array **in place from the same page objects** (only the copy is a
  `structuredClone`), so `editingPage` keeps pointing at its screen.
  - ☰ drag: pointer events on the handle only (`touch-action: none` on the
    handle, so touch scrolling elsewhere still works), pointer capture, a
    `.drop-line` indicator, auto-scroll near the screen edge. Alt+↑/↓ on a
    focused handle moves the row and keeps focus on it.
  - ⧉ copies everything, an animation page only its `{"anim"}` reference
    (frames stay shared, uploaded once).
  - "Replace animation…": the "from" list is the animations the playlist
    uses, grouped by `animKey()` (id and old name refs to the same animation
    are one entry); replacing always writes the id. Pages store the id as a
    string (`ab.findAnim` still reads names, so old name refs work).
  - `POST /api/playlist/plan` (`DisplayManager.plan_playlist`) is a dry run
    of the same decisions as `_render_rotation`: path `single`,
    `sign-timed`, `seamless`, `sequence`, `pi` or `invalid`, with the reason
    (`_sequence(state, why)` collects why it fell back: every page repeats,
    picture pool full (`_pool_full_reason`), TEXT over `text_file_size`).
    `checkPlan()` calls it 250 ms after any playlist change, shows
    `#pl-warning` for `pi`/`invalid`, and the summary line says "Pi-switched".
    Never writes to the sign or the picture caches (`PictureSlots.plan` is pure).
  - **Edit** loads the screen into the editor and tracks it by object
    identity (`editingPage`), so moving or copying rows doesn't break it.
    "Update page N" splices the editor's pages back in, keeping the duration
    and any non-top/bottom position. "Send rotation" commits an open edit
    first. `editingPageIndex` is part of the autosaved draft.

## Saved playlists and the schedule (`scheduler.py`, `static/schedule.js`)

- Saved playlists: `graphics` table, kind `playlist`, data `{"pages": [...]}`
  (`PlaylistIn`: name not all digits, 1-200 pages). `GET/POST
  /api/playlists`, `GET /api/playlists/{id-or-name}`, `PUT/DELETE
  /api/playlists/{id}`, `POST /api/playlists/{id-or-name}/show` (source
  `playlist:<name>`), MQTT `<base>/playlist` (id or name, or JSON
  `{"id"}`/`{"name"}`; source `mqtt playlist:<name>`). `GET /api/status`
  lists `playlists` (id, name) so other dashboards notice changes.
- Dashboard: "Saved playlists" under the playlist. `loaded` = the saved
  playlist open in the editor `{id, name, snapshot}`; "changed" compares a
  canonical JSON of the pages (nulls dropped) with the snapshot. Load replaces
  the editor's playlist (confirm if unsaved). "New playlist" (`newPlaylist()`,
  the bottom button and "+ New") blanks the editor and unloads, asking first
  only when `hasUnsaved()`. In the draft as `schedule.loaded` (+ the rule
  form as `schedule.form`).
- "Switch playlist" card (top of the side column): pick a saved playlist,
  **Show on sign** (`POST /api/playlists/{id}/show`) switches the sign without
  touching the editor; **Edit** loads it into the editor. `renderOnSign()`
  works out which saved playlist is on the sign from `display.source`
  (`playlist:`, `schedule:`, `mqtt playlist:` + name) on every status poll,
  marks its row "● On sign" and preselects it (unless the user just picked
  another).
- Schedule rules: SQLite `schedules` table (`ScheduleIn`): `action`
  `playlist` (`playlist` stored as the **id**, given as id or name) or `off`
  (`time` .. `until`; until <= time ends the next day), `days` 0=Mon..6=Sun,
  `enabled`, `name`; the scheduler writes `last_run`/`last_error` with
  `update_schedule(touch=False)` (keeps `updated_at`). `GET /api/schedules`
  = `{now, weekday, off, rules: [... + days_label, next_run, active, woken,
  playlist_name, missing]}`; `POST /api/schedules/{id}/run`, `POST
  /api/schedules/wake`. Create/update/delete tick the scheduler at once.
- `Scheduler.tick()` (every 15 s, and at startup):
  - Off periods come from the clock alone (a reboot at night comes back
    blank). Inside an enabled window -> `DisplayManager.set_blank(reason,
    until)`; outside all -> `set_blank(None)`. "Turn on now" stores kv
    `schedule_wake` `{at, until}`: windows that had started by `at`, of rules
    not edited since, are skipped until they end.
  - Playlist rules fire once per start: latest start <= now, newer than
    `last_run` and the rule's `updated_at` (no retroactive firing for a new or
    edited rule), at most `CATCHUP` (24 h) old. If several are due (Pi was
    off), only the latest plays; the others are marked handled.
  - Tests use a fake clock (`Scheduler(now=...)`) and call `tick()`.
- `DisplayManager` blank (off time): `_render()` sends the clear frame
  instead of any non-alert state (stops rotation/animation timers; `force=
  False`, so no repeat writes). `_commit` while blank keeps the new state and
  reports `deferred`. An alert still draws; when it ends the sign goes blank
  again. `set_blank(None)` redraws the base state (a rotation restarts at
  page 1). `snapshot()["blank"]` = `{reason, since, until}`, and `showing` is
  clear while blank; the dashboard shows an OFF pill.

## Persistence (nothing the user makes may be lost on reboot/update)

Everything lives in one SQLite file, `<data_dir>/alpha4200c.db` (path shown in
`GET /api/status` → `storage.db_path`, and in the dashboard's Sign card):

| What | Where | Written |
|---|---|---|
| Presets | `presets` table | on create/update/delete |
| Sign state (redrawn at boot) | kv `last_state` | immediately; live updates throttled to `persist_interval`; flushed on shutdown |
| Dashboard draft: editor fields, content builders, **rotation playlist + seconds**, alert fields, preset being edited | kv `ui_draft` (`GET/PUT /api/draft`, opaque JSON ≤ 2 MB) | UI autosaves 600 ms after any edit; `pagehide` flushes with `keepalive` fetch |
| Recent sent messages (20, de-duplicated; consecutive live updates collapse) | kv `recent` (`GET/DELETE /api/recent`, also in status) | on every `POST /api/display` |
| Weather location + units | kv `weather_location` | on set |
| Icons and animations | `graphics` table (kind, name, data JSON), in backups | on save |
| Saved playlists | `graphics` table, kind `playlist`, in backups | on save |
| Schedule rules | `schedules` table, in backups (playlist by name; restore merges, no duplicates) | on change, and `last_run` when a rule fires |
| "Turn on now" during off time | kv `schedule_wake` | on wake |

Rules:
- The **browser keeps no state of its own**. Any new UI state that the user
  would miss after a reload must go into `collectDraft()` / `applyDraft()` in
  `app.js`. A relative `data_dir` is resolved against the config
  file's folder (or the project folder), **never the CWD**. Otherwise a manual
  run from `~` would silently use a different, empty database.
- `data/`, `config.yaml` and `.env` are git-ignored, so `git pull` never
  touches them. Never add a step that deletes `data/` to setup or update
  scripts.
- `GET /api/backup` downloads a JSON file with presets, draft, recent, weather
  location and last state. `POST /api/backup` restores it, merging presets by
  name (case-insensitive; same name is replaced). This covers a reinstall or
  a new SD card.
- Tests in `tests/test_persistence.py` simulate reboots by building a second
  app on the same `data_dir`. Keep adding to them when new state appears.

## Alerts

`POST /api/alert` (or MQTT `<base>/alert`) shows a high-priority message for N
seconds, then redraws the base state. While an alert is active, normal and live
updates **change the saved base state but are not drawn**. They appear when the
alert ends. A new alert replaces the current one and restarts its timer.
`DELETE /api/alert` ends the alert early. Alerts are redrawn by the app; the
sign's priority TEXT file (`0`) is not used. Alerts also show during
scheduled off time; when the alert ends the sign goes blank again.

## Local development workflow

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp config.example.yaml config.yaml          # set serial.mode: mock on a laptop
ALPHA_SERIAL_MODE=mock .venv/bin/python -m alpha4200c   # http://localhost:8080
.venv/bin/pytest -q                          # no hardware needed
```

Hardware smoke test on the Pi, with the service stopped
(`sudo systemctl stop alpha4200c`) so nothing else holds the port:
```bash
.venv/bin/python scripts/send_raw.py --text "{green}HELLO"
.venv/bin/python scripts/send_raw.py --live "12:34"        # alloc + frame + string
```

Config precedence: built-in defaults < `config.yaml` (or `$ALPHA_CONFIG`) <
`.env` < real environment. Every setting can be overridden with
`ALPHA_<SECTION>_<KEY>`, e.g. `ALPHA_SERIAL_PORT`, `ALPHA_MQTT_HOST`,
`ALPHA_MQTT_ENABLED=true`, `ALPHA_WEB_PORT`. Top-level keys use
`ALPHA_DATA_DIR` and `ALPHA_LOG_LEVEL`.

## Deployment

```bash
./scripts/setup_pi.sh                    # venv + deps + config + dialout group
./scripts/setup_pi.sh --install-service  # also installs and enables alpha4200c.service
journalctl -u alpha4200c -f
```
The unit file is a template (`@USER@`, `@APP_DIR@`) that the setup script fills in.

## Conventions and gotchas

- Keep `protocol.py` pure (no I/O) and covered by `tests/test_protocol.py`.
  Byte-exact tests are the only safety net while the sign is out of reach.
- `E$` erases everything on the sign. Send it only at startup, on reinit, or
  after the port reconnects.
- Text files are limited to `sign.text_file_size` bytes of payload.
  Oversized requests are rejected with 422 instead of being cut short.
- Live STRING text is truncated to `sign.string_size` characters.
- The MQTT `status` topic is published retained. The `availability` topic uses
  LWT `online`/`offline`.
- The SD card wears out: live-state persistence is throttled
  (`sign.persist_interval`, default 15 s). Do not write to SQLite on every
  live update.
- The dashboard has no build step. Keep it as plain ES modules in
  `alpha4200c/static/`.
- The API has no authentication. Bind to the LAN only, or put a reverse proxy
  in front if the service is ever exposed.
