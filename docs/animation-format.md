# `alpha-anim` format, version 1

A plain JSON format for **icons** and **animations** shown on an Alpha 4200C
LED sign (200 × 16 pixels, tri-colour: red, green and amber). The dashboard
imports and exports it, and `POST /api/graphics/validate` checks it.

This page is the complete specification. If you are an AI asked to draw an
icon or an animation, you can produce a valid file from this page alone.
Answer with **one JSON object** and nothing else: no comments, no trailing
commas.

## The canvas

- Pixels are on (red, green or amber) or off. There are no other colours, no
  brightness levels and no transparency.
- **Yellow, orange, gold, white or any other light colour: use amber, which
  is the letter `A`.** There is no `Y`, `O` or `W` pixel. Write a yellow sun
  as `A` pixels.
- The whole sign is **200 pixels wide and 16 high**. Coordinates start at the
  top-left: x grows to the right (0 to 199), y grows downwards (0 to 15).
- Each pixel is **one character**. With the default palette:

  | Character | Colour |
  |---|---|
  | `.` | off |
  | `R` | red |
  | `G` | green |
  | `A` | amber (also use it for yellow, orange and white) |

  Only these four characters. Not `Y`, not `O`, not `W`, not spaces, not
  lower case.

- A picture is a list of **rows** (strings), top row first. Every picture has
  **exactly `height` rows**, and every row has **exactly `width`
  characters**. This is the most common mistake, so count carefully.

## Top-level fields

| Field | Required | Type | Meaning |
|---|---|---|---|
| `format` | yes | `"alpha-anim"` | always this string |
| `version` | yes | `1` | always this number |
| `kind` | yes | `"icon"` or `"animation"` | see below |
| `name` | no | string, max 64 chars | suggested name when imported |
| `width` | yes | integer | icon: 1–16; animation: 1–200 |
| `height` | yes | integer | icon: 1–16; animation: 1–16 |
| `x`, `y` | no (0) | integer | animation only: where its top-left corner sits on the sign. `x + width` must be at most 200 and `y + height` at most 16 |
| `palette` | no | object | maps one character to `"off"`, `"red"`, `"green"` or `"amber"`. Default `{".": "off", "R": "red", "G": "green", "A": "amber"}`. Characters are case-sensitive |
| `default_delay_ms` | no (200) | integer 1–60000 | delay for frames that don't set `delay_ms` |
| `repeat` | no (0) | integer 0–1000 | play the frames this many times, then hold the last frame. **0 means loop forever** |
| `hold_last_ms` | no | integer | after the repeats, how long to hold the last frame when the animation is shown on its own (default 10 s) |
| `frames` | see below | list | full frames |
| `sprites` | no | object | named small pictures for `frames_from_sprites` |
| `frames_from_sprites` | see below | list | compact frames built from sprites |
| `text` | no | list | text layers (animations only) |

At least one frame is needed, from `frames`, from `frames_from_sprites`, or
both. Frames from `frames` come first, then the ones from
`frames_from_sprites`. An **icon has exactly one frame**. An animation has at
most 64 frames. The sign has a limited number of picture files, set by the
owner, so fewer frames is better: 4–12 is typical.

## Full frames

```json
{ "delay_ms": 300, "rows": ["....RRRR........", "..."] }
```

`delay_ms` (optional) is how long this frame stays up. `rows` holds exactly
`height` strings of exactly `width` characters.

## Sprites: the compact form

Drawing every frame in full is long and error-prone. Instead, define small
**sprites** once and **place** them on each frame:

```json
"sprites": {
  "ball": [".AA.", "AAAA", "AAAA", ".AA."]
},
"frames_from_sprites": [
  { "delay_ms": 100, "place": [ { "sprite": "ball", "x": 10, "y": 0 } ] },
  { "delay_ms": 100, "place": [ { "sprite": "ball", "x": 12, "y": 4 } ] }
]
```

- A sprite is a list of rows. Its rows must all have the same length, but
  they don't have to match the document's `width` and `height`.
- Each frame starts blank (all off), or as a copy of full frame number `base`
  (`"base": 0` = the first frame in `frames`, which is handy for a fixed
  background). Sprites are then drawn in the order listed.
- `x`, `y` are the sprite's top-left corner **inside the picture**. They may
  be negative or past the edge: the parts outside are cut off.
- **Off pixels in a sprite are transparent**: they don't erase what is
  underneath.

## Text layers (animations only)

