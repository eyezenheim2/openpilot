"""The comma four's driving screen icons on the comma 3X: its own drawing code (selfdrive/ui/mici/onroad), drawn SCALE
times bigger in the places the 3X's own HUD leaves free.

The four's screen is 536x240 and the 3X's 2160x1080, so each group is drawn into a small "four-sized" box, scaled up,
and placed:
  - the top-right group (temperature, car battery, Wi-Fi/upload, learning ring, the date with "AI", the follow-distance
    car and bars) under the 3X's wheel button, right-aligned like on the four
  - the clock hands at the bottom right (the 3X's driver icon has the bottom left)
  - PRNDL with the fuel gauge at the bottom middle, just above the 3X's steering arc
  - the brake %, the big gear letter, the pothole / bump sign and the brake bar over the whole view, as on the four
  - the blind-spot camera's recording icon under the 3X's speed limit sign
The four's methods for the clock, date, AI label, brake %, PRNDL and gear letter are reused as they are (they only need
_content_rect and a few of the four's fields, set up here); its narrator, voice and swipe bars aren't (the 3X has none).
"""
from contextlib import contextmanager

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.mici.onroad import net_badge
from openpilot.selfdrive.ui.mici.onroad import augmented_road_view as four
from openpilot.selfdrive.ui.mici.onroad.battery_badge import BatteryBadge
from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import BlindspotIndicator
from openpilot.selfdrive.ui.mici.onroad.brake_bar import BrakeBar
from openpilot.selfdrive.ui.mici.onroad.confidence_ball import ConfidenceBall
from openpilot.selfdrive.ui.mici.onroad.learning_bar import LearningRing
from openpilot.selfdrive.ui.mici.onroad.long_indicator import LongIndicator
from openpilot.selfdrive.ui.mici.onroad.net_badge import NetBadge
from openpilot.selfdrive.ui.mici.onroad.pothole_sign import PotholeSign
from openpilot.selfdrive.ui.mici.onroad.temp_badge import TempBadge

SCALE = 2.5  # the four's icons drawn this much bigger
FOUR_HEIGHT = 240.0  # the four's screen height: each box is this tall (in the four's pixels), so its layout holds
TOP_RIGHT = (2110.0, 270.0)  # the top-right group's top right corner, under the 3X's wheel button
TOP_RIGHT_WIDTH = 360.0  # four's px: room for the badges row
CLOCK_LEFT, CLOCK_BOTTOM = 1830.0, 1040.0  # the clock hands' box, bottom right
PRNDL_BOTTOM = 1040.0  # the PRNDL / fuel gauge box's bottom: the gauge ends just above the steering arc
BRAKE_PCT_Y = 400.0  # the brake % centred here, under the 3X's "mph"
BLINDSPOT_ICON = (95.0, 300.0)  # the recording icon, under the speed limit sign


class _NoVoice:
  """The four's voice assistant draws a mic level under the fuel gauge; the 3X has no voice assistant."""
  def draw_mic_meter(self, *args, **kwargs) -> None:
    pass


class FourIcons:
  # the four's own drawing methods (they read self._content_rect and the fields set in __init__)
  _draw_analog_clock_icon = four.AugmentedRoadView._draw_analog_clock_icon
  _date_layout = four.AugmentedRoadView._date_layout
  _draw_day_date = four.AugmentedRoadView._draw_day_date
  _draw_ai_label = four.AugmentedRoadView._draw_ai_label
  _ai_brake_pressure = four.AugmentedRoadView._ai_brake_pressure
  _brake_pressure_color = four.AugmentedRoadView.__dict__['_brake_pressure_color']
  _draw_brake_pressure_percent = four.AugmentedRoadView._draw_brake_pressure_percent
  _gear_block_y = four.AugmentedRoadView.__dict__['_gear_block_y']
  _draw_fuel_gauge = four.AugmentedRoadView._draw_fuel_gauge
  _draw_gear_change_popup = four.AugmentedRoadView._draw_gear_change_popup

  def __init__(self):
    self._content_rect = rl.Rectangle()
    self._clock_icon_size = 100
    self._last_active_gear = None
    self._gear_popup_letter = None
    self._gear_popup_until = 0.0
    self._voice = _NoVoice()
    self._confidence_ball = ConfidenceBall()  # not drawn: its color is the AI label's
    self._temp_badge = TempBadge()
    self._battery_badge = BatteryBadge()
    self._net_badge = NetBadge()
    self._learning_ring = LearningRing()
    self._long_indicator = LongIndicator()
    self._pothole_sign = PotholeSign()
    self._brake_bar = BrakeBar()
    self._blindspot = BlindspotIndicator()

  @contextmanager
  def _box(self, x: float, y: float, w: float, h: float = FOUR_HEIGHT):
    """Draw in a four-sized box whose top left is at (x, y) on the 3X, SCALE times bigger: yields the box in the four's
    pixels (also set as _content_rect, which the four's methods read). The scaling is undone even if a drawing fails."""
    self._content_rect = rl.Rectangle(0, 0, w, h)
    rl.rl_push_matrix()
    try:
      rl.rl_translatef(x, y, 0.0)
      rl.rl_scalef(SCALE, SCALE, 1.0)
      yield self._content_rect
    finally:
      rl.rl_pop_matrix()

  def render(self, content: rl.Rectangle, alert_showing: bool, has_lead: bool, drawing_top_icons: bool = False) -> None:
    sm = ui_state.sm
    self._confidence_ball._update_state()
    whole = rl.Rectangle(0, 0, content.width / SCALE, content.height / SCALE)

    # top-right group, right-aligned under the 3X's wheel button
    with self._box(TOP_RIGHT[0] - TOP_RIGHT_WIDTH * SCALE, TOP_RIGHT[1], TOP_RIGHT_WIDTH) as r:
      self._temp_badge.render(r)
      self._battery_badge.right = self._temp_badge.left
      self._battery_badge.render(r)
      self._net_badge.right = self._battery_badge.left
      self._net_badge.render(r)
      if self._net_badge.left is not None:
        self._learning_ring.render(self._net_badge.left - net_badge.GAP, r.y + net_badge.MARGIN, sm)
      self._draw_day_date()
      self._draw_ai_label()
      self._long_indicator.set_should_draw(not drawing_top_icons)
      self._long_indicator.set_has_lead(has_lead)
      self._long_indicator.render(r)

    # the clock hands, bottom right
    with self._box(CLOCK_LEFT, CLOCK_BOTTOM - FOUR_HEIGHT * SCALE, 200.0):
      self._draw_analog_clock_icon()

    # PRNDL and the fuel gauge, bottom middle
    with self._box(content.x, PRNDL_BOTTOM - FOUR_HEIGHT * SCALE, whole.width):
      self._draw_fuel_gauge()

    # the brake % under the speed; the gear letter, the brake bar and the pothole sign over the whole view
    with self._box(content.x, BRAKE_PCT_Y - 100 * SCALE, whole.width):
      self._draw_brake_pressure_percent()
    with self._box(content.x, content.y, whole.width, whole.height) as r:
      self._draw_gear_change_popup()
      self._brake_bar.render(r, sm)
      self._pothole_sign.hidden = alert_showing
      self._pothole_sign.render(r)
      # the blind-spot camera's recording icon (and its "no video" warning) under the speed limit sign
      self._blindspot.render(rl.Vector2((BLINDSPOT_ICON[0] - content.x) / SCALE, (BLINDSPOT_ICON[1] - content.y) / SCALE), r)
