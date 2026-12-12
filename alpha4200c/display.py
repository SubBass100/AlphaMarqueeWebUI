"""DisplayManager: what the sign should show, and the minimal packets to get there.

Responsibilities
- Hold the *base* state (text / live / clear) and an optional *alert* overlay.
- Zero-flicker live updates: write the TEXT frame (which embeds STRING files)
  only when its layout/colour/font/mode changes; otherwise send only changed
  STRING files.
- Alerts: draw the alert, and on expiry/cancel redraw the base state. Updates
  that arrive during an alert change the base state without drawing it.
- Throttled persistence of the base state (SD-card friendly).

All sign writes are enqueued while holding ``self._lock`` so wire order always
matches state order. Listeners (MQTT) are notified after the lock is released.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Callable

from pydantic import TypeAdapter

from . import protocol
from .config import SignConfig
from .dynamic import Resolver, has_tokens
from .graphics import ANIM_NS, AnimProgram, GraphicsLibrary, Picture, PictureSlots, PoolFull, UnknownGraphic, anim_program
from .models import (
    AlertRequest,
    ClearState,
    DisplayRequest,
    DisplayState,
    LiveState,
    Page,
    TextState,
)
from .sign import STRING_LABELS, AlphaSign

# Transitions that can be shown with in-place STRING swaps (no visible effect is lost)
SEAMLESS_MODES = {"hold", "flash"}


def loops(p: Page) -> bool:
    """True if this page keeps replaying its effect for its whole duration."""
    mode = p.mode or "hold"
    return p.repeat or mode in protocol.CONTINUOUS_MODES or (mode == "special" and p.special in protocol.CONTINUOUS_SPECIALS)


log = logging.getLogger(__name__)

_state_adapter: TypeAdapter = TypeAdapter(DisplayState)
STATE_KEY = "last_state"
TIMING_KEY = "sign_timing"  # dashboard-measured hold/transition seconds (override config)


@dataclass
class _Alert:
    id: str
    state: TextState
    started_at: float
    expires_at: float
    source: str
    timer: threading.Timer


@dataclass
class _SeamlessPlan:
    """A blank-free rotation: one TEXT frame of STRING slots, then STRING swaps only."""

    key: tuple  # identifies the frame on the sign
    frame: list[str]  # TEXT segments, written once
    step_strings: list[dict[str, str]]  # per screen: slot label -> template text ("" = unused)
    step_pictures: list[dict[str, Picture]] = field(default_factory=list)  # per screen: icon label -> picture


@dataclass
class _Sequence:
    """A timed rotation the sign runs by itself from one TEXT file.

    Each screen is its transition page followed by "filler" copies of the same
    message in hold mode, so the transition plays once, the message stays up
    for about the page's seconds, then the next page transitions in over it.
    Timing comes from the sign's own pause per page, so it is approximate.
    """

    segments: list[str]
    est_seconds: list[float]  # estimated time on each screen
    started_at: float = 0.0
    pics: tuple | None = None  # (assign, uploads) from PictureSlots.plan


@dataclass
class Result:
    futures: list[Future]
    deferred: bool = False  # True when an alert is active and the update is queued


class DisplayManager:
    def __init__(
        self,
        sign: AlphaSign,
        cfg: SignConfig,
        store=None,
        resolver: Resolver | None = None,
        graphics: GraphicsLibrary | None = None,
    ):
        self.sign = sign
        self.cfg = cfg
        self.store = store
        self.resolver = resolver or Resolver()
        self.graphics = graphics or GraphicsLibrary(store)
        # picture files on the sign: what is in each (upload only on change)
        self._icons = PictureSlots(sign.icon_labels)
        self._anims = PictureSlots(sign.anim_labels)
        self._visible_icons: set[str] = set()  # picture labels referenced by what is on screen
        # a lone animation with a repeat count: after it has played, show only its last frame
        self._anim_state: TextState | None = None
        self._anim_settled: TextState | None = None
        self._anim_timer: threading.Timer | None = None
        self._lock = threading.RLock()
        self.state: DisplayState = ClearState()
        self.source = "startup"
        self.updated_at = time.time()
        self._alert: _Alert | None = None
        self._blank: dict | None = None  # scheduled "off" time: {reason, since, until}
        self._frame_on_sign: tuple | None = None
        self._strings_on_sign: dict[str, str] = {}
        self._text_on_sign: list[str] | None = None  # segments last written to TEXT A
        # Pi-timed rotation (pages with `duration`)
        self._rot_state: TextState | None = None
        self._rot_index = 0
        self._rot_timer: threading.Timer | None = None
        self._rot_next_at = 0.0
        self._rot_plan: _SeamlessPlan | None = None
        self._rot_seq: _Sequence | None = None
        self._ticker: threading.Thread | None = None
        self._ticker_stop = threading.Event()
        self._listeners: list[Callable[[], None]] = []
        self._persist_timer: threading.Timer | None = None
        self._last_persist = 0.0

    # ------------------------------------------------------------ sign timing
    def timing(self) -> dict:
        t = {
            "hold_seconds": self.cfg.hold_seconds,
            "transition_seconds": self.cfg.transition_seconds,
            "nohold_seconds": self.cfg.nohold_seconds,
        }
        saved = self.store.get(TIMING_KEY) if self.store is not None else None
        if isinstance(saved, dict):
            t.update({k: float(v) for k, v in saved.items() if k in t and v})
        return t

    def set_timing(
        self,
        hold_seconds: float | None = None,
        transition_seconds: float | None = None,
        nohold_seconds: float | None = None,
    ) -> dict:
        with self._lock:
            new = {
                k: v
                for k, v in (("hold_seconds", hold_seconds), ("transition_seconds", transition_seconds),
                             ("nohold_seconds", nohold_seconds))
                if v is not None
            }
            if self.store is not None:
                saved = self.store.get(TIMING_KEY)
                self.store.set(TIMING_KEY, {**(saved if isinstance(saved, dict) else {}), **new})
            # a running sign-timed sequence was built from the old timing: rebuild it
            if self._rot_seq is not None and self._rot_state is not None and not self._alert:
                state = self._rot_state
                self._stop_rotation()
                self._render(state)
        self._notify()
        return self.timing()

    # ------------------------------------------------------------ listeners
    def add_listener(self, cb: Callable[[], None]) -> None:
        self._listeners.append(cb)

    def _notify(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:  # pragma: no cover
                log.exception("state listener failed")

    # ------------------------------------------------------------ lifecycle
    def initialize(self) -> list[Future]:
        """Allocate sign memory and draw the restored / startup state."""
        with self._lock:
            futs: list[Future] = []
            if self.cfg.allocate_on_startup:
                futs.append(self._allocate())
            restored = None
            if self.cfg.restore_on_startup and self.store is not None:
                raw = self.store.get(STATE_KEY)
                if raw:
                    try:
                        restored = _state_adapter.validate_python(raw)
                    except Exception:
                        log.warning("ignoring unreadable saved state")
            if restored is not None:
                self.state, self.source = restored, "restored"
            elif self.cfg.startup_message:
                self.state = self._text_state(DisplayRequest(text=self.cfg.startup_message))
                self.source = "startup"
            futs += self._render(self.state)
        self._notify()
        return futs

    def reinit(self) -> list[Future]:
        """Re-allocate memory and redraw whatever should be visible now."""
        with self._lock:
            futs = [self._allocate()]
            futs += self._render(self._alert.state if self._alert else self.state)
        log.info("sign re-initialised")
        return futs

    def start_ticker(self) -> None:
        """Re-resolve dynamic tokens periodically (dates, countdowns, weather)."""
        if self._ticker and self._ticker.is_alive():
            return
        self._ticker_stop.clear()

        def run():
            while not self._ticker_stop.wait(self.cfg.dynamic_refresh_seconds):
                try:
                    self.refresh_dynamic()
                except Exception:  # pragma: no cover
                    log.exception("dynamic refresh failed")

        self._ticker = threading.Thread(target=run, name="dynamic-refresh", daemon=True)
        self._ticker.start()

    def redraw(self) -> list[Future]:
        """Re-render what is showing after a saved graphic changed (only changed
        pictures are uploaded; the text is rewritten only if it differs)."""
        with self._lock:
            if self._rot_state is not None and not self._alert:
                state = self._rot_state  # a rotation plans its pictures up front: restart it
                self._stop_rotation()
                futs = self._render(state)
            else:
                futs = self._render(self._alert.state if self._alert else self.state, force=False)
        self._notify()
        return futs

    def refresh_dynamic(self) -> list[Future]:
        """Send only what changed since the last render (no-op for static text)."""
        with self._lock:
            futs = self._render(self._alert.state if self._alert else self.state, force=False)
        if futs:
            log.info("dynamic content changed, %d packet(s) sent", len(futs))
            self._notify()
        return futs

    # ------------------------------------------------------------ scheduled "off" time
    @property
    def blanked(self) -> dict | None:
        return self._blank

    def set_blank(self, reason: str | None, until: float | None = None) -> list[Future]:
        """Blank the sign (scheduled off time) or end it. While blank, new
        messages update the saved state but are not drawn (like during an
        alert); they appear when the off time ends. An alert still shows."""
        with self._lock:
            if reason is None and self._blank is None:
                return []
            if reason is not None and self._blank is not None and self._blank["reason"] == reason:
                self._blank["until"] = until
                return []
            was = self._blank
            self._blank = {"reason": reason, "since": time.time(), "until": until} if reason else None
            if self._alert:
                futs: list[Future] = []  # the alert stays up; its end draws the right thing
            elif self._blank is None or was is None:
                futs = self._render(self.state)
            else:
                futs = []  # one off period straight into another: already blank
        log.info("sign %s", f"off ({reason})" if reason else "back on")
        self._notify()
        return futs

    def shutdown(self) -> None:
        self._ticker_stop.set()
        with self._lock:
            self._stop_rotation()
            self._arm_anim(None)
            if self._alert:
                self._alert.timer.cancel()
            if self._persist_timer:
                self._persist_timer.cancel()
            self._persist_now()

    def _allocate(self) -> Future:
        self._frame_on_sign = None
        self._strings_on_sign = {}
        self._text_on_sign = None
        self._icons.reset()  # E$ wipes the pictures too
        self._anims.reset()
        self._visible_icons = set()
        return self.sign.allocate()

    # ------------------------------------------------------------ public ops
    def show(self, req: DisplayRequest, source: str = "api") -> Result:
        with self._lock:
            new = self._live_state(req) if req.live else self._text_state(req)
            self._validate(new)
            return self._commit(new, source)

    def clear(self, source: str = "api") -> Result:
        with self._lock:
            return self._commit(ClearState(), source)

    def restore_state(self, state: DisplayState, source: str = "api") -> Result:
        with self._lock:
            self._validate(state)
            return self._commit(state, source)

    def alert(self, req: AlertRequest, source: str = "api") -> Result:
        seconds = req.seconds or self.cfg.default_alert_seconds
        state = self._text_state(req.to_display())
        with self._lock:
            self._validate(state)
            if self._alert:
                self._alert.timer.cancel()
            aid = uuid.uuid4().hex
            timer = threading.Timer(seconds, self._expire_alert, args=(aid,))
            timer.daemon = True
            now = time.time()
            self._alert = _Alert(aid, state, now, now + seconds, source, timer)
            futs = self._render(state)
            timer.start()
        log.info("alert for %ss from %s", seconds, source)
        self._notify()
        return Result(futs)

    def cancel_alert(self) -> Result | None:
        with self._lock:
            if not self._alert:
                return None
            self._alert.timer.cancel()
            self._alert = None
            futs = self._render(self.state)
        self._notify()
        return Result(futs)

    def _expire_alert(self, aid: str) -> None:
        with self._lock:
            if not self._alert or self._alert.id != aid:
                return
            self._alert = None
            self._render(self.state)
        log.info("alert expired, base state restored")
        self._notify()

    # ------------------------------------------------------------ snapshot
    @property
    def alert_active(self) -> bool:
        return self._alert is not None

    def snapshot(self) -> dict:
        with self._lock:
            alert = None
            if self._alert:
                alert = {
                    "active": True,
                    "source": self._alert.source,
                    "started_at": self._alert.started_at,
                    "expires_at": self._alert.expires_at,
                    "remaining": max(0.0, round(self._alert.expires_at - time.time(), 1)),
                    "state": self._alert.state.model_dump(),
                }
            effective = self._alert.state if self._alert else self.state
            if self._blank and not self._alert:
                effective = ClearState()
            return {
                "blank": dict(self._blank) if self._blank else None,
                "showing": effective.model_dump(),
                "rendered": self._rendered(effective),
                "dynamic": self._is_dynamic(effective),
                "base": self.state.model_dump(),
                "source": self.source,
                "updated_at": self.updated_at,
                "alert": alert,
                "live_frame_cached": self._frame_on_sign is not None,
                "rotation": self._rotation_info(),
            }

    def _is_dynamic(self, state: DisplayState) -> bool:
        if isinstance(state, TextState):
            return any(has_tokens(p.text) for p in state.pages)
        if isinstance(state, LiveState):
            return any(has_tokens(line) for line in state.lines)
        return False

    def _rendered(self, state: DisplayState) -> dict:
        """State with dynamic tokens replaced by their current values."""
        d = state.model_dump()
        if isinstance(state, TextState):
            for page in d["pages"]:
                page["text"] = self.resolver.resolve(page["text"])
        elif isinstance(state, LiveState):
            d["lines"] = self._live_lines(state)
        return d

    # ------------------------------------------------------------ state build
    def _text_state(self, req: DisplayRequest) -> TextState:
        if req.anim:
            return TextState(pages=[Page(anim=req.anim, mode=req.mode or "hold", special=req.special)])
        if req.pages:
            pages = [p.model_copy(update={"mode": p.mode or "hold"}) for p in req.pages]
            return TextState(pages=pages)
        style = dict(font=req.font, mode=req.mode or "hold", special=req.special)
        ic = dict(icon_size=req.icon_size, icon_pos=req.icon_pos)
        if req.layout == "double" or (req.layout is None and req.text2 is not None):
            return TextState(
                pages=[
                    Page(text=req.text or "", color=req.color, position="top", icon=req.icon, **ic, **style),
                    Page(text=req.text2 or "", color=req.color2 or req.color, position="bottom",
                         icon=req.icon2, **ic, **style),
                ]
            )
        return TextState(
            pages=[Page(text=req.text or "", color=req.color, position="middle", icon=req.icon, **ic, **style)]
        )

    def _live_state(self, req: DisplayRequest) -> LiveState:
        prev = self.state if isinstance(self.state, LiveState) else None
        layout = req.layout or (prev.layout if prev else ("double" if req.text2 is not None else "single"))
        prev_lines = prev.lines if prev else []

        def line(i: int, new: str | None) -> str:
            if new is not None:
                # keep the template (dynamic tokens); tags are stripped and the
                # text truncated at render time, after tokens are resolved
                return protocol.sanitize(new)
            return prev_lines[i] if i < len(prev_lines) else ""

        lines = [line(0, req.text)]
        if layout == "double":
            lines.append(line(1, req.text2))
        mode = req.mode or (prev.mode if prev else "hold")
        special = req.special if req.mode else (prev.special if prev else None)
        if mode != "special":
            special = None
        return LiveState(
            layout=layout,
            lines=lines,
            color=req.color or (prev.color if prev else self.cfg.default_color),
            color2=req.color2 or (prev.color2 if prev else None),
            font=req.font or (prev.font if prev else self.cfg.default_font),
            mode=mode,
            special=special,
            # omitted -> keep the live frame's icon; "" removes it
            icon=(req.icon if req.icon is not None else (prev.icon if prev else None)) or None,
            icon2=(req.icon2 if req.icon2 is not None else (prev.icon2 if prev else None)) or None,
            icon_size=req.icon_size or (prev.icon_size if prev else None),
            icon_pos=req.icon_pos if "icon_pos" in req.model_fields_set or not prev else prev.icon_pos,
        )

    # ------------------------------------------------------------ icons
    def _icon(self, ref: str | None, size: int | None, position: str) -> Picture | None:
        """Resolve an icon reference (None if absent, unknown, or icons are off)."""
        if not ref or not self.sign.icon_labels:
            return None
        if size is None:
            size = 8 if position in ("top", "bottom") else 16
        return self.graphics.icon_or_none(ref, size)

    def _page_icon(self, p: Page) -> Picture | None:
        return self._icon(p.icon, p.icon_size, p.position)

    def _with_icon(self, body: str, pic: Picture | None, pos: str, labels: dict[str, str] | None) -> str:
        """icon call(s) + body. labels=None: placeholder label (size checks only)."""
        if pic is None:
            return body
        lbl = labels[pic.key] if labels is not None else self.sign.icon_labels[0]
        call = protocol.call_picture(lbl)
        return (call if pos in ("left", "both") else "") + body + (call if pos in ("right", "both") else "")

    def _pictures(self, pages: list[Page]) -> dict[str, Picture]:
        """Every picture the pages call: icons and animation frames."""
        out: dict[str, Picture] = {}
        for p in pages:
            pic = self._page_icon(p)
            if pic is not None:
                out[pic.key] = pic
            prog = self._anim_prog(p)
            if prog is not None:
                out.update(prog.distinct)
        return out

    def _plan_icons(self, pictures: dict[str, Picture]) -> tuple:
        """(assign, uploads): labels for the pictures, uploading only new ones.
        Icons and animation frames come from separate pools (raises PoolFull)."""
        anims = {k: p for k, p in pictures.items() if k.startswith(ANIM_NS)}
        icons = {k: p for k, p in pictures.items() if k not in anims}
        a1, u1 = self._icons.plan(icons, self._visible_icons)
        a2, u2 = self._anims.plan(anims, self._visible_icons) if anims else ({}, [])
        return {**a1, **a2}, u1 + u2

    def _upload(self, pics: tuple | None) -> list[Future]:
        if not pics:
            return []
        assign, uploads = pics
        futs = [self.sign.write_picture(lbl, list(pic.rows)) for lbl, pic in uploads]
        for pool in (self._icons, self._anims):
            pool.commit(
                {k: v for k, v in assign.items() if v in pool.labels},
                [(lbl, pic) for lbl, pic in uploads if lbl in pool.labels],
            )
        return futs

    # ------------------------------------------------------------ animations
    def _anim_prog(self, p: Page, strict: bool = False) -> AnimProgram | None:
        """The page's animation, ready for the sign (None: none, deleted, or turned off)."""
        if not p.anim:
            return None
        try:
            if not self.sign.anim_labels:
                raise protocol.ProtocolError(
                    "animations are turned off: set sign.anim_pool_size in config.yaml and restart"
                )
            doc = self.graphics.animation(p.anim)
            return anim_program(
                doc, self.cfg.anim_frame_width, self.cfg.anim_frame_height, self.cfg.anim_hold_last_seconds
            )
        except (UnknownGraphic, protocol.ProtocolError) as exc:
            if strict:
                raise protocol.ProtocolError(str(exc).strip("'\"")) from exc
            return None

    def frame_pages(self, delay: float) -> tuple[int, int]:
        """(hold pages, no-hold pages) that last about `delay` seconds."""
        t = self.timing()
        hold, nohold = t["hold_seconds"], t["nohold_seconds"]
        n_hold = int(delay // hold)
        n_nohold = round((delay - n_hold * hold) / nohold)
        if n_hold + n_nohold == 0:
            n_nohold = 1
        return n_hold, n_nohold

    def _anim_page(self, prog: AnimProgram, i: int, labels, nohold: bool, mode="hold", special=None) -> str:
        pic = prog.pictures[i]
        lbl = labels[pic.key] if labels is not None else self.sign.anim_labels[0]
        body = protocol.call_picture(lbl)
        a = prog.area
        if a is not None:
            text = (
                protocol.color_code(a["color"])
                + protocol.font_code(a["font"])
                + protocol.translate_tags(self.resolver.resolve(a["text"]))
            )
            body = body + text if a["side"] == "right" else text + body
        if nohold:
            body = protocol.NO_HOLD_SPEED + body
        return protocol.text_segment(body, mode=mode, position="middle", special=special)

    def _anim_segments(
        self, p: Page, prog: AnimProgram, labels, seconds: float | None = None
    ) -> tuple[list[str], float]:
        """Hold-mode pages that play the animation (the sign runs it), and the
        estimated seconds. A frame's delay becomes n hold pages + m no-hold pages.

        seconds=None: one cycle (repeat 0, the sign loops it) or the repeats
        then the last frame for hold_last. In a timed playlist: enough cycles to
        fill the page's seconds, or the repeats then the last frame until then.
        """
        t = self.timing()
        hold, nohold = t["hold_seconds"], t["nohold_seconds"]
        last = len(prog.pictures) - 1
        if self._anim_settled is not None and seconds is None and self._anim_settled.pages[0] is p:
            return [self._anim_page(prog, last, labels, nohold=False)], hold
        cycle: list[str] = []
        cycle_s = 0.0
        for i, delay in enumerate(prog.delays):
            n_hold, n_nohold = self.frame_pages(delay)
            cycle += [self._anim_page(prog, i, labels, nohold=False)] * n_hold
            cycle += [self._anim_page(prog, i, labels, nohold=True)] * n_nohold
            cycle_s += n_hold * hold + n_nohold * nohold
        if prog.repeat == 0:
            k = 1 if seconds is None else max(1, round(seconds / max(cycle_s, 0.01)))
            segs, est = cycle * k, cycle_s * k
        else:
            segs, est = cycle * prog.repeat, cycle_s * prog.repeat
            rest = (seconds - est) if seconds is not None else prog.hold_last
            n = max(1 if seconds is None else 0, round(rest / hold))
            segs += [self._anim_page(prog, last, labels, nohold=False)] * n
            est += n * hold
        mode = p.mode or "hold"
        if mode != "hold" or p.special:  # the page's transition brings in the first frame
            segs[0] = self._anim_page(prog, 0, labels, nohold=False, mode=mode, special=p.special)
            est += t["transition_seconds"]
        return segs, round(est, 1)

    def _page_segments(self, p: Page, labels=None, seconds: float | None = None) -> list[str]:
        prog = self._anim_prog(p)
        if prog is None:
            return [self._page_segment(p, labels)]
        return self._anim_segments(p, prog, labels, seconds)[0]

    def anim_report(self, doc: dict) -> dict:
        """Will this normalized animation fit the sign, how long does the
        upload take, and how close can the sign get to its timing?"""
        errors: list[str] = []
        warnings: list[str] = []
        pool = len(self.sign.anim_labels)
        t = self.timing()
        out: dict = {"pool": pool, "frame_width": self.cfg.anim_frame_width,
                     "frame_height": self.cfg.anim_frame_height, "nohold_seconds": t["nohold_seconds"],
                     "hold_seconds": t["hold_seconds"]}
        if not pool:
            errors.append("animations are turned off: set sign.anim_pool_size (for example 12) in config.yaml "
                          "and restart the service")
            return {**out, "fits": False, "errors": errors, "warnings": warnings}
        try:
            prog = anim_program(doc, self.cfg.anim_frame_width, self.cfg.anim_frame_height,
                                self.cfg.anim_hold_last_seconds)
        except protocol.ProtocolError as e:
            return {**out, "fits": False, "errors": [str(e)], "warnings": warnings}
        distinct = prog.distinct
        if len(distinct) > pool:
            errors.append(f"{len(distinct)} different frames, but only {pool} animation picture files "
                          "(sign.anim_pool_size). Remove or reuse frames, or raise anim_pool_size.")
        h, w = prog.pictures[0].height, prog.pictures[0].width
        sc = self.sign.serial_cfg
        nbytes = protocol.picture_bytes(h, w, wakeup_nuls=sc.wakeup_nuls) * len(distinct)
        pause = protocol.PICTURE_HEADER_PAUSE + sc.inter_packet_delay
        upload = protocol.upload_seconds(nbytes, sc.baudrate, pauses=len(distinct) * pause)
        segs, est = self._anim_segments(Page(), prog, None)
        size = sum(len(s) for s in segs)
        if size > self.cfg.text_file_size:
            errors.append(f"the sign needs {size} bytes of TEXT to play it (text_file_size is "
                          f"{self.cfg.text_file_size}): use longer delays, fewer frames, or raise text_file_size")
        fast = [i for i, d in enumerate(prog.delays) if d < t["nohold_seconds"] * 0.75]
        if fast:
            warnings.append(
                f"{len(fast)} frame(s) (first: frame {fast[0]}) are shorter than the sign can show "
                f"(about {t['nohold_seconds']} s per frame); they will play slower"
            )
        cycle = sum(prog.delays)
        planned = 0.0
        for d in prog.delays:
            a, b = self.frame_pages(d)
            planned += a * t["hold_seconds"] + b * t["nohold_seconds"]
        if cycle and abs(planned - cycle) / cycle > 0.25:
            warnings.append(f"one cycle will take about {planned:.1f} s on the sign instead of {cycle:.1f} s")
        return {
            **out, "fits": not errors, "errors": errors, "warnings": warnings,
            "distinct_frames": len(distinct), "picture": f"{w}x{h}", "bytes": nbytes,
            "upload_seconds": round(upload, 1), "text_bytes": size, "cycle_seconds": round(planned, 2),
            "pages": len(segs),
        }

    def _check_icons(self, state: DisplayState) -> None:
        """422-style errors for icons the sign can't show."""
        refs: list[tuple[str | None, int | None, str]] = []
        if isinstance(state, TextState):
            refs = [(p.icon, p.icon_size, p.position) for p in state.pages]
            groups = [g for g, _ in self._steps(state)] if self._is_timed(state) else [state.pages]
        elif isinstance(state, LiveState):
            pos = ["middle"] if state.layout == "single" else ["top", "bottom"]
            refs = list(zip([state.icon, state.icon2], [state.icon_size] * 2, pos))
            groups = []
        else:
            return
        for ref, size, position in refs:
            if not ref:
                continue
            if not self.sign.icon_labels:
                raise protocol.ProtocolError("icons are turned off (sign.icon_pool_size is 0)")
            pic = self.graphics.icon(ref, size or (8 if position in ("top", "bottom") else 16))
            if position in ("top", "bottom") and pic.height > 8:
                raise protocol.ProtocolError(
                    f"icon {ref!r} is {pic.height} pixels high; a 2-line layout needs an 8x8 or 7x7 icon"
                )
        for g in groups:
            n = len([k for k in self._pictures(g) if not k.startswith(ANIM_NS)])
            if n > len(self.sign.icon_labels):
                raise protocol.ProtocolError(
                    f"{n} different icons on one screen, but only {len(self.sign.icon_labels)} icon files "
                    "(sign.icon_pool_size)"
                )

    def _check_anims(self, state: DisplayState) -> None:
        if not isinstance(state, TextState):
            return
        for p in state.pages:
            if not p.anim:
                continue
            prog = self._anim_prog(p, strict=True)
            n = len(prog.distinct)
            if n > len(self.sign.anim_labels):
                raise protocol.ProtocolError(
                    f"animation {p.anim!r} has {n} different frames, but only {len(self.sign.anim_labels)} "
                    "animation picture files (sign.anim_pool_size)"
                )

    # ------------------------------------------------------------ encoding
    def _page_segment(self, p: Page, labels: dict[str, str] | None = None) -> str:
        """ESC pos mode + [icon] + colour + font + text [+ icon]."""
        body = (
            protocol.color_code(p.color or self.cfg.default_color)
            + protocol.font_code(p.font or self.cfg.default_font)
            + (protocol.translate_tags(self.resolver.resolve(p.text)) or " ")
        )
        body = self._with_icon(body, self._page_icon(p), p.icon_pos, labels)
        return protocol.text_segment(body, mode=p.mode or "hold", position=p.position, special=p.special)

    def _live_icons(self, s: LiveState) -> list[Picture | None]:
        if s.layout == "single":
            return [self._icon(s.icon, s.icon_size, "middle")]
        return [self._icon(s.icon, s.icon_size, "top"), self._icon(s.icon2, s.icon_size, "bottom")]

    def _live_frame(self, s: LiveState, labels: dict[str, str] | None = None) -> list[str]:
        """[icon] + colour + font + call STRING [+ icon]: text updates stay zero-flicker."""
        font = protocol.font_code(s.font)
        lines = [(s.color, STRING_LABELS[0], "middle")] if s.layout == "single" else [
            (s.color, STRING_LABELS[0], "top"),
            (s.color2 or s.color, STRING_LABELS[1], "bottom"),
        ]
        return [
            protocol.text_segment(
                self._with_icon(protocol.color_code(c) + font + protocol.call_string(lbl), pic, s.icon_pos, labels),
                mode=s.mode,
                position=pos,
                special=s.special,
            )
            for (c, lbl, pos), pic in zip(lines, self._live_icons(s))
        ]

    def _segments(self, state: DisplayState) -> list[str]:
        if isinstance(state, TextState):
            return [seg for p in state.pages for seg in self._page_segments(p)]
        if isinstance(state, LiveState):
            return self._live_frame(state)
        return [protocol.text_segment(" ", mode="hold", position="middle")]

    def _validate(self, state: DisplayState) -> None:
        """Raise ProtocolError before committing anything the sign can't take."""
        self._check_icons(state)
        self._check_anims(state)
        segs = self._segments(state)
        size = sum(len(s) for s in segs)
        if size > self.cfg.text_file_size:
            raise protocol.ProtocolError(
                f"message is {size} bytes, exceeds text_file_size={self.cfg.text_file_size}"
            )

    # ------------------------------------------------------------ rendering
    def _commit(self, new: DisplayState, source: str) -> Result:
        self.state, self.source, self.updated_at = new, source, time.time()
        if self._alert:
            futs, deferred = [], True
        elif self._blank:
            futs, deferred = self._render(new), True  # stays blank (stops an old rotation)
        else:
            futs, deferred = self._render(new), False
        self._schedule_persist(immediate=not isinstance(new, LiveState))
        # notify outside the caller's lock scope is not possible here (RLock is
        # held by caller); listeners must be non-blocking (paho publish is).
        self._notify()
        return Result(futs, deferred)

    def _render(self, state: DisplayState, force: bool = True) -> list[Future]:
        """force=False (dynamic ticker): skip the TEXT write if nothing changed."""
        if self._blank is not None and not (self._alert and state is self._alert.state):
            # scheduled off time: keep the sign blank, whatever the state is
            self._stop_rotation()
            if self._anim_state is not None:
                self._arm_anim(None)
            return self._write_segments(self._segments(ClearState()), force=False)
        if isinstance(state, TextState) and self._is_timed(state):
            return self._render_rotation(state, force)
        if state is not self._rot_state:
            self._stop_rotation()
        if not isinstance(state, TextState) and self._anim_state is not None:
            self._arm_anim(None)
        if isinstance(state, LiveState):
            return self._render_live(state)
        if isinstance(state, TextState):
            if state is not self._anim_state:
                self._arm_anim(state)
            segs, pics = self._build(state.pages)
            return self._write_segments(segs, force, pics)
        return self._write_segments(self._segments(state), force)

    def _build(self, pages: list[Page]) -> tuple[list[str], tuple]:
        """Segments for pages, with their icons and frames placed in picture files."""
        pics = self._plan_icons(self._pictures(pages))
        return [seg for p in pages for seg in self._page_segments(p, pics[0])], pics

    def _arm_anim(self, state: TextState | None) -> None:
        """A lone animation with a repeat count: once it has played (estimated),
        rewrite TEXT with just its last frame, a hold page replacing an
        identical hold page (invisible)."""
        if self._anim_timer:
            self._anim_timer.cancel()
        self._anim_state, self._anim_settled, self._anim_timer = state, None, None
        if state is None or len(state.pages) != 1:
            return
        p = state.pages[0]
        prog = self._anim_prog(p)
        if prog is None or prog.repeat == 0:
            return
        _, est = self._anim_segments(p, prog, None)
        last_hold = self.timing()["hold_seconds"]
        delay = max(1.0, est - min(prog.hold_last, est) + last_hold)
        self._anim_timer = threading.Timer(delay, self._settle_anim, args=(state,))
        self._anim_timer.daemon = True
        self._anim_timer.start()

    def _settle_anim(self, state: TextState) -> None:
        with self._lock:
            if state is not self._anim_state or self._alert or self.state is not state:
                return
            self._anim_settled = state
            self._render(state, force=False)
        self._notify()

    def _write_segments(self, segments: list[str], force: bool, pics: tuple | None = None) -> list[Future]:
        """Upload new pictures (if any), then write TEXT A."""
        if not force and segments == self._text_on_sign and not (pics and pics[1]):
            return []
        futs = self._upload(pics)
        self._frame_on_sign = None
        self._text_on_sign = segments
        self._visible_icons = set(pics[0].values()) if pics else set()
        futs.append(self.sign.write_text(segments))
        return futs

    # ------------------------------------------------------------ timed rotation
    @staticmethod
    def _is_timed(state: TextState) -> bool:
        return len(state.pages) > 1 and any(p.duration for p in state.pages)

    def _steps(self, state: TextState) -> list[tuple[list[Page], float]]:
        """Group pages into screens (a top+bottom pair shows together) with seconds."""
        steps: list[tuple[list[Page], float]] = []
        pages, i = state.pages, 0
        while i < len(pages):
            group = [pages[i]]
            if pages[i].position == "top" and i + 1 < len(pages) and pages[i + 1].position == "bottom":
                group.append(pages[i + 1])
            durations = [p.duration for p in group if p.duration]
            steps.append((group, max(durations) if durations else self.cfg.rotation_default_seconds))
            i += len(group)
        return steps

    def _render_rotation(self, state: TextState, force: bool) -> list[Future]:
        steps = self._steps(state)
        if state is not self._rot_state:
            self._stop_rotation()
            self._rot_state, self._rot_index = state, 0
            self._rot_plan = self._seamless_plan(state)
            if self._rot_plan is None:
                self._rot_seq = self._sequence(state)
        elif not force:
            # dynamic ticker: refresh only if the text changed
            if self._rot_seq is not None:
                return self._write_sequence(state, force=False)
            idx = self._rot_index % len(steps)
            if self._rot_plan:
                return self._seamless_step(idx)
            group, seconds = steps[idx]
            segs, pics = self._screen_segments(group, seconds)
            return self._write_segments(segs, force=False, pics=pics)
        if self._rot_seq is not None:
            return self._write_sequence(state, force=True)
        self._rot_index %= len(steps)
        return self._show_step(steps)

    # ---- "play the transition once": the sign runs the whole playlist itself
    def _filler(self, p: Page) -> Page:
        """The same message, shown with no animation (replaces itself invisibly)."""
        mode = p.mode if p.mode in SEAMLESS_MODES else "hold"
        return p.model_copy(update={"mode": mode, "special": None})

    def _sequence(self, state: TextState, why: list[str] | None = None) -> _Sequence | None:
        """One TEXT file for the whole timed playlist, or None if it can't be used.

        Used when at least one screen plays its transition once. Every screen is
        written as [page, filler x n] where n makes it last about its seconds.
        The sign moves between pages on its own, so a page's transition runs
        over the previous message (true transition out) and nothing blanks.
        Falls back (None) when the file would exceed text_file_size.
        """
        steps = self._steps(state)
        why = why if why is not None else []
        if all(any(loops(p) for p in group) for group, _ in steps):
            why.append("every page repeats its transition")
            return None  # every page wants the old repeating behaviour
        try:  # every icon and animation frame of the playlist must be on the sign at once
            pics = self._plan_icons(self._pictures(state.pages))
        except PoolFull:
            log.info("playlist uses more pictures than picture files; the Pi will switch pages")
            why.append(self._pool_full_reason(state))
            return None
        labels = pics[0]
        t = self.timing()
        hold, trans = t["hold_seconds"], t["transition_seconds"]
        segments: list[str] = []
        est: list[float] = []
        for group, seconds in steps:
            prog = self._anim_prog(group[0]) if len(group) == 1 else None
            if prog is not None:
                segs, secs = self._anim_segments(group[0], prog, labels, seconds)
                segments += segs
                est.append(secs)
                continue
            main = [self._page_segment(p, labels) for p in group]
            animated = any((p.mode or "hold") not in SEAMLESS_MODES for p in group)
            if any(loops(p) for p in group):
                cycle = hold + (trans if animated else 0)
                n = max(0, round(seconds / cycle) - 1)
                filler = main
                first = cycle
            else:
                n = max(0, round((seconds - (trans if animated else 0)) / hold) - 1)
                filler = [self._page_segment(self._filler(p), labels) for p in group]
                first, cycle = hold + (trans if animated else 0), hold
            segments += main + filler * n
            est.append(round(first + cycle * n, 1))
        size = sum(len(s) for s in segments)
        if size > self.cfg.text_file_size:
            log.info("playlist too long for one TEXT file; the Pi will switch pages (brief blank)")
            why.append(
                f"too many pages for the sign's text memory ({size} bytes, text_file_size is "
                f"{self.cfg.text_file_size}): shorten animation pages or lower repeat"
            )
            return None
        return _Sequence(segments, est, pics=pics)

    def _picture_counts(self, pages: list[Page]) -> tuple[int, int]:
        """(distinct icons, distinct animation frames) the pages call."""
        keys = self._pictures(pages)
        frames = sum(1 for k in keys if k.startswith(ANIM_NS))
        return len(keys) - frames, frames

    def _pool_full_reason(self, state: TextState) -> str:
        icons, frames = self._picture_counts(state.pages)
        n_icons, n_anims = len(self.sign.icon_labels), len(self.sign.anim_labels)
        if frames > n_anims:
            return (f"the playlist's animations have {frames} different frames, but only {n_anims} animation "
                    "picture files (sign.anim_pool_size): use fewer or shorter animations, or raise anim_pool_size")
        return (f"the playlist uses {icons} different icons, but only {n_icons} icon files "
                "(sign.icon_pool_size)")

    def plan_playlist(self, req) -> dict:
        """Dry run: how would the sign show these pages? Writes nothing.

        path: "single" (one screen), "sign-timed" (no seconds: the sign
        rotates), "seamless" (STRING swaps), "sequence" (the sign runs one
        TEXT file), "pi" (the Pi writes each screen, brief blank) or
        "invalid" (the sign can't take it at all; reason says why).
        """
        out: dict = {
            "text_limit": self.cfg.text_file_size,
            "icon_pool": len(self.sign.icon_labels), "anim_pool": len(self.sign.anim_labels),
        }
        with self._lock:
            try:
                state = self._text_state(req)
                out["icons"], out["anim_frames"] = self._picture_counts(state.pages)
                self._validate(state)
            except protocol.ProtocolError as e:
                return {**out, "path": "invalid", "reason": str(e)}
            out["screens"] = len(self._steps(state))
            if not self._is_timed(state):
                path = "single" if out["screens"] == 1 else "sign-timed"
                reason = ""
                if out["anim_frames"] > out["anim_pool"] or out["icons"] > out["icon_pool"]:
                    path, reason = "invalid", self._pool_full_reason(state)
                return {**out, "path": path, "reason": reason}
            if self._seamless_plan(state) is not None:
                return {**out, "path": "seamless", "reason": ""}
            why: list[str] = []
            seq = self._sequence(state, why)
            if seq is not None:
                return {**out, "path": "sequence", "reason": "",
                        "text_bytes": sum(len(s) for s in seq.segments)}
            return {**out, "path": "pi", "reason": why[0] if why else ""}

    def _write_sequence(self, state: TextState, force: bool) -> list[Future]:
        seq = self._sequence(state)
        if seq is None:  # dynamic text grew past the file size: Pi-timed instead
            self._rot_seq = None
            self._rot_index = 0
            return self._show_step(self._steps(state))
        if not force and seq.segments == self._text_on_sign and not (seq.pics and seq.pics[1]):
            return []
        seq.started_at = time.time()
        self._rot_seq = seq
        return self._write_segments(seq.segments, force=True, pics=seq.pics)

    def _screen_segments(self, group: list[Page], seconds: float) -> tuple[list[str], tuple]:
        """One Pi-timed screen (segments, pictures). A play-once page is
        followed by enough hold copies that the sign never loops back to the
        transition before the Pi switches pages."""
        prog = self._anim_prog(group[0]) if len(group) == 1 else None
        if prog is not None:
            pics = self._plan_icons(self._pictures(group))
            segs, _ = self._anim_segments(group[0], prog, pics[0], seconds)
            if sum(len(s) for s in segs) > self.cfg.text_file_size:  # one pass is always enough
                segs, _ = self._anim_segments(group[0], prog, pics[0])
            return segs, pics
        main, pics = self._build(group)
        if any(loops(p) for p in group) or all((p.mode or "hold") in SEAMLESS_MODES for p in group):
            return main, pics
        filler = [self._page_segment(self._filler(p), pics[0]) for p in group]
        segs = list(main)
        n = int(seconds / max(self.timing()["hold_seconds"], 0.5)) + 2
        for _ in range(n):
            if sum(len(s) for s in segs + filler) > self.cfg.text_file_size:
                break
            segs += filler
        return segs, pics

    # ---- seamless (blank-free) rotation via STRING files
    def _pool_labels_for(self, state: TextState) -> tuple[str, ...]:
        """STRING pool labels, or () when a page can't be a STRING swap (animations)."""
        if any(p.anim for p in state.pages):
            return ()
        return self.sign.pool_labels

    def _seamless_plan(self, state: TextState) -> _SeamlessPlan | None:
        """Plan a rotation that switches screens with STRING writes only.

        Writing a TEXT file makes the sign blank; writing STRING files doesn't.
        Each line of the frame gets one STRING slot per colour/font run needed by
        any screen (a shortest common supersequence), so a red page and a green
        page can share the frame: unused slots are simply empty.
        Returns None (fall back to one TEXT write per screen) when screens use
        transitions other than hold/flash, mix layouts, use non-style tags, or
        need more slots/characters than available.
        """
        pool = self._pool_labels_for(state)
        if not pool:
            return None
        steps = self._steps(state)
        shapes = {tuple(p.position for p in group) for group, _ in steps}
        modes = {(p.mode or "hold", p.special) for group, _ in steps for p in group}
        if len(shapes) != 1 or len(modes) != 1:
            return None
        (mode, special), = modes
        if mode not in SEAMLESS_MODES:
            return None
        positions = shapes.pop()

        # icons are part of the frame (a picture can't live in a STRING file):
        # every screen must have the same icon layout on each line. Different
        # pictures in the same place are swapped by re-uploading the picture
        # file, which only happens if that doesn't blank the sign.
        icon_pool = iter(self.sign.icon_labels)
        icon_by_keys: dict[tuple, str] = {}
        line_icons: list[tuple[list[Picture], str, str] | None] = []  # (pics per step, label, pos)
        for li in range(len(positions)):
            pics = [self._page_icon(group[li]) for group, _ in steps]
            layouts = {
                (group[li].icon_pos, pic.height, pic.width) if pic else None for pic, (group, _) in zip(pics, steps)
            }
            if len(layouts) != 1:
                return None  # some screens have an icon here and others don't, or sizes differ
            if pics[0] is None:
                line_icons.append(None)
                continue
            keys = tuple(p.key for p in pics)  # type: ignore[union-attr]
            if len(set(keys)) > 1 and self.cfg.picture_upload_blanks:
                return None
            if keys not in icon_by_keys:
                try:
                    icon_by_keys[keys] = next(icon_pool)
                except StopIteration:
                    return None
            line_icons.append((pics, icon_by_keys[keys], steps[0][0][li].icon_pos))  # type: ignore[arg-type]

        # per line: each screen's style runs
        lines_runs: list[list[list[tuple]]] = []
        for li in range(len(positions)):
            per_step = []
            for group, _ in steps:
                p = group[li]
                runs = protocol.style_runs(p.text, p.color or self.cfg.default_color, p.font or self.cfg.default_font)
                if runs is None:
                    return None
                for _, _, text in runs:
                    if len(self._final_text(text)) > self.cfg.string_size:
                        return None  # too long for a STRING file (e.g. long scrolling text)
                per_step.append(runs)
            lines_runs.append(per_step)

        # slots per line = shortest common supersequence of the screens' styles
        labels = iter(pool)
        frame, slot_labels = [], []
        for li, per_step in enumerate(lines_runs):
            slots: list[tuple] = []
            for runs in per_step:
                slots = protocol.shortest_common_supersequence(slots, [(c, f) for c, f, _ in runs])
            # a slot without colour/font code would inherit the previous slot's
            # style, so a line must not mix "default" with explicit values
            for k in (0, 1):
                vals = {s[k] for s in slots}
                if None in vals and len(vals) > 1:
                    return None
            try:
                lbls = [next(labels) for _ in slots]
            except StopIteration:
                return None  # not enough STRING files
            slot_labels.append((slots, lbls))
            body = "".join(
                protocol.color_code(c) + protocol.font_code(f) + protocol.call_string(lbl)
                for (c, f), lbl in zip(slots, lbls)
            )
            if line_icons[li]:
                pics, ilbl, ipos = line_icons[li]
                body = self._with_icon(body, pics[0], ipos, {pics[0].key: ilbl})
            frame.append(protocol.text_segment(body or " ", mode=mode, position=positions[li], special=special))

        step_strings = []
        for si in range(len(steps)):
            assign: dict[str, str] = {}
            for li, (slots, lbls) in enumerate(slot_labels):
                for lbl in lbls:
                    assign[lbl] = ""
                k = 0
                for c, f, text in lines_runs[li][si]:  # greedy embedding into the slots
                    while slots[k] != (c, f):
                        k += 1
                    assign[lbls[k]] += text
                    k += 1
            step_strings.append(assign)
        step_pictures = [
            {li_icon[1]: li_icon[0][si] for li_icon in line_icons if li_icon} for si in range(len(steps))
        ]
        key = ("rotation", tuple(frame))
        return _SeamlessPlan(key, frame, step_strings, step_pictures)

    def _final_text(self, template: str) -> str:
        return protocol.sanitize(self.resolver.resolve(template)).replace("{{", "{")

    def _seamless_step(self, idx: int) -> list[Future]:
        plan = self._rot_plan
        assert plan is not None
        strings = {lbl: self._final_text(t)[: self.cfg.string_size] for lbl, t in plan.step_strings[idx].items()}
        changed = [(lbl, t) for lbl, t in strings.items() if self._strings_on_sign.get(lbl) != t]
        pictures = plan.step_pictures[idx] if plan.step_pictures else {}
        pic_uploads = [(lbl, pic) for lbl, pic in pictures.items() if self._icons.on_sign.get(lbl) != pic.key]
        futs: list[Future] = self._upload(({p.key: lbl for lbl, p in pictures.items()}, pic_uploads))
        if self._frame_on_sign != plan.key:
            # first screen: pictures and strings, then write the frame once (one blank at start)
            self._visible_icons = set(pictures)
            for lbl, t in changed:
                futs.append(self.sign.write_string(lbl, t))
                self._strings_on_sign[lbl] = t
            futs.append(self.sign.write_text(plan.frame))
            self._frame_on_sign, self._text_on_sign = plan.key, None
            return futs
        # later screens: clear old slots then fill new ones, back to back, so the
        # swap looks instant (no TEXT write, so the sign never blanks)
        ordered = [x for x in changed if x[1] == ""] + [x for x in changed if x[1] != ""]
        for n, (lbl, t) in enumerate(ordered):
            last = n == len(ordered) - 1
            futs.append(self.sign.write_string(lbl, t, delay_after=None if last else 0.0))
            self._strings_on_sign[lbl] = t
        return futs

    def _show_step(self, steps) -> list[Future]:
        group, seconds = steps[self._rot_index]
        if self._rot_plan:
            futs = self._seamless_step(self._rot_index)
        else:
            segs, pics = self._screen_segments(group, seconds)
            futs = self._write_segments(segs, force=True, pics=pics)
        if self._rot_timer:
            self._rot_timer.cancel()
        state = self._rot_state
        self._rot_timer = threading.Timer(seconds, self._advance_rotation, args=(state,))
        self._rot_timer.daemon = True
        self._rot_next_at = time.time() + seconds
        self._rot_timer.start()
        return futs

    def _advance_rotation(self, state: TextState) -> None:
        with self._lock:
            if state is not self._rot_state or self._alert:
                return
            steps = self._steps(state)
            self._rot_index = (self._rot_index + 1) % len(steps)
            self._show_step(steps)
        self._notify()

    def _stop_rotation(self) -> None:
        if self._rot_timer:
            self._rot_timer.cancel()
        self._rot_timer, self._rot_state, self._rot_index, self._rot_plan = None, None, 0, None
        self._rot_seq = None

    def _rotation_info(self) -> dict | None:
        if self._rot_state is None:
            return None
        steps = self._steps(self._rot_state)
        seq = self._rot_seq
        if seq is not None:
            # the sign runs the playlist: estimate where it is
            total = sum(seq.est_seconds) or 1
            t = (time.time() - seq.started_at) % total
            idx = 0
            while idx < len(seq.est_seconds) - 1 and t >= seq.est_seconds[idx]:
                t -= seq.est_seconds[idx]
                idx += 1
            return {
                "index": idx,
                "count": len(steps),
                "seconds": seq.est_seconds[idx],
                "next_in": max(0.0, round(seq.est_seconds[idx] - t, 1)),
                "seamless": True,
                "sign_timed": True,
                "approximate": True,
            }
        return {
            "index": self._rot_index,
            "count": len(steps),
            "seconds": steps[self._rot_index][1],
            "next_in": max(0.0, round(self._rot_next_at - time.time(), 1)),
            "seamless": self._rot_plan is not None,
        }

    def _live_lines(self, s: LiveState) -> list[str]:
        return [protocol.strip_tags(self.resolver.resolve(line))[: self.cfg.string_size] for line in s.lines]

    def _render_live(self, s: LiveState) -> list[Future]:
        futs: list[Future] = []
        pics = self._plan_icons({p.key: p for p in self._live_icons(s) if p is not None})
        frame = self._live_frame(s, pics[0])
        frame_key = ("live", tuple(frame))  # layout, colours, font, mode and icon files
        rewrite_frame = frame_key != self._frame_on_sign or bool(pics[1])
        for label, text in zip(STRING_LABELS, self._live_lines(s)):
            if rewrite_frame or self._strings_on_sign.get(label) != text:
                futs.append(self.sign.write_string(label, text))
                self._strings_on_sign[label] = text
        if rewrite_frame:
            # Strings and pictures first so the frame's first paint is complete.
            futs += self._upload(pics)
            futs.append(self.sign.write_text(frame))
            self._frame_on_sign = frame_key
            self._text_on_sign = None
            self._visible_icons = set(pics[0].values())
        return futs

    # ------------------------------------------------------------ persistence
    def _schedule_persist(self, immediate: bool) -> None:
        if self.store is None:
            return
        due = time.monotonic() - self._last_persist >= self.cfg.persist_interval
        if immediate or due:
            if self._persist_timer:
                self._persist_timer.cancel()
                self._persist_timer = None
            self._persist_now()
        elif self._persist_timer is None:
            self._persist_timer = threading.Timer(self.cfg.persist_interval, self._persist_deferred)
            self._persist_timer.daemon = True
            self._persist_timer.start()

    def _persist_deferred(self) -> None:
        with self._lock:
            self._persist_timer = None
            self._persist_now()

    def _persist_now(self) -> None:
        if self.store is None:
            return
        try:
            self.store.set(STATE_KEY, self.state.model_dump())
            self._last_persist = time.monotonic()
        except Exception:  # pragma: no cover
            log.exception("failed to persist display state")
