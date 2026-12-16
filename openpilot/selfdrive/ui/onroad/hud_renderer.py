import time
import raylib_nb as rl
from dataclasses import dataclass
from openpilot.common.swaglog import cloudlog
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.onroad.exp_button import ExpButton
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget

# Constants
SET_SPEED_NA = 255
KM_TO_MILE = 0.621371
CRUISE_DISABLED_CHAR = '–'


@dataclass(frozen=True)
class UIConfig:
  header_height: int = 300
  border_size: int = 30
  button_size: int = 192
  wheel_icon_size: int = 144
  set_speed_width_metric: int = 200
  set_speed_width_imperial: int = 172
  set_speed_height: int = 204


@dataclass(frozen=True)
class FontSizes:
  current_speed: int = 176
  speed_unit: int = 66
  max_speed: int = 40
  set_speed: int = 90


@dataclass(frozen=True)
class Colors:
  WHITE = rl.WHITE
  DISENGAGED = rl.Color(145, 155, 149, 255)
  OVERRIDE = rl.Color(145, 155, 149, 255)  # Added
  ENGAGED = rl.Color(128, 216, 166, 255)
  GREY = rl.Color(166, 166, 166, 255)
  DARK_GREY = rl.Color(114, 114, 114, 255)
  BLACK_TRANSLUCENT = rl.Color(0, 0, 0, 166)
  WHITE_TRANSLUCENT = rl.Color(255, 255, 255, 200)
  BORDER_TRANSLUCENT = rl.Color(255, 255, 255, 75)
  HEADER_GRADIENT_START = rl.Color(0, 0, 0, 114)
  HEADER_GRADIENT_END = rl.BLANK


UI_CONFIG = UIConfig()
FONT_SIZES = FontSizes()
COLORS = Colors()

# the speed at the top left, as on the comma four: its big display-font digits (the four's 112 px, drawn 2.5x bigger
# like the four's other icons on the 3X), no MAX box and no unit
FOUR_SPEED_SIZE = 280
FOUR_SPEED_POS = (60, 6)  # from the content rect's top left
FOUR_SPEED_SLOT = "88"  # the speed limit sign sits right of this much room, so it doesn't move as the speed changes


def four_speed_slot_right(rect: rl.Rectangle) -> float:
  """x just right of the speed's room at the top left (where the speed limit sign goes)."""
  slot = measure_text_cached(gui_app.font(FontWeight.DISPLAY), FOUR_SPEED_SLOT, FOUR_SPEED_SIZE, 0)
  return rect.x + FOUR_SPEED_POS[0] + slot.x


LOCK_PURPLE = (190, 120, 255)  # the speed lock's tint: the border's purple, a little lighter so the digits read
LOCK_GAP = 22.0  # px between the speed's digits and the padlock
LOCK_W, LOCK_TOP, LOCK_BOTTOM = 62.0, 95.0, 205.0  # px: the padlock's width, and where its shackle and body run
MAX_GAP, MAX_LABEL_SIZE, MAX_SPEED_SIZE = 16.0, 34, 74  # px: "MAX" over the locked speed, just right of the padlock
_lock_state = None  # the speed lock's on/off and fade, from the comma four's border code (nothing drawn by it)
_lock_broken = False


def speed_lock_level() -> float:
  """0..1: how much the speed lock shows (fading in and out, dimmer behind a close car), the same as the four's purple
  border's; on with the SpeedLockBorder setting. It never raises: an error turns it off."""
  global _lock_state, _lock_broken
  if _lock_broken:
    return 0.0
  try:
    if _lock_state is None:
      from openpilot.selfdrive.ui.mici.onroad.speed_lock_border import SpeedLockBorder
      _lock_state = SpeedLockBorder()
    return float(_lock_state._update(time.monotonic(), False))
  except Exception:
    _lock_broken = True
    cloudlog.exception("speed lock tint: turned off after an error")
    return 0.0


def speed_lock_speed() -> int | None:
  """The speed the lock holds, in the screen's units: the speed lock's own (kph), else the cruise set speed."""
  kph = getattr(_lock_state, "_kph", None)
  if kph is None:
    cruise = float(ui_state.sm['carState'].vCruiseCluster)
    kph = cruise if 0 < cruise < 255 else None
  if kph is None:
    return None
  return round(kph if ui_state.is_metric else kph * CV.KPH_TO_MPH)


