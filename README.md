# Alpha 4200C LED Sign Controller

A FastAPI service, web dashboard and MQTT bridge for an Adaptive Micro Systems
**Alpha 4200C** (200x16 tri-color) on a Raspberry Pi, over an RS-485 adapter at
`/dev/ttyUSB0`.

Hardware, protocol and design notes are in **[CLAUDE.md](CLAUDE.md)**.

## Install (Raspberry Pi OS)

```bash
git clone <this repo> ~/alpha4200c && cd ~/alpha4200c
./scripts/setup_pi.sh --install-service     # .venv + deps + systemd unit
```
Open `http://<pi>:8080/`. Edit `config.yaml` and `.env` (MQTT settings), then
run `sudo systemctl restart alpha4200c`.

Local development, no sign needed:
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
ALPHA_SERIAL_MODE=mock .venv/bin/python -m alpha4200c
.venv/bin/pytest -q
```

## Your data is kept on the Pi

Presets, recent messages, the weather location, what's on the sign, and the
dashboard's editor (including the rotation playlist and its seconds), saved
playlists and schedule rules are all
saved on the Pi in `data/alpha4200c.db`. They survive reboots, service
restarts, `git pull` updates and browser reloads, and every device sees the
same thing. Use **Download backup / Restore backup** in the Sign card before
reinstalling or moving to a new SD card. From the command line:

```bash
curl -o alpha4200c-backup.json localhost:8080/api/backup
curl -X POST localhost:8080/api/backup -H 'Content-Type: application/json' -d @alpha4200c-backup.json
```

## REST API

Interactive docs are at `/docs`.

| Method | Path | Body / notes |
|---|---|---|
| POST | `/api/display` | `{"text","text2","layout","color","color2","font","mode","special","live","pages"}` |
| POST | `/api/alert` | `{"text","seconds","color","mode",...}`: override, then restore |
| DELETE | `/api/alert` | end the alert early |
| POST | `/api/clear` | blank the display |
| POST | `/api/reinit` | re-send the memory allocation (E$) and redraw, e.g. after the sign loses power |
| GET | `/api/status` | what is showing, alert, serial, MQTT, presets |
| GET | `/api/catalog` | colors, fonts, modes, effects, tags |
| GET/POST | `/api/presets` | list / create `{"name","description","request":{...}}` |
| GET/PUT/DELETE | `/api/presets/{id}` | read / update / delete |
| POST | `/api/presets/{id}/show` | display a preset |
| GET | `/api/debug/packets` | recent packets (hex + decoded) |
| GET | `/api/icons/builtin` | built-in icons (16x16, 8x8, 7x7 pixel rows) |
| GET/POST | `/api/icons` | list / create `{"name","rows":["..RR..", ...]}` (max 16x16) |
| GET/PUT/DELETE | `/api/icons/{id}` | read / update / delete |
| GET/POST | `/api/animations` | list (summaries) / create from an `alpha-anim` document with a `"name"` |
| GET/PUT/DELETE | `/api/animations/{id}` | read (with a `sign` fit report) / update / delete |
| GET | `/api/animations/{id}/export` | portable `alpha-anim` JSON |
| POST | `/api/graphics/import-image` | GIF/PNG (base64) → `alpha-anim` document with a preview: fit/fill/stretch, scale, offset, brightness threshold, invert, max frames. Saves nothing |
| GET/POST | `/api/playlists` | saved playlists: list / save `{"name","pages":[...]}` (pages as in `/api/display`) |
| GET | `/api/playlists/{id or name}` | one saved playlist |
| PUT/DELETE | `/api/playlists/{id}` | rename or replace its pages / delete |
| POST | `/api/playlists/{id or name}/show` | show a saved playlist now |
| GET/POST | `/api/schedules` | schedule rules (+ the Pi's clock, whether the sign is off now) / add a rule (see below) |
| PUT/DELETE | `/api/schedules/{id}` | change / delete a rule |
| POST | `/api/schedules/{id}/run` | run a playlist rule now |
| POST | `/api/schedules/wake` | end the current off time early |
| POST | `/api/playlist/plan` | same body as `/api/display`; dry run that says how a playlist would play (`seamless`, `sequence` = the sign runs it, `pi` = the Pi switches pages with a brief blank, `invalid`) and why. Sends nothing |
| POST | `/api/graphics/validate` | check an `alpha-anim` JSON document; returns errors (with frame/row/column), warnings, stats and a preview. Saves nothing |

```bash
# Normal message with an animation
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' \
  -d '{"text":"Welcome {green}in", "color":"amber", "mode":"rotate"}'

