"""The learning circle, in the icon row at the top right of the driving view, just left of the black box (net_badge.py):
how much of the driving model's stopping the comma has collected for a review of its profile
(selfdrive/controls/lib/learning.py), as a percent inside a ring that fills clockwise from the top, blue, and turns
green at 100% (ready for review). It replaced the bar above the brake bar (Dec 15 2026, the driver's choice). Read
every few seconds."""
import time

import raylib_nb as rl

from openpilot.selfdrive.controls.lib import learning
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached

CHECK_EVERY = 10.0  # s between reads of the saved stops (a new one comes at most once a stop)
RADIUS = 16  # px: 32 px across, a little taller than the row's 26 px icons
THICK = 3.5
FONT = 13
TRACK = rl.Color(255, 255, 255, 60)
FILL = rl.Color(70, 150, 255, 230)
READY = rl.Color(80, 220, 120, 240)
TEXT = rl.Color(255, 255, 255, 230)
SHADOW = rl.Color(0, 0, 0, 150)


def percent(p: dict) -> int:
  """The fill as a whole percent, rounded down: 100 only once it's ready."""
  return 100 if p['ready'] else min(99, int(p['fill'] * 100))


def model_display_name(big: bool) -> str:
  try:
    from openpilot.selfdrive.controls.lib.stop_recorder import _model_name
    return _model_name(big)
  except Exception:
    return ''


class LearningRing:
  def __init__(self):
    self._checked = -CHECK_EVERY
    self._model = ''
    self._progress: dict | None = None

  def _update(self, sm) -> None:
    now = time.monotonic()
    if now - self._checked < CHECK_EVERY:
      return
    self._checked = now
    big = False
    try:
      big = bool(getattr(sm['modelV2'], 'big', False))
    except Exception:
      pass
    self._model = model_display_name(big)
    self._progress = learning.progress(learning.read_stops(), self._model) if self._model else None

  def render(self, right: float, top: float, sm) -> None:
    """Draws with its right edge at `right` and its top at `top`."""
    self._update(sm)
    p = self._progress
    if p is None:
      return
    pct = percent(p)
    color = READY if p['ready'] else FILL
    c = rl.Vector2(right - RADIUS, top + RADIUS - 3)  # centred on the row's 26 px icons
    rl.draw_circle_v(c, RADIUS, rl.Color(0, 0, 0, 110))
    rl.draw_ring(c, RADIUS - THICK, RADIUS, 0, 360, 40, TRACK)
    if pct > 0:
      rl.draw_ring(c, RADIUS - THICK, RADIUS, -90, -90 + 360 * pct / 100, 40, color)
    font = gui_app.font(FontWeight.BOLD)
    text = f"{pct}%"
    size = FONT
    ext = measure_text_cached(font, text, size, 0)
    while ext.x > 2 * (RADIUS - THICK) - 2 and size > 9:
      size -= 1
      ext = measure_text_cached(font, text, size, 0)
    pos = rl.Vector2(c.x - ext.x / 2, c.y - ext.y / 2)
    rl.draw_text_ex(font, text, rl.Vector2(pos.x + 1, pos.y + 1), size, 0, SHADOW)
    rl.draw_text_ex(font, text, pos, size, 0, TEXT)