def _draw_padlock(x: float, y0: float, color: rl.Color, shadow: rl.Color) -> None:
  """A padlock from shapes (sharp at any size): a rounded body with a keyhole under a shackle, its left edge at x."""
  for dx, c in ((4, shadow), (0, color)):
    body = rl.Rectangle(x + dx, y0 + LOCK_TOP + 45 + dx, LOCK_W, LOCK_BOTTOM - LOCK_TOP - 45)
    centre = rl.Vector2(x + dx + LOCK_W / 2, y0 + LOCK_TOP + 30 + dx)
    rl.draw_ring(centre, LOCK_W * 0.27, LOCK_W * 0.27 + 9, 180, 360, 24, c)  # the shackle's arch
    for sx in (LOCK_W * 0.23 - 0.5, LOCK_W * 0.77 - 8.5):  # and its legs down into the body
      rl.draw_rectangle_rec(rl.Rectangle(x + dx + sx, y0 + LOCK_TOP + 30 + dx, 9, 18), c)
    rl.draw_rectangle_rounded(body, 0.3, 8, c)
  hole = rl.Vector2(x + LOCK_W / 2, y0 + LOCK_TOP + 45 + (LOCK_BOTTOM - LOCK_TOP - 45) * 0.42)
  rl.draw_circle_v(hole, 7, rl.Color(25, 10, 45, 255))
  rl.draw_rectangle_rec(rl.Rectangle(hole.x - 3, hole.y, 6, 22), rl.Color(25, 10, 45, 255))


def draw_four_speed(rect: rl.Rectangle, speed: float) -> None:
  """The current speed at the top left in the comma four's style, with a soft shadow so it reads on a bright road.
  While a speed lock is on the digits turn purple and a padlock shows just right of them (instead of a purple border)."""
  font = gui_app.font(FontWeight.DISPLAY)
  text = str(round(speed))
  pos = rl.Vector2(rect.x + FOUR_SPEED_POS[0], rect.y + FOUR_SPEED_POS[1])
  k = speed_lock_level()
  color = rl.Color(round(255 + (LOCK_PURPLE[0] - 255) * k), round(255 + (LOCK_PURPLE[1] - 255) * k),
                   round(255 + (LOCK_PURPLE[2] - 255) * k), 255)
  rl.draw_text_ex(font, text, rl.Vector2(pos.x + 5, pos.y + 5), FOUR_SPEED_SIZE, 0, rl.Color(0, 0, 0, 140))
  rl.draw_text_ex(font, text, pos, FOUR_SPEED_SIZE, 0, color)
  if k > 0.02:
    x = pos.x + measure_text_cached(font, text, FOUR_SPEED_SIZE, 0).x + LOCK_GAP
    purple, shadow = rl.Color(*LOCK_PURPLE, round(255 * k)), rl.Color(0, 0, 0, round(140 * k))
    _draw_padlock(x, rect.y, purple, shadow)
    # "MAX" over the speed it's locked at, just right of the padlock
    if (locked := speed_lock_speed()) is not None:
      mx = x + LOCK_W + MAX_GAP
      label = measure_text_cached(font, "MAX", MAX_LABEL_SIZE, 0)
      number = measure_text_cached(font, str(locked), MAX_SPEED_SIZE, 0)
      top = LOCK_TOP - 4
      for dx, c in ((3, shadow), (0, None)):
        rl.draw_text_ex(font, "MAX", rl.Vector2(mx + dx + (number.x - label.x) / 2 if number.x > label.x else mx + dx, rect.y + top + dx),
                        MAX_LABEL_SIZE, 0, c or rl.Color(220, 200, 255, round(255 * k)))
        rl.draw_text_ex(font, str(locked), rl.Vector2(mx + dx + max(0.0, (label.x - number.x) / 2), rect.y + top + label.y - 6 + dx),
                        MAX_SPEED_SIZE, 0, c or purple)


