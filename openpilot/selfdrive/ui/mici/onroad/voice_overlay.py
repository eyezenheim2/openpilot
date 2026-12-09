"""The voice assistant ("Hey comma, …") on the driving screen (selfdrive/voice/VOICE_DESIGN.md), from the state voiced writes to /dev/shm/voice.json:

  REC       a big pulsing red dot, "REC" and the time recorded, at the top while she records the cabin
  logo      a small comma logo, top center, while on; it glows yellow while listening after the trigger words, and is grey with
            "plug in the mic" / "mic busy" / "setup" under it while she can't hear
  caption   her answer, at the bottom (her name in yellow), for a few seconds
  prompt    "Hold the wheel to move left 1 cm" with a countdown bar, then the result in green (or "No change" in grey)
  memo      a big pulsing "MEMO 0:12" at the top while she records a voice memo
  timer     a big countdown at the top while its timer runs ("Hey comma, set a timer for ten minutes")
  warning   the one-time recording notice, or "Steer ratio can't be changed while driving", across the top
  panel     a camera offset / steer ratio change or readout: not drawn here; the driving screen opens the same control
            bar a tap (offset) or a hold (steer ratio) opens, with the new value
  train     "Say "hey comma"  take 3 of 8": recording your own trigger words (Settings -> Device), in the middle
            (draw_train_box, also the popup in Settings)
  mic meter what the USB-C mic hears while she waits for "Hey comma" (after its boost), a row of dashes just under the
            brake-pressure dashes, "MIC" on its left and the boost ("3x") on its right (draw_mic_meter)

The file is read at most five times a second; a state older than 2 s (voiced stopped) shows nothing.
"""
import json
import math
import time

import raylib_nb as rl

from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget

STATE_PATH = '/dev/shm/voice.json'
READ_S = 0.2
STALE_S = 2.0
RED = rl.Color(255, 45, 45, 255)
YELLOW = rl.Color(255, 214, 0, 255)
GREEN = rl.Color(60, 220, 110, 255)
GREY = rl.Color(150, 150, 150, 255)
BLUE = rl.Color(54, 149, 255, 255)
WHITE = rl.Color(255, 255, 255, 255)
BACK = rl.Color(15, 15, 18, 205)
PROMPT_S = 5.0
# the analog clock at the bottom left of the driving screen (augmented_road_view._draw_analog_clock_icon): its hands
# reach 100 * 0.40 * 0.84 * 1.5 = 50.4 px from a center that far above the bottom, so it fills the bottom ~101 px.
# Her chip sits low enough to clear the speed above it, just over the tips of the clock's hands.
LOGO_D = 46  # the comma logo's round badge, top center


def comma_circles(cx: float, cy: float, r: float, n: int = 16) -> list[tuple[float, float, float]]:
  """The comma: a round head (radius r at cx, cy) and a tail that runs down from its lower right and curls left,
  as circles shrinking along a curve. (x, y, radius) each, to draw filled."""
  out = [(cx, cy, r)]
  x0, y0 = cx + 0.50 * r, cy + 0.45 * r
  x1, y1 = cx + 0.62 * r, cy + 1.45 * r
  x2, y2 = cx - 0.55 * r, cy + 2.05 * r
  for i in range(1, n + 1):
    f = i / n
    x = (1 - f) ** 2 * x0 + 2 * (1 - f) * f * x1 + f * f * x2
    y = (1 - f) ** 2 * y0 + 2 * (1 - f) * f * y1 + f * f * y2
    out.append((x, y, r * (0.48 * (1 - f) ** 1.2 + 0.07)))
  return out



def rec_time(since: float | None, now: float) -> str:
  if since is None:
    return ""
  s = max(0, int(now - since))
  return f"{s // 60}:{s % 60:02d}"


