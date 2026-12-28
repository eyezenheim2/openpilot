"""The car dashboard's four buttons, at the bottom of its speed panel (cluster_ui.py): BLENDFUL, SPEED LOCK, ACCEL BOOST
and LEARN BOOST. A tap turns one on or off while driving (the driving code reads these settings again every few seconds);
its border is green while it's on. Holding a finger on one shows it much bigger beside the panel instead, and changes nothing.

A button that can't do anything right now is dim, and a tap on it only says why:
  - Blendful only runs with a downloaded model
  - the other three need openpilot controlling the gas and brakes
  - Accel Boost is on whatever its setting while Speed Lock and Stop-Line Assist are both off (plain comma behavior, see
    mvl_mode in sunnypilot/selfdrive/controls/lib/longitudinal_planner.py)
  - Learn Boost does nothing while Accel Boost is on
"""
import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

BLENDFUL, SPEED_LOCK, ACCEL_BOOST, LEARN_BOOST = "Blendful", "GasHoldSetSpeed", "CommaAccelBoost", "AccelBoostLearn"
STOP_LINE = "StopLineAssist"  # only read
BUTTONS = ((BLENDFUL, "BLENDFUL"), (SPEED_LOCK, "SPEED LOCK"), (ACCEL_BOOST, "ACCEL BOOST"), (LEARN_BOOST, "LEARN BOOST"))

TOP, HEIGHT, GAP = 780.0, 76.0, 16.0  # px down the panel, each button's height, the gap between them
TOUCH = 7.0  # px around a button that count as on it: under half the gap, so two never overlap
NAME_SIZE, STATE_SIZE = 19, 16
BIG = 3.0  # a held button's size
BIG_BACK = rl.Color(10, 13, 18, 235)  # behind it, over the road

GREEN = rl.Color(47, 208, 138, 255)
GREEN_DIM = rl.Color(47, 208, 138, 150)
GREEN_FILL = rl.Color(20, 70, 48, 215)
EDGE = rl.Color(255, 255, 255, 80)
EDGE_DIM = rl.Color(255, 255, 255, 35)
FILL = rl.Color(255, 255, 255, 12)
NAME_ON = rl.Color(255, 255, 255, 255)
NAME_OFF = rl.Color(255, 255, 255, 190)
NAME_DIM = rl.Color(255, 255, 255, 95)
STATE_OFF = rl.Color(255, 255, 255, 135)

READ_S = 0.5  # how often the settings are read (they can change in the menu or sunnylink)
HOLD_S = 2.0  # a tap's new state shows this long before its setting is read again (it's written in the background)
MESSAGE_S = 2.5


