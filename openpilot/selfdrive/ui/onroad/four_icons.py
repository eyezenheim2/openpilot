"""The comma four's driving screen icons on the comma 3X: its own drawing code (selfdrive/ui/mici/onroad), drawn SCALE
times bigger in the places the 3X's own HUD leaves free.

The four's screen is 536x240 and the 3X's 2160x1080, so each group is drawn into a small "four-sized" box, scaled up,
and placed:
  - the top-right group along the top, right-aligned just left of the 3X's driver monitoring icon: one row of the
    learning ring, Wi-Fi/upload, the car battery and the temperature, like on the four
  - the follow-distance car and its three bars just below the driver monitoring icon, at the top right
  - under the speed at the top left, centred under its digits: the day and date ("16 WED", without the four's "AI"
    label), the time ("3:42 PM") under them, then the clock hands under that
  - PRNDL with the fuel gauge at the bottom middle, just above the 3X's steering arc
  - the big gear letter, the pothole / bump sign and the brake bar over the whole view, as on the four, with the brake %
    riding on the brake bar at its red marker (the bar's own value, so the number and the fill always agree)
  - the blind-spot camera's recording icon (with its camera letters and "SD" card tag) just right of the speed
  - the side camera full screen while signalling (BlindspotCamView) and the rear camera after the high-beam stalk, as on
    the four, but drawn first (render_views), under the speed and all the icons, which stay on top of the picture
  - the four's pop-ups over the whole view: "Saving video" after parking and the drive narrator, its
    caption pop-ups ("Lead car slowing · I'm slowing down") with its spoken lines, which wait under openpilot's alerts
The four's methods for the clock, PRNDL and gear letter are reused as they are (they only need
_content_rect and a few of the four's fields, set up here). Its voice assistant and swipe bars aren't (the 3X has none).
"""
from contextlib import contextmanager

import raylib_nb as rl

from zoneinfo import ZoneInfo

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.gps_clock import gps_clock
from openpilot.selfdrive.ui.onroad.hud_renderer import FOUR_SPEED_POS, four_speed_slot_right
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.selfdrive.ui.mici.onroad import net_badge
from openpilot.selfdrive.ui.mici.onroad import augmented_road_view as four
from openpilot.selfdrive.ui.mici.onroad.battery_badge import BatteryBadge
from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import BlindspotIndicator, REAR_PREVIEW_PATH, RIGHT_PREVIEW_PATH
from openpilot.selfdrive.ui.mici.onroad import brake_bar
from openpilot.selfdrive.ui.mici.onroad.brake_bar import BrakeBar
from openpilot.selfdrive.ui.mici.onroad.learning_bar import LearningRing
from openpilot.selfdrive.ui.mici.onroad.long_indicator import LongIndicator
from openpilot.selfdrive.ui.mici.onroad.net_badge import NetBadge
from openpilot.selfdrive.ui.mici.onroad.pothole_sign import PotholeSign
from openpilot.selfdrive.ui.mici.onroad.temp_badge import TempBadge

SCALE = 2.5  # the four's icons drawn this much bigger
FOUR_HEIGHT = 240.0  # the four's screen height: each box is this tall (in the four's pixels), so its layout holds
TOP_RIGHT = (1890.0, 10.0)  # the top-right group's top right corner: at the top, just left of the driver monitoring icon
TOP_RIGHT_WIDTH = 560.0  # four's px: room for the row of icons with the date
DATE_SIZE = 34  # four's px: the day's number under the clock (the four's is up to 88, in its right column)
DATE_GAP = 6.0  # four's px between the date, the time under it and the clock's hands under that
TIME_SIZE = 30  # four's px: the time's digits ("PM" a bit smaller, like the weekday)
CLOCK_SIZE = 130  # the four's clock icon size (its own is 100): a bit bigger on the 3X
DIGITS_BOTTOM = 305.0  # px down to just under the speed's digits: the date's top
REC_ICON_GAP, REC_ICON_Y = 30.0, 70.0  # the recording icon: this far right of the speed's digits, this far down
TZ = ZoneInfo("America/Los_Angeles")
# the driver monitoring icon (augmented_road_view.DM_*): its centre 126 px in from the top right, 150 px across
DM_CENTER_IN, DM_SIZE = 126.0, 150.0
FOLLOW_GAP = 15.0  # px between the driver monitoring icon and the follow-distance car under it
PRNDL_BOTTOM = 1040.0  # the PRNDL / fuel gauge box's bottom: the gauge ends just above the steering arc
BRAKE_PCT_SIZE = 24  # four's px: the brake % on the brake bar (the four's own is 44, over its follow car)


