"""The comma four's tap bar on the comma 3X: a tap on the driving screen opens it (the sidebar still opens or closes
too, and the bar is drawn over it) for BAR_S seconds. Its three screens (PAGES): CAMERA OFFSET, then STEER RATIO, then
SPEAKER VOLUME (the four has the first and the last). While it's open a tap on
the left half steps the value down and the right half up, a left swipe goes to the next screen and a right swipe back
(from CAMERA OFFSET it closes the bar); each touch keeps it open BAR_S more. It is drawn with the four's sizes, SCALE
times bigger, like four_icons.py (the four's layout: mici/onroad/bar_pages.py)."""
import time

import raylib_nb as rl

from openpilot.selfdrive.ui.mici.onroad import bar_pages
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

BAR_S = 5.0
SCALE = 2.5  # the four's bar drawn this much bigger
SWIPE_SCALE = 2.0  # the four's swipe distance (bar_pages.SWIPE_MIN_DX, 80 px) this much longer here: 160 px
TAP_MAX_MOVE = 40.0  # px: more than this is a swipe, not a tap
OFFSET_RANGE, OFFSET_STEP = 0.50, 0.01  # m, as on the four and in Settings > Models > Adjust Camera Offset
PAGES = ("CAMERA OFFSET", "STEER RATIO", "SPEAKER VOLUME")
OFFSET_PAGE, RATIO_PAGE, VOLUME_PAGE = range(3)
# STEER RATIO: the fixed steer ratio, as the voice assistant sets it (voiced.py _ratio(), controlsd): RATIO_STEP a tap,
# 75%-125% of the base (the learned ratio when it was fixed, never over 23.33); the first tap fixes it at the learned
# ratio. Only while stopped, as by voice.
RATIO_STEP, RATIO_MIN_FACTOR, RATIO_MAX_FACTOR, RATIO_ABS_MAX = 0.1, 0.75, 1.25, 23.33
STANDSTILL_V = 0.5  # m/s
# SPEAKER VOLUME: the narrator's voice (DriveNarrationVolume, % of the alert sounds; soundd reads it every few seconds).
# openpilot's own alerts set their loudness from the cabin noise, as always.
VOLUME_PARAM, VOLUME_STEP, VOLUME_DEFAULT = "DriveNarrationVolume", 10, 80
NOTE_S = 2.0  # s a note under the value ("STOP TO CHANGE") shows


def step_offset(value: float, up: bool) -> float:
  return round(max(-OFFSET_RANGE, min(OFFSET_RANGE, value + (OFFSET_STEP if up else -OFFSET_STEP))), 2)


def _float(params, key) -> float | None:
  try:
    v = params.get(key)
    return float(v) if v is not None else None
  except (TypeError, ValueError):
    return None


def ratio_range(base: float) -> tuple[float, float]:
  lo = round(min(base * RATIO_MIN_FACTOR, RATIO_ABS_MAX), 1)
  return lo, round(max(lo, min(base * RATIO_MAX_FACTOR, RATIO_ABS_MAX)), 1)


def ratio_now(params, learned: float) -> tuple[float | None, bool]:
  """(the steer ratio in use, fixed?): the fixed one when it's on, else the learned one (None until it's learned)."""
  if params.get_bool("FixedSteerRatioEnabled"):
    v = _float(params, "FixedSteerRatio") or _float(params, "FixedSteerRatioBase")
    if v:
      return v, True
  return (round(learned, 1) if learned > 0 else None), False


def step_ratio(params, learned: float, up: bool, v_ego: float) -> str | None:
  """One RATIO_STEP up or down, fixing it at the learned ratio first. A note for the screen if it didn't change."""
  if abs(v_ego) > STANDSTILL_V:
    return "STOP TO CHANGE"
  fixed = params.get_bool("FixedSteerRatioEnabled")
  base = _float(params, "FixedSteerRatioBase") if fixed else None
  base = base or (round(learned, 1) if learned > 0 else None)
  if base is None:
    return "NOT LEARNED YET"
  cur, _ = ratio_now(params, learned)
  lo, hi = ratio_range(base)
  target = round((cur or base) + (RATIO_STEP if up else -RATIO_STEP), 1)
  if target < lo - 1e-6 or target > hi + 1e-6:
    return f"{lo:.1f} TO {hi:.1f}"
  if not fixed:
    params.put("FixedSteerRatioBase", float(base))
    params.put_bool("FixedSteerRatioEnabled", True)
  params.put("FixedSteerRatio", float(target))
  return None


def volume_now(params) -> int:
  try:
    v = params.get(VOLUME_PARAM, return_default=True)
    return max(0, min(100, int(VOLUME_DEFAULT if v is None else v)))
  except (TypeError, ValueError):
    return VOLUME_DEFAULT