```json
"text": [
  { "text": "SALE", "x": 120, "y": 4, "color": "green", "font": "7high", "mode": "over" }
]
```

| Field | Meaning |
|---|---|
| `text` | plain ASCII, max 64 characters |
| `x`, `y` | **sign** coordinates of the text's top-left corner |
| `color` | `"red"`, `"green"` or `"amber"` |
| `font` | `"5high"` (3×5 capitals), `"7high"` (5×7), `"10high"` (6×10) |
| `mode` | `"over"`: drawn into the pixels of every frame (parts outside the picture are cut off). `"area"`: shown by the sign itself, in its own font, beside the picture; then the picture should not fill the whole sign. It goes to the right of the picture if `x` is past the picture's right edge, otherwise to the left. At most one `area` layer |

Character widths for planning `over` text: 5high = 3 px, 7high = 5 px,
10high = 6 px, plus 1 px between characters. "SALE" in 7high is
4 × 5 + 3 = 23 px wide.

## Timing on the real sign

The sign plays the animation by itself. It cannot switch pages faster than
its own minimum page time (measured on the owner's dashboard; often about
0.5 s with no pause, and a few seconds with the normal pause). Delays are
rounded to what the sign can do, and very short delays (below about 300 ms)
will look slower than written. Uploading takes about 3.4 s per full-width
frame and 0.3 s for a 16 × 16 frame, so small canvases with few frames work
best.

## Complete examples

A 16 × 16 icon (a heart):

```json
{
  "format": "alpha-anim", "version": 1, "kind": "icon", "name": "heart",
  "width": 16, "height": 16,
  "frames": [{ "rows": [
    "................",
    "................",
    "..RRR.....RRR...",
    ".RRRRR...RRRRR..",
    "RRRRRRR.RRRRRRR.",
    "RRRRRRRRRRRRRRR.",
    "RRRRRRRRRRRRRRR.",
    "RRRRRRRRRRRRRRR.",
    ".RRRRRRRRRRRRR..",
    "..RRRRRRRRRRR...",
    "...RRRRRRRRR....",
    "....RRRRRRR.....",
    ".....RRRRR......",
    "......RRR.......",
    ".......R........",
    "................"
  ] }]
}
```

A bouncing ball in a 16 × 16 area at the left of the sign, with "SALE"
written by the sign beside it, played 3 times:

```json
{
  "format": "alpha-anim", "version": 1, "kind": "animation", "name": "ball",
  "width": 16, "height": 16, "x": 0, "y": 0,
  "default_delay_ms": 150, "repeat": 3,
  "sprites": { "ball": [".AA.", "AAAA", "AAAA", ".AA."] },
  "frames_from_sprites": [
    { "place": [{ "sprite": "ball", "x": 6, "y": 0 }] },
    { "place": [{ "sprite": "ball", "x": 6, "y": 4 }] },
    { "place": [{ "sprite": "ball", "x": 6, "y": 8 }] },
    { "place": [{ "sprite": "ball", "x": 6, "y": 12 }], "delay_ms": 250 },
    { "place": [{ "sprite": "ball", "x": 6, "y": 8 }] },
    { "place": [{ "sprite": "ball", "x": 6, "y": 4 }] }
  ],
  "text": [{ "text": "SALE", "x": 30, "y": 4, "color": "green", "font": "7high", "mode": "area" }]
}
```

## Checklist before you answer

1. `format` is `"alpha-anim"`, `version` is `1`, and `kind` is set.
2. Every frame has exactly `height` rows of exactly `width` characters.
3. Only characters from the palette are used (default: `. R G A`). Search
   your rows for `Y`, `O`, `W`, `B` or spaces: yellow/orange/white are `A`,
   off is `.`.
4. An icon is at most 16 × 16 and has one frame.
5. An animation has 64 frames or fewer (ideally 4–12), and fits on the sign
   (`x + width` ≤ 200, `y + height` ≤ 16).
6. The output is JSON only.

## Errors

`POST /api/graphics/validate` (and the dashboard's import) returns every
problem with its location, for example
`frames[1].rows[0]: row 0, column 3: character 'X' is not in the palette` or
`frames[0].rows[1]: row 1 is 7 characters long, expected exactly 8 (the width)`.
Unknown top-level keys are ignored with a warning. To be forgiving, a few
common slips are also accepted with a warning when the palette doesn't define
them: `Y`/`y` read as amber, lower-case `r` `g` `a` as their colours, a
space as off, and the sign's own digits `0` `1` `2` `3` as off, red, green,
amber. Don't rely on this; use the palette.