# Zero-flicker live value (first call writes the frame, later calls only the string)
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' \
  -d '{"text":"21.5C", "live":true, "color":"green"}'
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' \
  -d '{"text":"21.6C", "live":true}'

# Icon beside the text (built-in or one of yours, by id or name)
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' \
  -d '{"text":"{days_until:12-25} days", "icon":"tree", "icon_pos":"both", "color":"green"}'

# Two lines
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' \
  -d '{"layout":"double","text":"TEMP 21C","text2":"HUM 40%","color":"amber","color2":"green","font":"7high"}'

# Rotation of several messages
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' \
  -d '{"pages":[{"text":"OPEN","color":"green","mode":"roll_up"},{"text":"{time}","mode":"hold"}]}'

# Timed rotation: the Pi switches pages after exactly `duration` seconds
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' \
  -d '{"pages":[{"text":"OPEN","color":"green","duration":10},{"text":"Coffee $2","duration":5}]}'
# (if every page uses Hold or Flash with the same layout, pages switch in
#  place without the sign going blank in between. Pages with a transition play
#  it once, hold, then transition into the next page; add "repeat": true to a
#  page to keep replaying its transition instead)

# 10-second alert, then restore
curl -X POST localhost:8080/api/alert -H 'Content-Type: application/json' \
  -d '{"text":"DOORBELL","seconds":10}'
```

### Editing the rotation playlist (dashboard)

- **☰** drags a row (mouse or touch; a 2-line screen moves as one). On a
  focused ☰, **Alt+↑ / Alt+↓** moves the row. **↑** still works too.
- **⧉** inserts a copy of the screen below it, with its seconds, repeat,
  transition, colours and icons. A copied animation page still refers to the
  same animation, so its frames are uploaded only once.
- **Replace animation…** swaps one animation for another on every page that
  uses it (seconds and transition are kept).
- Under the list, the dashboard asks the Pi how it will play the playlist and
  warns when it has to fall back to switching pages itself (brief blank
  between pages): too many pages for the sign's text memory, or more
  different animation frames than `sign.anim_pool_size`.

### Saved playlists and the schedule

Under the playlist, **Save as…** stores it on the Pi by name; **Load** opens a
saved one in the editor (edit it, then **Save “name”**), **Show on sign** puts
it on the sign, and **New playlist** starts a blank one. To switch the sign
between playlists by hand, use the **Switch playlist** card at the top of the
right column: pick one and press **Show on sign** (the playlist you're editing
is left alone). The one showing now is marked **● On sign**. The **Schedule** card runs on the Pi (its clock and timezone, so
check `timedatectl`), even with no browser open:

- **Show a playlist**: on the chosen days at a time, show a saved playlist.
  If the Pi was off at that moment, it catches up when it starts (only the
  latest missed rule, within 24 hours).
- **Off time (blank)**: the sign is blank from one time until another; an end
  time earlier than the start ends the next morning (e.g. 23:00–06:30).
  Messages and playlists sent meanwhile are kept and appear when the off time
  ends; alerts still show. **Turn on now** ends the current off time early.

```bash
curl -X POST localhost:8080/api/playlists -H 'Content-Type: application/json' \
  -d '{"name":"Morning","pages":[{"text":"GOOD MORNING","duration":5},{"text":"{green}OPEN","duration":5}]}'
curl -X POST localhost:8080/api/playlists/Morning/show
# weekdays at 07:00 show "Morning" (days: 0 = Monday ... 6 = Sunday)
curl -X POST localhost:8080/api/schedules -H 'Content-Type: application/json' \
  -d '{"playlist":"Morning","days":[0,1,2,3,4],"time":"07:00"}'
# blank every night 23:00-06:30
curl -X POST localhost:8080/api/schedules -H 'Content-Type: application/json' \
  -d '{"action":"off","days":[0,1,2,3,4,5,6],"time":"23:00","until":"06:30","name":"Night"}'