def step_volume(params, up: bool) -> int:
  v = volume_now(params)
  v = max(0, min(100, (v // VOLUME_STEP + (1 if up else 0 if v % VOLUME_STEP else -1)) * VOLUME_STEP))
  params.put(VOLUME_PARAM, int(v))
  return v


class TapBar:
  def __init__(self):
    self.page = 0  # PAGES: 0 camera offset, 1 steer ratio, 2 speaker volume
    self.until = 0.0  # open until then (time.monotonic())
    self.note, self.note_until = "", 0.0  # a note under the value (step_ratio())

  def is_open(self, now: float) -> bool:
    return now < self.until

  def open(self, now: float) -> None:
    self.page, self.until = 0, now + BAR_S

  def close(self) -> None:
    self.until = 0.0

  @staticmethod
  def covers(content: rl.Rectangle, y: float) -> bool:
    """Whether the open bar's black band is over this height of the screen."""
    top, height = bar_pages.bar_box(rl.Rectangle(content.x / SCALE, 0, content.width / SCALE, gui_app.height / SCALE))
    return top * SCALE <= y <= (top + height) * SCALE

  def swipe(self, now: float, dx: float, dy: float) -> bool:
    """A sideways swipe while open: to the next or the last screen, or closed. False if it isn't one."""
    dx, dy = dx / SWIPE_SCALE, dy / SWIPE_SCALE
    if abs(dx) < bar_pages.SWIPE_MIN_DX or abs(dx) <= abs(dy):
      return False
    page = min(self.page + 1, len(PAGES) - 1) if dx < 0 else self.page - 1
    if page < 0:
      self.close()
    else:
      self.page, self.until = page, now + BAR_S
    return True

  def tap(self, now: float, x: float, content: rl.Rectangle, params, learned_ratio: float = 0.0,
          v_ego: float = 0.0) -> float | None:
    """A tap while open: the left half of the view down, the right half up. Returns the new camera offset, if that
    screen is showing. learned_ratio, v_ego: for STEER RATIO (the learned ratio; changed only while stopped)."""
    up = x >= content.x + content.width / 2
    self.until = now + BAR_S
    if self.page == RATIO_PAGE:
      note = step_ratio(params, learned_ratio, up, v_ego)
      self.note, self.note_until = (note, now + NOTE_S) if note else ("", 0.0)
      return None
    if self.page == VOLUME_PAGE:
      step_volume(params, up)
      return None
    value = step_offset(float(params.get("CameraOffset", return_default=True) or 0.0), up)
    params.put("CameraOffset", value)
    return value

  def draw(self, content: rl.Rectangle, params, learned_ratio: float = 0.0) -> None:
    """The black band across the whole screen (over the sidebar too); the value, - and + over the driving view."""
    s = SCALE
    four = rl.Rectangle(content.x / s, 0, content.width / s, gui_app.height / s)
    top, height = bar_pages.bar_box(four)
    rl.draw_rectangle_rec(rl.Rectangle(0, top * s, gui_app.width, height * s), rl.BLACK)
    font = gui_app.font(FontWeight.DISPLAY)
    rl.rl_push_matrix()
    try:
      rl.rl_scalef(s, s, 1.0)
      label, active = PAGES[self.page], True
      if self.page == RATIO_PAGE:
        ratio, fixed = ratio_now(params, learned_ratio)
        value = f"{ratio:.1f}" if ratio else "--"
        label = f"{label} · {'FIXED' if fixed else 'LEARNED'}" if ratio else label
      elif self.page == VOLUME_PAGE:
        value = f"{volume_now(params)}%"
      else:
        value = f"{float(params.get('CameraOffset', return_default=True) or 0.0):+.2f}"
      if self.note and time.monotonic() < self.note_until:
        label, active = self.note, False
      m = measure_text_cached(font, value, 82, 0)
      rl.draw_text_ex(font, value, rl.Vector2(four.x + (four.width - m.x) / 2, top + height * 0.24), 82, 0, rl.WHITE)
      for symbol, x in (("-", four.x + four.width * 0.16), ("+", four.x + four.width * 0.84)):
        m = measure_text_cached(font, symbol, 68, 0)
        rl.draw_text_ex(font, symbol, rl.Vector2(x - m.x / 2, top + (height - m.y) / 2), 68, 0, bar_pages.GREEN)
      m = measure_text_cached(font, label, 22, 0)
      rl.draw_text_ex(font, label, rl.Vector2(four.x + (four.width - m.x) / 2, top + height * 0.72), 22, 0,
                      rl.WHITE if active else bar_pages.GREY)
      bar_pages.draw_dots(four, self.page, len(PAGES))
    finally:
      rl.rl_pop_matrix()