class _NoVoice:
  """The four's voice assistant draws a mic level under the fuel gauge; the 3X has no voice assistant."""
  def draw_mic_meter(self, *args, **kwargs) -> None:
    pass


class FourIcons:
  # the four's own drawing methods (they read self._content_rect and the fields set in __init__)
  _draw_analog_clock_icon = four.AugmentedRoadView._draw_analog_clock_icon
  _ai_brake_pressure = four.AugmentedRoadView._ai_brake_pressure  # the fuel gauge's brake dashes read it
  _brake_pressure_color = four.AugmentedRoadView.__dict__['_brake_pressure_color']
  _gear_block_y = four.AugmentedRoadView.__dict__['_gear_block_y']
  _draw_fuel_gauge = four.AugmentedRoadView._draw_fuel_gauge
  _draw_gear_change_popup = four.AugmentedRoadView._draw_gear_change_popup

  def __init__(self):
    self._content_rect = rl.Rectangle()
    self._clock_icon_size = CLOCK_SIZE
    self._last_active_gear = None
    self._gear_popup_letter = None
    self._gear_popup_until = 0.0
    self._voice = _NoVoice()
    self._temp_badge = TempBadge()
    self._battery_badge = BatteryBadge()
    self._net_badge = NetBadge()
    self._learning_ring = LearningRing()
    self._long_indicator = LongIndicator()
    self._pothole_sign = PotholeSign()
    self._brake_bar = BrakeBar(ai_only=True)  # openpilot's braking only, not the driver's foot
    self._blindspot = BlindspotIndicator()
    self._right_view = BlindspotIndicator(RIGHT_PREVIEW_PATH)  # the right side camera, while signalling right
    self._rear_view = BlindspotIndicator(REAR_PREVIEW_PATH)  # the rear camera, after pushing the high-beam stalk
    self._narrator = None  # the four's drive narrator, made on first use
    self._narrator_failed = False  # set if it ever errors: the icons go on without it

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

  def render_views(self, content: rl.Rectangle) -> bool:
    """The side camera full screen while signalling (left: the left or only camera; right: a right camera), and the rear
    camera for a few seconds after the high-beam stalk, as on the four. Drawn before the speed, the icons and the
    captions (render), so they all stay on top of the camera's picture."""
    view = self._blindspot.view_mode(ui_state.params)
    cs = ui_state.sm['carState']
    whole = rl.Rectangle(0, 0, content.width / SCALE, content.height / SCALE)
    with self._box(content.x, content.y, whole.width, whole.height) as r:
      shown = self._blindspot.render_view(r, view == 2 or (view == 1 and cs.leftBlinker), full=True)
      shown = self._right_view.render_view(r, view in (1, 2) and cs.rightBlinker, full=True) or shown
      shown = self._rear_view.render_view(r, view in (1, 2) and not (cs.leftBlinker or cs.rightBlinker), full=True) or shown
    return shown  # True while a side / rear camera's picture fills the view

  def render(self, content: rl.Rectangle, alert_showing: bool, has_lead: bool, drawing_top_icons: bool = False,
             overlays_only: bool = False) -> None:
    sm = ui_state.sm
    whole = rl.Rectangle(0, 0, content.width / SCALE, content.height / SCALE)
    if overlays_only:
      # the car dashboard screen (cluster_ui.py) shows the clock, PRNDL, fuel, the badges, the follow bars and the
      # recording state in its own panels: only the pop-ups over the whole view are drawn here
      with self._box(content.x, content.y, whole.width, whole.height) as r:
        self._draw_gear_change_popup()
        self._brake_bar.render(r, sm)
        self._draw_brake_percent_on_bar(r)
        self._blindspot.render_save(r)
        self._draw_narrator(r)
        self._pothole_sign.hidden = alert_showing
        self._pothole_sign.render(r)
      return

    # the clock hands under the speed, centred under its digits (room for two: it doesn't move as the speed changes).
    # The four's clock method draws them at the bottom
    # left of its box while driving: the box is placed so they land here)
    reach = self._clock_icon_size * 0.40 * 0.84 * 1.5  # the four's: how far the hands reach from the centre
    center_x = (content.x + FOUR_SPEED_POS[0] + four_speed_slot_right(content)) / 2
    # the day and date first, just under the digits, then the clock under the date (its hands reach no higher)
    with self._box(center_x, DIGITS_BOTTOM, 200.0):
      self._draw_date(0.0, 0.0)
      self._draw_time(0.0, DATE_SIZE + DATE_GAP)
    center_y = DIGITS_BOTTOM + (DATE_SIZE + DATE_GAP + TIME_SIZE + DATE_GAP + reach) * SCALE
    with self._box(center_x - (reach + 8) * SCALE, center_y - (FOUR_HEIGHT - reach) * SCALE, 200.0):
      self._draw_analog_clock_icon()

    # PRNDL and the fuel gauge, bottom middle
    with self._box(content.x, PRNDL_BOTTOM - FOUR_HEIGHT * SCALE, whole.width):
      self._draw_fuel_gauge()

    # the gear letter, the brake bar with its % riding on it, and the pothole sign over the whole view
    with self._box(content.x, content.y, whole.width, whole.height) as r:
      self._draw_gear_change_popup()
      self._brake_bar.render(r, sm)
      self._draw_brake_percent_on_bar(r)
      self._blindspot.render_save(r)  # after parking: saving the camera's video
      self._draw_narrator(r)
      self._pothole_sign.hidden = alert_showing
      self._pothole_sign.render(r)
      # the blind-spot camera's recording icon (and its "no video" warning) just right of the speed
      rec_x = four_speed_slot_right(content) + REC_ICON_GAP
      self._blindspot.render(rl.Vector2((rec_x - content.x) / SCALE, REC_ICON_Y / SCALE), r)

    # top-right group along the top, right-aligned just left of the 3X's wheel button (over the side camera, as on the four)
    with self._box(TOP_RIGHT[0] - TOP_RIGHT_WIDTH * SCALE, TOP_RIGHT[1], TOP_RIGHT_WIDTH) as r:
      self._temp_badge.render(r)
      self._battery_badge.right = self._temp_badge.left
      self._battery_badge.render(r)
      self._net_badge.right = self._battery_badge.left
      self._net_badge.render(r)
      if self._net_badge.left is not None:
        self._learning_ring.render(self._net_badge.left - net_badge.GAP, r.y + net_badge.MARGIN, sm)

    # the follow-distance car and bars just below the driver monitoring icon: the four's LongIndicator centres them
    # 24 + 50.4 px in from its box's right edge (its column) with the car's top at 86.5 px, so the box goes where that lands
    with self._box(0, 0, 200.0) as r:
      col = 24 + min(105.0, r.height * 0.21)
      dm_cx = content.x + content.width - DM_CENTER_IN
      top = content.y + DM_CENTER_IN + DM_SIZE / 2 + FOLLOW_GAP
      rl.rl_translatef(dm_cx / SCALE + col - r.width, top / SCALE - 86.5, 0.0)
      self._long_indicator.set_should_draw(not drawing_top_icons)
      self._long_indicator.set_has_lead(has_lead)
      self._long_indicator.render(r)

  def _draw_date(self, center_x: float, top: float) -> None:
    """"16 WED" centred on `center_x` with its top at `top` (four's px): the four's date (the day white, the weekday a bit
    smaller), without its "AI" label. It needs the time from GPS or the internet: nothing before that."""
    now = gps_clock.now(TZ)
    if now is None:
      return
    font = gui_app.font(FontWeight.DISPLAY)
    day = now.strftime("%d").lstrip("0") or "0"
    weekday = now.strftime("%a").upper()
    wd_size = DATE_SIZE * four.WEEKDAY_SCALE
    ext = measure_text_cached(font, day, DATE_SIZE, 0)
    wd = measure_text_cached(font, weekday, wd_size, 0)
    gap = max(5.0, DATE_SIZE * 0.16)
    x = center_x - (ext.x + gap + wd.x) / 2
    for dx in (2, 0):  # a shadow, then the text: it reads on a bright road
      shade = dx > 0
      rl.draw_text_ex(font, day, rl.Vector2(x + dx, top + dx), DATE_SIZE, 0, rl.Color(0, 0, 0, 170) if shade else rl.WHITE)
      rl.draw_text_ex(font, weekday, rl.Vector2(x + ext.x + gap + dx, top + (ext.y - wd.y) / 2 + dx), wd_size, 0,
                      rl.Color(0, 0, 0, 170) if shade else rl.Color(220, 228, 238, 255))

  def _draw_time(self, center_x: float, top: float) -> None:
    """"3:42 PM" centred on `center_x` with its top at `top` (four's px), in the date's style: the digits white, "PM" a bit
    smaller and greyer. From GPS or the internet, like the date and the hands: nothing before that."""
    now = gps_clock.now(TZ)
    if now is None:
      return
    font = gui_app.font(FontWeight.DISPLAY)
    digits = f"{now.hour % 12 or 12}:{now.minute:02d}"
    half = "AM" if now.hour < 12 else "PM"
    half_size = TIME_SIZE * four.WEEKDAY_SCALE
    ext = measure_text_cached(font, digits, TIME_SIZE, 0)
    hx = measure_text_cached(font, half, half_size, 0)
    gap = max(5.0, TIME_SIZE * 0.16)
    x = center_x - (ext.x + gap + hx.x) / 2
    for dx in (2, 0):  # a shadow, then the text, like the date
      shade = dx > 0
      rl.draw_text_ex(font, digits, rl.Vector2(x + dx, top + dx), TIME_SIZE, 0, rl.Color(0, 0, 0, 170) if shade else rl.WHITE)
      rl.draw_text_ex(font, half, rl.Vector2(x + ext.x + gap + dx, top + (ext.y - hx.y) / 2 + dx), half_size, 0,
                      rl.Color(0, 0, 0, 170) if shade else rl.Color(220, 228, 238, 255))

  def _draw_brake_percent_on_bar(self, r: rl.Rectangle) -> None:
    """The brake % on the brake bar, in front of it at its red marker, following it as it fills: the bar's own value
    (openpilot's braking only, not the driver's foot), in the four's brake % colors, on a dark pill."""
    frac = self._brake_bar.shown
    if frac < four.BRAKE_PCT_FELT:  # lighter than you'd feel: the bar still shows it
      return
    font = gui_app.font(FontWeight.DISPLAY)
    text = f"{round(frac * 100)}%"
    ext = measure_text_cached(font, text, BRAKE_PCT_SIZE, 0)
    pad_x, pad_y = 6, 1
    w, h = ext.x + 2 * pad_x, ext.y + 2 * pad_y
    bar_mid = r.y + r.height - brake_bar.BOTTOM_GAP - brake_bar.HEIGHT / 2
    x = min(max(r.x + r.width * frac - w / 2, r.x + 2), r.x + r.width - w - 2)  # centred on the marker, kept on screen
    y = min(bar_mid - h / 2, r.y + r.height - h - 1)
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), 0.5, 10, rl.Color(0, 0, 0, 235))
    color = self._brake_pressure_color(frac)
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(x, y, w, h), 0.5, 10, 1.0, color)
    rl.draw_text_ex(font, text, rl.Vector2(x + pad_x, y + pad_y), BRAKE_PCT_SIZE, 0, color)

  def _draw_narrator(self, r: rl.Rectangle) -> None:
    """The four's drive narrator: its spoken lines (through soundd, as on the four) and its caption pop-ups, at the top
    middle. It keeps its captions out from under openpilot's alerts itself. On its own: if it fails, the icons go on."""
    if self._narrator_failed:
      return
    try:
      if self._narrator is None:
        from openpilot.selfdrive.ui.mici.onroad.drive_narrator import DriveNarrator
        self._narrator = DriveNarrator()
      self._narrator.render(r)
    except Exception:
      cloudlog.exception("the drive narrator failed on the comma 3X, the screen goes on without it")
      self._narrator_failed = True
