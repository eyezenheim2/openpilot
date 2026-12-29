"""The car dashboard's four buttons, at the bottom of its speed panel (cluster_ui.py): BLENDFUL, SPEED LOCK, ACCEL BOOST
and LEARN BOOST. A tap turns one on or off while driving (the driving code reads these settings again every few seconds);
its border is green while it's on. Holding a finger on one shows it much bigger beside the panel instead, and changes nothing.

Under Blendful and Speed Lock is CAM OFFSET: a tap on its - or + moves the camera offset 1 cm, as the tap bar does (tap_bar.py).

A button that can't do anything right now is dim, and a tap on it only says why:
  - Blendful and the camera offset only work with a downloaded model
  - the other three need openpilot controlling the gas and brakes
  - Accel Boost is on whatever its setting while Speed Lock and Stop-Line Assist are both off (plain comma behavior, see
    mvl_mode in sunnypilot/selfdrive/controls/lib/longitudinal_planner.py)
  - Learn Boost does nothing while Accel Boost is on
"""
import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.onroad.tap_bar import OFFSET_RANGE, step_offset
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

BLENDFUL, SPEED_LOCK, ACCEL_BOOST, LEARN_BOOST = "Blendful", "GasHoldSetSpeed", "CommaAccelBoost", "AccelBoostLearn"
STOP_LINE = "StopLineAssist"  # only read
OFFSET, OFFSET_NAME = "CameraOffset", "CAM OFFSET"
BUTTONS = ((BLENDFUL, "BLENDFUL"), (SPEED_LOCK, "SPEED LOCK"), (ACCEL_BOOST, "ACCEL BOOST"), (LEARN_BOOST, "LEARN BOOST"))

TOP, HEIGHT, GAP = 754.0, 60.0, 12.0  # px down the panel, each button's height, the gap between them
TOUCH = 5.0  # px around a button that count as on it: under half the gap, so two never overlap
NAME_SIZE, STATE_SIZE = 19, 16
BASE_H = 76.0  # the height the text is laid out for at scale 1, centered in what there is
SIGN_W = 0.27  # of the camera offset's width: its - and its +
BIG = 3.0  # a held button's size
BIG_BACK = rl.Color(10, 13, 18, 235)  # behind it, over the road