class VoiceOverlay(Widget):
  def __init__(self):
    super().__init__()
    self._state: dict = {}
    self._read_at = 0.0

  def _read(self) -> None:
    now = time.monotonic()
    if now - self._read_at < READ_S:
      return
    self._read_at = now
    try:
      with open(STATE_PATH) as f:
        s = json.load(f)
      self._state = s if now - float(s.get("t", 0)) < STALE_S else {}
    except (OSError, ValueError, TypeError):
      self._state = {}

  @property
  def panel(self) -> dict | None:
    """{"kind": "offset" | "ratio", "id"}: she changed or read out the camera offset / steer ratio; the driving screen
    opens its own control bar for it (augmented_road_view) instead of a caption."""
    self._read()
    p = self._state.get("panel") if self._state.get("on") else None
    return p if isinstance(p, dict) and p.get("kind") in ("offset", "ratio") else None

  def _render(self, rect: rl.Rectangle) -> None:
    self._read()
    s = self._state
    if not s or not s.get("on"):
      return
    now = time.monotonic()
    if s.get("rec"):
      self._rec(rect, rec_time(s.get("rec_since"), now), now)
    if s.get("timer"):
      self._timer(rect, str(s["timer"]))
    if s.get("memo"):
      self._memo(rect, str(s["memo"]), now)
    self._chip(rect, s, now)
    if s.get("caption"):
      self._caption(rect, s["caption"])
    if s.get("prompt"):
      self._prompt(rect, s["prompt"])
    if s.get("warn"):
      self._warning(rect, s["warn"])
    if s.get("train"):
      draw_train_box(rect, s, now)

  def draw_mic_meter(self, dash_left: float, y: float, dash_w: float, gap: float, count: int, label_left: float,
                     label_right: float, font_size: int) -> None:
    """The passive mic level under the brake-pressure dashes (augmented_road_view._draw_fuel_gauge): one dash lit per
    tenth, blue, the last two red (too loud); "MIC" on the left, the boost on the right. Only while she's listening
    through the USB-C mic."""
    self._read()
    s = self._state
    if not s or not s.get("on") or s.get("mic") != "usb" or not s.get("ready"):
      return
    level = max(0.0, min(1.0, float(s.get("mic_level") or 0.0)))
    lit = int(round(level * count))
    font = gui_app.font(FontWeight.DISPLAY)
    for i in range(count):
      col = (RED if i >= count - 2 else BLUE) if i < lit else rl.Color(70, 74, 80, 255)
      rl.draw_rectangle_rec(rl.Rectangle(dash_left + i * (dash_w + gap), y - 1.5, dash_w, 3), col)
    mic = "MIC"
    ext = measure_text_cached(font, mic, font_size, 0)
    rl.draw_text_ex(font, mic, rl.Vector2(label_left - ext.x, y - ext.y / 2), font_size, 0, GREY)
    boost = f"{int(s.get('boost') or 1)}x"
    ext = measure_text_cached(font, boost, font_size, 0)
    rl.draw_text_ex(font, boost, rl.Vector2(label_right, y - ext.y / 2), font_size, 0, GREY)

  # ---------------------------------------------------------------- pieces
  @staticmethod
  def _text_w(text: str, size: int, weight=FontWeight.BOLD) -> float:
    return measure_text_cached(gui_app.font(weight), text, size, 0).x

  def _rec(self, rect: rl.Rectangle, elapsed: str, now: float) -> None:
    size, h = 30, 44
    w = 34 + 14 + self._text_w("REC", size) + 14 + self._text_w(elapsed, 24, FontWeight.SEMI_BOLD) + 20
    x = rect.x + rect.width * 0.30 - w / 2
    y = rect.y + 10
    r = rl.Rectangle(x, y, w, h)
    rl.draw_rectangle_rounded(r, 1.0, 16, BACK)
    rl.draw_rectangle_rounded_lines_ex(r, 1.0, 16, 3, RED)
    pulse = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(now * 2 * math.pi * 1.2))
    cx, cy = x + 26, y + h / 2
    rl.draw_circle(int(cx), int(cy), 16 * (0.8 + 0.4 * pulse), rl.Color(255, 45, 45, int(70 * pulse)))  # the glow
    rl.draw_circle(int(cx), int(cy), 11, RED)
    tx = cx + 22
    rl.draw_text_ex(gui_app.font(FontWeight.BOLD), "REC", rl.Vector2(tx, cy - size / 2), size, 0, WHITE)
    tx += self._text_w("REC", size) + 12
    rl.draw_text_ex(gui_app.font(FontWeight.SEMI_BOLD), elapsed, rl.Vector2(tx, cy - 12), 24, 0, rl.Color(255, 205, 205, 255))

  def _chip(self, rect: rl.Rectangle, s: dict, now: float) -> None:
    """A small comma logo, top center: white while she waits for the trigger words, glowing yellow while she listens
    after them, grey with a short note under it when she can't hear (no mic, mic busy, setting up)."""
    plugged = s.get("mic") == "usb"
    ready = s.get("ready") and plugged
    waiting = s.get("mic") == "usb-wait"  # plugged in, micd waiting for the mic to be free
    note = "" if ready else "setup" if plugged else "mic busy" if waiting else "plug in the mic"
    listening = bool(s.get("listening")) and ready
    d = LOGO_D
    cx, cy = rect.x + rect.width / 2, rect.y + 10 + d / 2
    if listening:  # after the trigger words: a pulsing yellow glow
      pulse = 0.5 + 0.5 * math.sin(now * 2 * math.pi * 2)
      rl.draw_circle(int(cx), int(cy), d / 2 + 6 + 4 * pulse, rl.Color(YELLOW.r, YELLOW.g, YELLOW.b, int(60 + 60 * pulse)))
    rl.draw_circle(int(cx), int(cy), d / 2, BACK)
    if listening:
      rl.draw_ring(rl.Vector2(cx, cy), d / 2 - 3, d / 2, 0, 360, 36, YELLOW)
    col = YELLOW if listening else WHITE if ready else GREY
    r = d * 0.17  # the comma's head; it hangs about 3 heads tall, so it's centered a little above the middle
    for x, y, rr in comma_circles(cx - r * 0.05, cy - r * 0.55, r):
      rl.draw_circle_v(rl.Vector2(x, y), rr, col)
    if note:
      size = 16
      w = self._text_w(note, size, FontWeight.SEMI_BOLD)
      rl.draw_text_ex(gui_app.font(FontWeight.SEMI_BOLD), note, rl.Vector2(cx - w / 2, cy + d / 2 + 4), size, 0, GREY)

  def _memo(self, rect: rl.Rectangle, text: str, now: float) -> None:
    """Recording a voice memo: a big pulsing red dot, "MEMO" and its time, top center."""
    size = 44
    w = 34 + 22 + self._text_w("MEMO", size) + 18 + self._text_w(text, size) + 26
    h = 66
    x, y = rect.x + (rect.width - w) / 2, rect.y + 70
    r = rl.Rectangle(x, y, w, h)
    rl.draw_rectangle_rounded(r, 0.5, 16, BACK)
    rl.draw_rectangle_rounded_lines_ex(r, 0.5, 16, 3, RED)
    pulse = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(now * 2 * math.pi * 1.2))
    cx, cy = x + 34, y + h / 2
    rl.draw_circle(int(cx), int(cy), 22 * (0.8 + 0.4 * pulse), rl.Color(255, 45, 45, int(70 * pulse)))
    rl.draw_circle(int(cx), int(cy), 15, RED)
    tx = cx + 30
    rl.draw_text_ex(gui_app.font(FontWeight.BOLD), "MEMO", rl.Vector2(tx, cy - size / 2), size, 0, WHITE)
    tx += self._text_w("MEMO", size) + 18
    rl.draw_text_ex(gui_app.font(FontWeight.BOLD), text, rl.Vector2(tx, cy - size / 2), size, 0, rl.Color(255, 205, 205, 255))

  def _timer(self, rect: rl.Rectangle, text: str) -> None:
    """The countdown, big, top center-right (REC sits top left of center): readable at a glance."""
    label, size, lsize = "TIMER", 64, 22
    tw = self._text_w(text, size)
    w = max(tw, self._text_w(label, lsize, FontWeight.SEMI_BOLD)) + 48
    h = 22 + lsize + size + 4
    x, y = rect.x + rect.width * 0.70 - w / 2, rect.y + 10
    r = rl.Rectangle(x, y, w, h)
    rl.draw_rectangle_rounded(r, 0.3, 12, BACK)
    rl.draw_rectangle_rounded_lines_ex(r, 0.3, 12, 3, BLUE)
    lw = self._text_w(label, lsize, FontWeight.SEMI_BOLD)
    rl.draw_text_ex(gui_app.font(FontWeight.SEMI_BOLD), label, rl.Vector2(x + (w - lw) / 2, y + 8), lsize, 0, BLUE)
    rl.draw_text_ex(gui_app.font(FontWeight.BOLD), text, rl.Vector2(x + (w - tw) / 2, y + 12 + lsize), size, 0, WHITE)

  def _caption(self, rect: rl.Rectangle, text: str) -> None:
    size, h = 24, 40
    name = "comma:  "
    w = self._text_w(name, size) + self._text_w(text, size, FontWeight.SEMI_BOLD) + 36
    w = min(w, rect.width * 0.7)
    x, y = rect.x + (rect.width - w) / 2, rect.y + rect.height - h - 12
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), 0.5, 12, BACK)
    rl.draw_text_ex(gui_app.font(FontWeight.BOLD), name, rl.Vector2(x + 18, y + (h - size) / 2), size, 0, YELLOW)
    rl.draw_text_ex(gui_app.font(FontWeight.SEMI_BOLD), text, rl.Vector2(x + 18 + self._text_w(name, size), y + (h - size) / 2),
                    size, 0, WHITE)

  def _prompt(self, rect: rl.Rectangle, p: dict) -> None:
    text, state = str(p.get("text", "")), p.get("state")
    size = 28
    w = max(self._text_w(text, size) + 48, rect.width * 0.5)
    h = 74 if state == "wait" else 56
    x, y = rect.x + (rect.width - w) / 2, rect.y + rect.height * 0.40 - h / 2
    color = YELLOW if state == "wait" else GREEN if state == "done" else GREY
    r = rl.Rectangle(x, y, w, h)
    rl.draw_rectangle_rounded(r, 0.3, 12, rl.Color(10, 10, 12, 225))
    rl.draw_rectangle_rounded_lines_ex(r, 0.3, 12, 3, color)
    rl.draw_text_ex(gui_app.font(FontWeight.BOLD), text, rl.Vector2(x + (w - self._text_w(text, size)) / 2, y + 12), size, 0, color)
    if state == "wait":  # the countdown
      frac = max(0.0, min(1.0, float(p.get("left", 0.0)) / PROMPT_S))
      bar = rl.Rectangle(x + 24, y + h - 20, (w - 48), 8)
      rl.draw_rectangle_rounded(bar, 1.0, 8, rl.Color(60, 60, 60, 255))
      rl.draw_rectangle_rounded(rl.Rectangle(bar.x, bar.y, bar.width * frac, bar.height), 1.0, 8, color)

  def _warning(self, rect: rl.Rectangle, text: str) -> None:
    from openpilot.system.ui.lib.wrap_text import wrap_text
    size = 22
    lines = wrap_text(gui_app.font(FontWeight.SEMI_BOLD), text, size, int(rect.width * 0.86))
    h = 16 + len(lines) * (size + 4)
    x, w = rect.x + rect.width * 0.06, rect.width * 0.88
    y = rect.y + 62
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), 0.25, 12, rl.Color(120, 70, 0, 235))
    for i, line in enumerate(lines):
      lw = self._text_w(line, size, FontWeight.SEMI_BOLD)
      rl.draw_text_ex(gui_app.font(FontWeight.SEMI_BOLD), line, rl.Vector2(x + (w - lw) / 2, y + 8 + i * (size + 4)), size, 0, WHITE)


