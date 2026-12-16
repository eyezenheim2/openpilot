"""A purple border round the driving view (normal, gta and top view) while a speed lock is on (selfdrive/car/speed_lock.py), SpeedLockBorder:
  - locked, keeping your speed: purple
  - locked, a car close ahead holding you under the locked speed: dimmer purple (you'll follow it back up)
  - the lock ended: it fades out (the caption and the narrator say why)
A soft glowing edge just inside the view's rounded corners. Only while engaged, and hidden under openpilot's alerts.
It can never take the screen down: any error turns the border off (logged once) and the drive goes on (the Dec 13 drive:
a wrong field name crashed the whole UI the moment a lock started, and openpilot disengaged)."""
import time

import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.car import speed_lock
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus

PURPLE = (170, 80, 255)
ROUNDNESS = 0.2 * 1.02  # the stock view's rounded corners (its black "fake rounded border")
SEGMENTS = 16
GLOW = ((0, 7, 1.0), (7, 13, 0.45), (13, 22, 0.18))  # bands in from the edge (px, px, brightness): a solid line and its glow
FADE_IN_S = 0.3
FADE_OUT_S = 0.6
WATCH_S = 0.2  # s between looks at the lock (files in /dev/shm)
PARAM_S = 2.0  # s between looks at the setting


class SpeedLockBorder:
  def __init__(self, roundness: float = ROUNDNESS):
    self._roundness = roundness  # the view's rounded corners (the comma 3X's driving view: 0.12)
    self._watch = speed_lock.HoldWatch()
    self._kph: float | None = None
    self._next_watch = 0.0
    self._on = True
    self._next_param = 0.0
    self._alpha = 0.0
    self._last = time.monotonic()
    self._broken = False  # an error turned it off

  def _update(self, now: float, hidden: bool) -> float:
    if now >= self._next_param:
      self._next_param = now + PARAM_S
      try:
        self._on = ui_state.params.get_bool(speed_lock.BORDER_PARAM)
      except Exception:
        self._on = True
    if now >= self._next_watch:
      self._next_watch = now + WATCH_S
      self._kph, _ = self._watch.update()
    target = 0.0
    if self._on and not hidden and ui_state.status != UIStatus.DISENGAGED and self._kph is not None:
      sm = ui_state.sm
      lead = sm['radarState'].leadOne
      target = speed_lock.border_level(self._kph, sm['carState'].vEgo, bool(lead.present), lead.dRel)
    dt, self._last = min(now - self._last, 0.1), now
    step = dt / (FADE_IN_S if target > self._alpha else FADE_OUT_S)
    self._alpha = min(self._alpha + step, target) if target > self._alpha else max(self._alpha - step, target)
    return self._alpha

  def render(self, rect: rl.Rectangle, hidden: bool = False) -> None:
    """hidden: an alert is showing (its colors win). Never raises: an error turns the border off."""
    if self._broken:
      return
    try:
      self._render(rect, hidden)
    except Exception:
      self._broken = True
      cloudlog.exception("speed lock border: turned off after an error")

  def _render(self, rect: rl.Rectangle, hidden: bool) -> None:
    alpha = self._update(time.monotonic(), hidden)
    if alpha <= 0.01:
      return
    w, h = rect.width, rect.height
    radius = self._roundness * min(w, h) / 2
    for d0, d1, k in GLOW:
      # raylib draws a rounded outline outside its rectangle: an inner rectangle d1 in, with the corners' radius less
      # d1, and a line d1 - d0 thick fills the band d0..d1 in from the edge, following the rounded corners
      inner = rl.Rectangle(rect.x + d1, rect.y + d1, w - 2 * d1, h - 2 * d1)
      r = max(radius - d1, 0.0)
      color = rl.Color(*PURPLE, round(255 * alpha * k))
      rl.draw_rectangle_rounded_lines_ex(inner, 2 * r / min(inner.width, inner.height), SEGMENTS, d1 - d0, color)
