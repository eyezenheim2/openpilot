"""Two borders round the stock driving view (selfdrive/car/speed_lock.py), SpeedLockBorder:
  - the outside one, the speed lock (SpeedLockBorder setting): purple while a lock is on, dimmer purple while a car close
    ahead holds you under the locked speed (you'll follow it back up), fading out when the lock ends (the caption and the
    narrator say why); black with no lock (so the inside one never moves). Only while engaged, hidden under alerts.
  - the inside one, openpilot's state, always: the stock colors (selfdrive/ui/onroad/augmented_road_view.py BORDER_COLORS,
    kept here so this file stays light):
    green engaged, gray while overriding with the gas, dark blue disengaged (sunnypilot's lateral/long-only colors too).
It can never take the screen down: any error turns the borders off (logged once) and the drive goes on (the Dec 13
drive: a wrong field name crashed the whole UI the moment a lock started, and openpilot disengaged)."""
import time

import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.car import speed_lock
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus

PURPLE = (170, 80, 255)
ROUNDNESS = 0.2 * 1.02  # the stock view's rounded corners (its black "fake rounded border")
SEGMENTS = 16
OUTER = (0, 7)  # px in from the edge: the speed lock (purple, black without one)
INNER = (9, 16)  # ... openpilot's state (engaged, overriding, disengaged); black between the two
FADE_IN_S = 0.3
FADE_OUT_S = 0.6
WATCH_S = 0.2  # s between looks at the lock (files in /dev/shm)
PARAM_S = 2.0  # s between looks at the setting
STATE_COLORS = {  # UIStatus name: the stock border's color
  'DISENGAGED': (0x12, 0x28, 0x39),  # dark blue
  'OVERRIDE': (0x89, 0x92, 0x8D),  # gray: the driver's gas
  'ENGAGED': (0x16, 0x7F, 0x40),  # green
  'LAT_ONLY': (0x00, 0xC8, 0xC8),  # cyan: steering only (sunnypilot)
  'LONG_ONLY': (0x96, 0x1C, 0xA8),  # purple: gas and brake only (sunnypilot)
}


def state_color(status) -> tuple:
  for name, color in STATE_COLORS.items():
    if getattr(UIStatus, name, None) == status:
      return color
  return STATE_COLORS['DISENGAGED']


def _band(rect: rl.Rectangle, radius: float, d0: float, d1: float, color: rl.Color) -> None:
  """Fill the band d0..d1 px in from rect's edge, following its rounded corners. raylib draws a rounded outline outside
  its rectangle: an inner rectangle d1 in, with the corners' radius less d1, and a line d1 - d0 thick."""
  inner = rl.Rectangle(rect.x + d1, rect.y + d1, rect.width - 2 * d1, rect.height - 2 * d1)
  r = max(radius - d1, 0.0)
  rl.draw_rectangle_rounded_lines_ex(inner, 2 * r / min(inner.width, inner.height), SEGMENTS, d1 - d0, color)


class SpeedLockBorder:
  def __init__(self):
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
    """hidden: an alert is showing (the speed lock's border hides; the state's stays). Never raises: an error turns
    the borders off."""
    if self._broken:
      return
    try:
      self._render(rect, hidden)
    except Exception:
      self._broken = True
      cloudlog.exception("speed lock border: turned off after an error")

  def _render(self, rect: rl.Rectangle, hidden: bool) -> None:
    alpha = self._update(time.monotonic(), hidden)
    radius = ROUNDNESS * min(rect.width, rect.height) / 2
    _band(rect, radius, OUTER[0], INNER[0], rl.BLACK)  # the outside ring and the gap: black under the purple
    if alpha > 0.01:
      _band(rect, radius, OUTER[0], OUTER[1], rl.Color(*PURPLE, round(255 * alpha)))
    _band(rect, radius, INNER[0], INNER[1], rl.Color(*state_color(ui_state.status), 255))