def read_state() -> dict:
  """voiced's state, or {} if it isn't running (stale)."""
  try:
    with open(STATE_PATH) as f:
      s = json.load(f)
    return s if time.monotonic() - float(s.get("t", 0)) < STALE_S else {}
  except (OSError, ValueError, TypeError):
    return {}


def train_lines(s: dict, wake: str) -> tuple[str, str, rl.Color]:
  """The box while recording your trigger words: (big line, small line, color), from voiced's state."""
  tr = s.get("train") if s else None
  if not s:
    return "Turn the car on", "Parked is fine (or onroad at home). Recording starts then.", GREY
  if not s.get("on"):
    return "Turn on hey comma", "Recording needs the assistant on.", GREY
  if s.get("mic") != "usb":
    return "Plug in the USB-C mic", "Record with the mic you drive with.", GREY
  if not tr:
    return "Starting...", "", GREY
  phase, n, k = tr.get("phase"), int(tr.get("take") or 0), int(tr.get("takes") or 8)
  said = f'"{tr.get("wake") or wake}"'
  note = str(tr.get("note") or "")
  if phase == "done":
    return "Done", note or "Your trigger words are saved.", GREEN
  if phase == "again":
    return "Once more", note, YELLOW
  if phase == "got":
    return note or "Got it", f"take {n} of {k}", GREEN if note == "Got it" else YELLOW
  if phase == "wait":
    return "Get ready...", f"take {n} of {k}", GREY
  return f"Say {said}", note or f"take {n} of {k}: say it once, then pause", YELLOW