```

Text formatting tags: `{red}` `{green}` `{amber}` `{yellow}` `{orange}`
`{rainbow}` `{mix}`, fonts `{5high}` `{7high}` `{10high}` `{full}`, plus
`{flash}`…`{/flash}`, `{wide}`…`{/wide}`, `{speed:1-5}`, `{time}`. Write `{{`
for a literal `{`.

## Animations

Turn them on first: set `sign.anim_pool_size` (for example 12) in
`config.yaml` and restart. Each different frame is one picture file on the
sign, uploaded once (about 3.4 s for a full 200x16 frame at 9600 baud); the
sign then plays the animation by itself. Build one in the dashboard's
**Animation builder** (frames, delays, onion skin, text over or beside the
picture), then press Show, or add it to the playlist like any other page.

```bash
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' -d '{"anim": "bouncing ball"}'
```

You can also start from a GIF or PNG: open **Import a GIF / PNG** in the
builder (or **Make an icon from a picture** in the icon editor), pick fit,
fill or stretch, move and scale it, and set how dark a pixel must be to stay
off. Colours are mapped to the nearest of red, green and amber, and each GIF
frame keeps its delay.

Frame delays are approximate: the sign is timed in pages, so each delay is
made of "hold" pages and faster "no-hold" pages. Measure both under
Sign > Sign timing for the best match.

## Graphics files (`alpha-anim` JSON)

Icons and animations can be exported and imported as `alpha-anim` v1 JSON
(Export / Import file / Paste JSON in the editors). The format is described in
[`docs/animation-format.md`](docs/animation-format.md), which is written so
another AI can produce valid files from that page alone. Paste the result
into the editor; errors name the frame, row and column.

## Dynamic content (countdowns, date, weather)

Dynamic tokens in any message, preset, alert or MQTT payload are filled in **by
the Pi** and kept up to date. The service re-checks them every 20 s and sends
to the sign only when the text actually changes, for example at midnight or
when the forecast updates. With `"live": true` the change is a zero-flicker
in-place update.

| Token | Example output |
|---|---|
| `{date}` / `{date:%A, %B %-d}` | `Thu Dec 10` / `Thursday, December 10` (any strftime) |
| `{days_until:12-25}` `{days_label:12-25}` | `15` `days` (yearly; `0` on the day) |
| `{days_until:2027-06-01}` | days to a fixed date |
| `{days_since:2020-01-01}` | days elapsed |
| `{forecast}` | `Partly cloudy Hi 72 Lo 55` (+ ` Rain 40%` when 20% or more) |
| `{temp}` `{high}` `{low}` `{unit}` `{conditions}` `{rain}` | `68` `72` `55` `F` `Partly cloudy` `40` |

In the dashboard, choose **Content → Countdown** or **Content → Date & weather**
to build these without typing tokens. Set the weather location there, or in
`config.yaml` (`weather.location`). Weather comes from Open-Meteo, which is free
and needs no key.

```bash
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' \
  -d '{"text":"{days_until:12-25} {days_label:12-25} until Christmas","live":true,"color":"green"}'
curl -X POST localhost:8080/api/display -H 'Content-Type: application/json' \
  -d '{"layout":"double","text":"{date}","text2":"{forecast}","live":true,"color2":"green"}'
curl -X PUT localhost:8080/api/weather/location -H 'Content-Type: application/json' \
  -d '{"query":"Chicago","units":"fahrenheit"}'
```
Other endpoints: `GET /api/weather`, `POST /api/weather/refresh`, and
`POST /api/resolve` `{"texts":[...]}`, which previews how the Pi resolves tokens.

## MQTT

Set `mqtt.enabled: true` (or `ALPHA_MQTT_ENABLED=true`). The topics use the
`<base>` prefix (default `alpha4200c`):

| Topic | Payload |
|---|---|
| `<base>/text` | plain text, or `/api/display` JSON |
| `<base>/live` | plain text (zero-flicker, keeps current color/font), or JSON |
| `<base>/alert` | plain text (default duration), or `/api/alert` JSON |
| `<base>/clear` | anything |
| `<base>/preset` | preset id or name |
| `<base>/playlist` | saved playlist id or name (shows it now) |
| `<base>/status` | *published*, retained JSON state |
| `<base>/availability` | *published*, `online` / `offline` (LWT) |

```bash
mosquitto_pub -t alpha4200c/live -m '12:34'
mosquitto_pub -t alpha4200c/playlist -m 'Morning'
mosquitto_pub -t alpha4200c/alert -m '{"text":"WASHER DONE","seconds":30,"color":"green"}'
```