GREEN = rl.Color(47, 208, 138, 255)
GREEN_DIM = rl.Color(47, 208, 138, 150)
GREEN_FILL = rl.Color(20, 70, 48, 215)
EDGE = rl.Color(255, 255, 255, 80)
EDGE_DIM = rl.Color(255, 255, 255, 35)
FILL = rl.Color(255, 255, 255, 12)
SIGN_FILL = rl.Color(255, 255, 255, 34)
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
    self.offset = 0.0  # m
    self._offset_held_until = 0.0
    self._new_offset: float | None = None
    self._next_read = 0.0
    self._message, self._message_until = "", 0.0
    self._failed = False  # set if they ever error: the dashboard goes on without them

  @staticmethod
  def rects(p: rl.Rectangle, pad: float) -> list[rl.Rectangle]:
    """The buttons in panel `p`: two, the camera offset (offset_rect()), and two more."""
    w = (p.width - 2 * pad - GAP) / 2
    return [rl.Rectangle(p.x + pad + i % 2 * (w + GAP), p.y + TOP + i // 2 * 2 * (HEIGHT + GAP), w, HEIGHT) for i in range(len(BUTTONS))]

  @staticmethod
  def offset_rect(p: rl.Rectangle, pad: float) -> rl.Rectangle:
    return rl.Rectangle(p.x + pad, p.y + TOP + HEIGHT + GAP, p.width - 2 * pad, HEIGHT)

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

  @staticmethod
  def offset_why() -> str:
    """Why the camera offset does nothing now, or ""."""
    return "" if ui_state.active_runner_tinygrad else "CAMERA OFFSET NEEDS A DOWNLOADED MODEL"

  def take_offset(self) -> float | None:
    """The camera offset a tap just set, once."""
    new, self._new_offset = self._new_offset, None
    return new

  def _tap_offset(self, now: float, x: float, r: rl.Rectangle) -> None:
    if x < r.x + r.width * SIGN_W:
      up = False
    elif x > r.x + r.width * (1 - SIGN_W):
      up = True
    else:  # on the number
      return
    why = self.offset_why()
    new = step_offset(self.offset, up)
    if not why and new == round(self.offset, 2):
      why = f"{new:+.2f} m IS THE LIMIT"
    if why:
      self._message, self._message_until = why, now + MESSAGE_S
      return
    self.offset = self._new_offset = new
    self._offset_held_until = now + HOLD_S
    self._message_until = 0.0
    ui_state.params.put(OFFSET, new)

  def _boost_forced(self) -> bool:
    return not (self.values[SPEED_LOCK] or self.values[STOP_LINE])

  def _read(self, now: float) -> None:
    if now < self._next_read:
      return
    self._next_read = now + READ_S
    for key in self.values:
      if now >= self._held_until[key]:
        self.values[key] = ui_state.params.get_bool(key)
    if now >= self._offset_held_until:
      self.offset = float(ui_state.params.get(OFFSET, return_default=True) or 0.0)

  def hit(self, x: float, y: float, p: rl.Rectangle, pad: float) -> str | None:
    """The setting of the button at x, y."""
    if not self._failed:
      for key, r in zip((*(k for k, _ in BUTTONS), OFFSET), (*self.rects(p, pad), self.offset_rect(p, pad)), strict=True):
        if r.x - TOUCH <= x <= r.x + r.width + TOUCH and r.y - TOUCH <= y <= r.y + r.height + TOUCH:
          return key
    return None

  def tap(self, now: float, x: float, y: float, p: rl.Rectangle, pad: float) -> bool:
    """A tap on a button switches its setting, one on the camera offset's - or + moves it 1 cm. True if the tap was on one."""
    key = self.hit(x, y, p, pad)
    if key is None:
      return False
    if key == OFFSET:
      self._tap_offset(now, x, self.offset_rect(p, pad))
      return True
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
    w, h = r.width * BIG, BASE_H * BIG
    self.draw_one(rl.Rectangle(p.x + p.width + 30, bottom - h, w, h), key, BIG)

  def draw_one(self, r: rl.Rectangle, key: str, scale: float, big: bool | None = None) -> None:
    if key == OFFSET:
      draw_offset(r, self.offset, bool(self.offset_why()), scale, big)
    else:
      draw_button(r, dict(BUTTONS)[key], *self.state(key), scale=scale, big=big)

  def message(self, now: float) -> str:
    return self._message if now < self._message_until else ""

  def render(self, now: float, p: rl.Rectangle, pad: float) -> None:
    if self._failed:
      return
    try:
      self._read(now)
      for (key, _), r in zip(BUTTONS, self.rects(p, pad), strict=True):
        self.draw_one(r, key, 1.0)
      self.draw_one(self.offset_rect(p, pad), OFFSET, 1.0)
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
  top = r.y + (r.height - BASE_H * scale) / 2
  for text, weight, size, y, color in ((name, FontWeight.BOLD, NAME_SIZE, 12, NAME_ON if on else name_dim if dim else NAME_OFF),
                                       (state, FontWeight.SEMI_BOLD, STATE_SIZE, 43, GREEN if on else name_dim if dim else state_off)):
    font = gui_app.font(weight)
    size = int(size * scale)
    w = measure_text_cached(font, text, size).x
    rl.draw_text_ex(font, text, rl.Vector2(r.x + (r.width - w) / 2, top + y * scale), size, 0, color)


def draw_offset(r: rl.Rectangle, value: float, dim: bool, scale: float = 1.0, big: bool | None = None) -> None:
  """The camera offset between its - and +. Held (`big`, see draw_button()) it also says which way they move the car."""
  if big is None:
    big = scale > 1
  if big:
    rl.draw_rectangle_rounded(r, 0.4, 12, BIG_BACK)
  rl.draw_rectangle_rounded(r, 0.4, 12, FILL)
  rl.draw_rectangle_rounded_lines_ex(r, 0.4, 12, 2 * (2 if big else 1), EDGE_DIM if dim else EDGE)
  sign_w, cy = r.width * SIGN_W, r.y + r.height / 2
  arm, thick, pad = 13 * scale, 5 * scale, 5 * min(scale, 1.6)
  for up in (False, True):
    box = rl.Rectangle(r.x + r.width - sign_w + pad if up else r.x + pad, r.y + pad, sign_w - 2 * pad, r.height - 2 * pad)
    end = dim or (value >= OFFSET_RANGE - 1e-6 if up else value <= -OFFSET_RANGE + 1e-6)
    rl.draw_rectangle_rounded(box, 0.4, 12, FILL if end else SIGN_FILL)
    color, cx = NAME_DIM if end else NAME_ON, box.x + box.width / 2
    rl.draw_rectangle_rec(rl.Rectangle(cx - arm, cy - thick / 2, 2 * arm, thick), color)
    if up:
      rl.draw_rectangle_rec(rl.Rectangle(cx - thick / 2, cy - arm, thick, 2 * arm), color)
  if big:
    lines = ((OFFSET_NAME, FontWeight.BOLD, 13, 8, NAME_OFF), (f"{value:+.2f} m", FontWeight.BOLD, 21, 24, NAME_ON),
             ("NEEDS MODEL" if dim else "+ LEFT   - RIGHT", FontWeight.SEMI_BOLD, 11, 53, NAME_OFF))
  else:
    lines = ((OFFSET_NAME, FontWeight.BOLD, 17, 10, NAME_DIM if dim else NAME_OFF),
             ("NEEDS MODEL" if dim else f"{value:+.2f} m", FontWeight.BOLD, 16 if dim else 24, 41 if dim else 34, NAME_DIM if dim else NAME_ON))
  top, room = r.y + (r.height - BASE_H * scale) / 2, r.width - 2 * sign_w - 4 * scale
  for text, weight, size, y, color in lines:
    font = gui_app.font(weight)
    size = int(size * scale)
    while size > 10 and measure_text_cached(font, text, size).x > room:
      size -= 1
    w = measure_text_cached(font, text, size).x
    rl.draw_text_ex(font, text, rl.Vector2(r.x + (r.width - w) / 2, top + y * scale), size, 0, color)