def draw_train_box(rect: rl.Rectangle, s: dict, now: float, wake: str = "hey comma") -> None:
  """The recording box, in the middle of `rect`: what to do, the take, a level bar while it hears you."""
  big, small, color = train_lines(s, wake)
  tr = (s or {}).get("train") or {}
  bsize, ssize = 40, 24
  bw = measure_text_cached(gui_app.font(FontWeight.BOLD), big, bsize, 0).x
  sw = measure_text_cached(gui_app.font(FontWeight.SEMI_BOLD), small, ssize, 0).x
  w = min(rect.width * 0.92, max(bw, sw) + 64)
  h = 150
  x, y = rect.x + (rect.width - w) / 2, rect.y + (rect.height - h) / 2
  r = rl.Rectangle(x, y, w, h)
  rl.draw_rectangle_rounded(r, 0.2, 12, rl.Color(10, 10, 12, 235))
  rl.draw_rectangle_rounded_lines_ex(r, 0.2, 12, 3, color)
  rl.draw_text_ex(gui_app.font(FontWeight.BOLD), big, rl.Vector2(x + (w - bw) / 2, y + 22), bsize, 0, color)
  rl.draw_text_ex(gui_app.font(FontWeight.SEMI_BOLD), small, rl.Vector2(x + (w - sw) / 2, y + 74), ssize, 0, WHITE)
  if tr.get("phase") == "listen":  # what the mic hears; red dot while it's taking you down
    bar = rl.Rectangle(x + 40, y + h - 30, w - 80, 10)
    level = max(0.0, min(1.0, float(s.get("mic_level") or 0.0)))
    rl.draw_rectangle_rounded(bar, 1.0, 8, rl.Color(60, 60, 60, 255))
    rl.draw_rectangle_rounded(rl.Rectangle(bar.x, bar.y, bar.width * level, bar.height), 1.0, 8, BLUE)
    if tr.get("talking"):
      a = int(160 + 95 * (0.5 + 0.5 * math.sin(now * 8)))
      rl.draw_circle(int(x + 22), int(bar.y + 5), 7, rl.Color(255, 45, 45, a))