class PanelButtons:
  def __init__(self):
    self.values = {key: False for key in (*(k for k, _ in BUTTONS), STOP_LINE)}
    self._held_until = {key: 0.0 for key in self.values}
    self._next_read = 0.0
    self._message, self._message_until = "", 0.0
    self._failed = False  # set if they ever error: the dashboard goes on without them

  @staticmethod
  def rects(p: rl.Rectangle, pad: float) -> list[rl.Rectangle]:
    """The buttons in panel `p`, two by two."""
    w = (p.width - 2 * pad - GAP) / 2
    return [rl.Rectangle(p.x + pad + i % 2 * (w + GAP), p.y + TOP + i // 2 * (HEIGHT + GAP), w, HEIGHT) for i in range(len(BUTTONS))]

  def state(self, key: str) -> tuple[bool, str, str]:
    """(on, the line under its name, why a tap can't change it or "")."""
    on = self.values[key]
    if key == BLENDFUL:
      if not ui_state.active_runner_tinygrad:
        return False, "NEEDS MODEL", "BLENDFUL NEEDS A DOWNLOADED MODEL"
    elif not ui_state.has_longitudinal_control:
      return False, "NOT AVAILABLE", "NEEDS OPENPILOT ON GAS AND BRAKES"
    elif key == ACCEL_BOOST and self._boost_forced():
      return True, "ALWAYS ON", "TURN SPEED LOCK ON FIRST"
    elif key == LEARN_BOOST and (self.values[ACCEL_BOOST] or self._boost_forced()):
      return False, "NEEDS ACCEL OFF", "TURN SPEED LOCK ON FIRST" if self._boost_forced() else "TURN ACCEL BOOST OFF FIRST"
    return on, "ON" if on else "OFF", ""

  def _boost_forced(self) -> bool:
    return not (self.values[SPEED_LOCK] or self.values[STOP_LINE])

  def _read(self, now: float) -> None:
    if now < self._next_read:
      return
    self._next_read = now + READ_S
    for key in self.values:
      if now >= self._held_until[key]:
        self.values[key] = ui_state.params.get_bool(key)

  def hit(self, x: float, y: float, p: rl.Rectangle, pad: float) -> str | None:
    """The setting of the button at x, y."""
    if not self._failed:
      for (key, _), r in zip(BUTTONS, self.rects(p, pad), strict=True):
        if r.x - TOUCH <= x <= r.x + r.width + TOUCH and r.y - TOUCH <= y <= r.y + r.height + TOUCH:
          return key
    return None

  def tap(self, now: float, x: float, y: float, p: rl.Rectangle, pad: float) -> bool:
    """A tap on a button switches its setting. True if the tap was on one."""
    key = self.hit(x, y, p, pad)
    if key is None:
      return False
    why = self.state(key)[2]
    if why:
      self._message, self._message_until = why, now + MESSAGE_S
    else:
      self.values[key] = not self.values[key]
      self._held_until[key] = now + HOLD_S
      self._message_until = 0.0
      ui_state.params.put_bool(key, self.values[key])
    return True

  def draw_big(self, key: str, p: rl.Rectangle, pad: float, bottom: float) -> None:
    """The held button, BIG times its size, right of the panel (clear of the finger) and down to `bottom`."""
    r = self.rects(p, pad)[0]
    w, h = r.width * BIG, r.height * BIG
    draw_button(rl.Rectangle(p.x + p.width + 30, bottom - h, w, h), dict(BUTTONS)[key], *self.state(key), scale=BIG)

  def message(self, now: float) -> str:
    return self._message if now < self._message_until else ""

  def render(self, now: float, p: rl.Rectangle, pad: float) -> None:
    if self._failed:
      return
    try:
      self._read(now)
      for (key, name), r in zip(BUTTONS, self.rects(p, pad), strict=True):
        draw_button(r, name, *self.state(key))
    except Exception:
      cloudlog.exception("the dashboard's buttons failed, it goes on without them")
      self._failed = True


def draw_button(r: rl.Rectangle, name: str, on: bool, state: str, why: str, scale: float = 1.0, big: bool | None = None) -> None:
  """One button; `big` (unless given, a `scale` over 1) is a held one over the road: on a dark back, and easy to read even
  while it's dim."""
  dim = bool(why)
  if big is None:
    big = scale > 1
  if big:
    rl.draw_rectangle_rounded(r, 0.4, 12, BIG_BACK)
  rl.draw_rectangle_rounded(r, 0.4, 12, GREEN_FILL if on else FILL)
  edge = (GREEN_DIM if dim else GREEN) if on else (EDGE_DIM if dim else EDGE)
  rl.draw_rectangle_rounded_lines_ex(r, 0.4, 12, (4 if on else 2) * (2 if big else 1), edge)
  name_dim, state_off = (NAME_OFF, NAME_OFF) if big else (NAME_DIM, STATE_OFF)
  for text, weight, size, y, color in ((name, FontWeight.BOLD, NAME_SIZE, 12, NAME_ON if on else name_dim if dim else NAME_OFF),
                                       (state, FontWeight.SEMI_BOLD, STATE_SIZE, 43, GREEN if on else name_dim if dim else state_off)):
    font = gui_app.font(weight)
    size = int(size * scale)
    w = measure_text_cached(font, text, size).x
    rl.draw_text_ex(font, text, rl.Vector2(r.x + (r.width - w) / 2, r.y + y * scale), size, 0, color)
