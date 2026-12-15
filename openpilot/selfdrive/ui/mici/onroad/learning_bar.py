"""The learning bar, bottom left just above the brake bar: how much of the driving model's stopping the comma has
collected for a review of its profile (selfdrive/controls/lib/learning.py), on one line: the short model name, a thin
pill that fills blue (green once it's ready for review) and "lights 12/20 signs 4/10 you 3" (you: the stops you
stepped in on). Read every few seconds."""
import time

import raylib_nb as rl

from openpilot.selfdrive.controls.lib import learning
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached

CHECK_EVERY = 10.0  # s between reads of the saved stops (a new one comes at most once a stop)
BAR_W, BAR_H = 90, 7
LEFT, ABOVE_BOTTOM = 12, 22  # px: clear of the brake bar (12 px, 3 px up)
FONT = 16
TRACK = rl.Color(255, 255, 255, 60)
FILL = rl.Color(70, 150, 255, 230)
READY = rl.Color(80, 220, 120, 240)
TEXT = rl.Color(255, 255, 255, 200)
SHADOW = rl.Color(0, 0, 0, 150)


def short_name(display_name: str) -> str:
  """'Chronos (December 02, 2026)' -> 'Chronos'."""
  return display_name.split(' (')[0].strip()


def model_display_name(big: bool) -> str:
  try:
    from openpilot.selfdrive.controls.lib.stop_recorder import _model_name
    return _model_name(big)
  except Exception:
    return ''


class LearningBar:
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

  def render(self, rect: rl.Rectangle, sm) -> None:
    self._update(sm)
    p = self._progress
    if p is None:
      return
    font = gui_app.font(FontWeight.BOLD)
    x = rect.x + LEFT
    y = rect.y + rect.height - ABOVE_BOTTOM - BAR_H
    name = short_name(self._model)
    ty = y + BAR_H / 2 - FONT / 2
    rl.draw_text_ex(font, name, rl.Vector2(x + 1, ty + 1), FONT, 0, SHADOW)
    rl.draw_text_ex(font, name, rl.Vector2(x, ty), FONT, 0, TEXT)
    x += measure_text_cached(font, name, FONT).x + 8
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, BAR_W, BAR_H), 1.0, 8, TRACK)
    if p['fill'] > 0:
      w = max(BAR_H, BAR_W * p['fill'])
      rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, BAR_H), 1.0, 8, READY if p['ready'] else FILL)
    text = learning.label(p)
    tx = x + BAR_W + 8
    rl.draw_text_ex(font, text, rl.Vector2(tx + 1, ty + 1), FONT, 0, SHADOW)
    rl.draw_text_ex(font, text, rl.Vector2(tx, ty), FONT, 0, READY if p['ready'] else TEXT)
