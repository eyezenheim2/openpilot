"""The comma four's right swipe while engaged: the USB side camera full screen for PEEK_S, as on the comma 3X (blindspotd
makes its picture while PEEK_PATH says so, whatever BlindspotCamView is). A tap closes it. Not engaged, or with the
camera already up, a right swipe goes to the home screen as always."""
import time

import raylib_nb as rl

from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import PEEK_PATH
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached

PEEK_S = 8.0
NO_PICTURE_S = 1.5  # s without a picture before saying so
SWIPE_MIN_DX = 80  # px to the right, and at least twice as far as up or down
NO_PICTURE = "No side camera picture"


class SidePeek:
  def __init__(self, right_view, left_view, path: str = PEEK_PATH):
    """right_view, left_view: the driving screen's BlindspotIndicators for the right camera and the left (or only) one."""
    self._views = (right_view, left_view)
    self._path = path
    self._from, self._until = 0.0, 0.0  # time.monotonic(), as blindspotd reads it

  def is_open(self) -> bool:
    return time.monotonic() < self._until

  def takes_swipe(self) -> bool:
    """A right swipe is for the camera now: the home screen must not follow the finger."""
    return (ui_state.started and not ui_state.smart_camera_mode and ui_state.status != UIStatus.DISENGAGED and
            not self.is_open())

  def swipe(self, dx: float, dy: float) -> bool:
    """A finger lifted this far from where it landed. True if that opened the camera."""
    if not self.takes_swipe() or dx < SWIPE_MIN_DX or dx < 2 * abs(dy):
      return False
    now = time.monotonic()
    self._set(now, now + PEEK_S)
    return True

  def close(self) -> bool:
    """True if it was open."""
    was_open = self.is_open()
    if was_open:
      self._set(0.0, 0.0)
    return was_open

  def _set(self, start: float, until: float) -> None:
    self._from, self._until = start, until
    try:
      with open(self._path, 'w') as f:
        f.write(f"{until:.3f}")
    except OSError:
      pass

  def render(self, content: rl.Rectangle, signalling: bool) -> None:
    """signalling: a turn signal brings up its own camera view, which takes over."""
    if signalling:
      self.close()
    if not self.is_open():
      return
    if any(view.render_view(content, True, full=True) for view in self._views):
      return
    if time.monotonic() - self._from >= NO_PICTURE_S:
      font, size = gui_app.font(FontWeight.DISPLAY), 30
      m = measure_text_cached(font, NO_PICTURE, size, 0)
      x, y = content.x + (content.width - m.x) / 2, content.y + (content.height - m.y) / 2
      rl.draw_rectangle_rounded(rl.Rectangle(x - 16, y - 8, m.x + 32, m.y + 16), 0.4, 10, rl.Color(0, 0, 0, 220))
      rl.draw_text_ex(font, NO_PICTURE, rl.Vector2(x, y), size, 0, rl.WHITE)