class HudRenderer(Widget):
  def __init__(self):
    super().__init__()
    """Initialize the HUD renderer."""
    self.is_cruise_set: bool = False
    self.is_cruise_available: bool = True
    self.set_speed: float = SET_SPEED_NA
    self.speed: float = 0.0
    self.v_ego_cluster_seen: bool = False

    self._font_semi_bold: rl.Font = gui_app.font(FontWeight.SEMI_BOLD)
    self._font_bold: rl.Font = gui_app.font(FontWeight.BOLD)
    self._font_medium: rl.Font = gui_app.font(FontWeight.MEDIUM)

    self._exp_button: ExpButton = ExpButton(UI_CONFIG.button_size, UI_CONFIG.wheel_icon_size)

  def _update_state(self) -> None:
    """Update HUD state based on car state and controls state."""
    sm = ui_state.sm
    if not ui_state.received_since_started("carState"):
      self.is_cruise_set = False
      self.set_speed = SET_SPEED_NA
      self.speed = 0.0
      return

    car_state = sm['carState']

    self.set_speed = car_state.vCruiseCluster
    self.is_cruise_set = 0 < self.set_speed < SET_SPEED_NA
    self.is_cruise_available = self.set_speed != -1

    if self.is_cruise_set and not ui_state.is_metric:
      self.set_speed *= KM_TO_MILE

    v_ego_cluster = car_state.vEgoCluster
    self.v_ego_cluster_seen = self.v_ego_cluster_seen or v_ego_cluster != 0.0
    v_ego = v_ego_cluster if self.v_ego_cluster_seen else car_state.vEgo
    speed_conversion = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
    self.speed = max(0.0, v_ego * speed_conversion)

  def _render(self, rect: rl.Rectangle) -> None:
    """Render HUD elements to the screen."""
    # Draw the header background
    rl.draw_rectangle_gradient_v(
      int(rect.x),
      int(rect.y),
      int(rect.width),
      UI_CONFIG.header_height,
      COLORS.HEADER_GRADIENT_START,
      COLORS.HEADER_GRADIENT_END,
    )

    # no MAX (set speed) box: the speed has its place at the top left, as on the comma four
    self._draw_current_speed(rect)

    # no experimental mode (wheel) button: the comma four's driver monitoring icon has its place at the top right
    # (augmented_road_view._draw_driver_state). Experimental mode stays in the settings.

  def user_interacting(self) -> bool:
    return self._exp_button.is_pressed

  def _draw_set_speed(self, rect: rl.Rectangle) -> None:
    """Draw the MAX speed indicator box."""
    set_speed_width = UI_CONFIG.set_speed_width_metric if ui_state.is_metric else UI_CONFIG.set_speed_width_imperial
    x = rect.x + 60 + (UI_CONFIG.set_speed_width_imperial - set_speed_width) // 2
    y = rect.y + 45

    set_speed_rect = rl.Rectangle(x, y, set_speed_width, UI_CONFIG.set_speed_height)
    rl.draw_rectangle_rounded(set_speed_rect, 0.35, 10, COLORS.BLACK_TRANSLUCENT)
    rl.draw_rectangle_rounded_lines_ex(set_speed_rect, 0.35, 10, 6, COLORS.BORDER_TRANSLUCENT)

    max_color = COLORS.GREY
    set_speed_color = COLORS.DARK_GREY
    if self.is_cruise_set:
      set_speed_color = COLORS.WHITE
      if ui_state.status == UIStatus.ENGAGED:
        max_color = COLORS.ENGAGED
      elif ui_state.status == UIStatus.DISENGAGED:
        max_color = COLORS.DISENGAGED
      elif ui_state.status == UIStatus.OVERRIDE:
        max_color = COLORS.OVERRIDE

    max_text = tr("MAX")
    max_text_width = measure_text_cached(self._font_semi_bold, max_text, FONT_SIZES.max_speed).x
    rl.draw_text_ex(
      self._font_semi_bold,
      max_text,
      rl.Vector2(x + (set_speed_width - max_text_width) / 2, y + 27),
      FONT_SIZES.max_speed,
      0,
      max_color,
    )

    set_speed_text = CRUISE_DISABLED_CHAR if not self.is_cruise_set else str(round(self.set_speed))
    speed_text_width = measure_text_cached(self._font_bold, set_speed_text, FONT_SIZES.set_speed).x
    rl.draw_text_ex(
      self._font_bold,
      set_speed_text,
      rl.Vector2(x + (set_speed_width - speed_text_width) / 2, y + 77),
      FONT_SIZES.set_speed,
      0,
      set_speed_color,
    )

  def _draw_current_speed(self, rect: rl.Rectangle) -> None:
    """Draw the current vehicle speed at the top left, as on the comma four."""
    draw_four_speed(rect, self.speed)
