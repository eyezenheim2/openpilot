"""The comma four's tap bar on the comma 3X: a tap on the driving screen opens it (the sidebar still opens or closes
too, and the bar is drawn over it) for BAR_S seconds. Its three screens are the four's (mici/onroad/bar_pages.py):
CAMERA OFFSET, DAMPING and CENTERING. While it's open a tap on the left half steps the value down and the right half
up, a left swipe goes to the next screen and a right swipe back (from CAMERA OFFSET it closes the bar); each touch keeps
it open BAR_S more. It is drawn with the four's sizes, SCALE times bigger, like four_icons.py."""
import raylib_nb as rl

from openpilot.selfdrive.ui.mici.onroad import bar_pages
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

BAR_S = 5.0
SCALE = 2.5  # the four's bar drawn this much bigger
SWIPE_SCALE = 2.0  # the four's swipe distance (bar_pages.SWIPE_MIN_DX, 80 px) this much longer here: 160 px
TAP_MAX_MOVE = 40.0  # px: more than this is a swipe, not a tap
OFFSET_RANGE, OFFSET_STEP = 0.35, 0.01  # m, as on the four and in Settings > Models > Adjust Camera Offset
PLANTED_STEERING_PARAM = "PlantedSteering"


def step_offset(value: float, up: bool) -> float:
  return round(max(-OFFSET_RANGE, min(OFFSET_RANGE, value + (OFFSET_STEP if up else -OFFSET_STEP))), 2)


class TapBar:
  def __init__(self):
    self.page = 0  # bar_pages.PAGES: 0 camera offset, 1 damping, 2 centering
    self.until = 0.0  # open until then (time.monotonic())

  def is_open(self, now: float) -> bool:
    return now < self.until

  def open(self, now: float) -> None:
    self.page, self.until = 0, now + BAR_S

  def close(self) -> None:
    self.until = 0.0

  def swipe(self, now: float, dx: float, dy: float) -> bool:
    """A sideways swipe while open: to the next or the last screen, or closed. False if it isn't one."""
    page = bar_pages.swipe(self.page, dx / SWIPE_SCALE, dy / SWIPE_SCALE)
    if page is None:
      return False
    if page < 0:
      self.close()
    else:
      self.page, self.until = page, now + BAR_S
    return True

  def tap(self, now: float, x: float, content: rl.Rectangle, params) -> float | None:
    """A tap while open: the left half of the view down, the right half up. Returns the new camera offset, if that
    screen is showing."""
    up = x >= content.x + content.width / 2
    self.until = now + BAR_S
    if self.page:
      bar_pages.step_trim(params, self.page, up)
      return None
    value = step_offset(float(params.get("CameraOffset", return_default=True) or 0.0), up)
    params.put("CameraOffset", value)
    return value

  def draw(self, content: rl.Rectangle, params) -> None:
    """The black band across the whole screen (over the sidebar too); the value, - and + over the driving view."""
    s = SCALE
    four = rl.Rectangle(content.x / s, 0, content.width / s, gui_app.height / s)
    top, height = bar_pages.bar_box(four)
    rl.draw_rectangle_rec(rl.Rectangle(0, top * s, gui_app.width, height * s), rl.BLACK)
    font = gui_app.font(FontWeight.DISPLAY)
    rl.rl_push_matrix()
    try:
      rl.rl_scalef(s, s, 1.0)
      if self.page:
        bar_pages.draw_trim(params, four, font, self.page, params.get_bool(PLANTED_STEERING_PARAM), measure_text_cached)
        return
      value = f"{float(params.get('CameraOffset', return_default=True) or 0.0):+.2f}"
      m = measure_text_cached(font, value, 82, 0)
      rl.draw_text_ex(font, value, rl.Vector2(four.x + (four.width - m.x) / 2, top + height * 0.24), 82, 0, rl.WHITE)
      for symbol, x in (("-", four.x + four.width * 0.16), ("+", four.x + four.width * 0.84)):
        m = measure_text_cached(font, symbol, 68, 0)
        rl.draw_text_ex(font, symbol, rl.Vector2(x - m.x / 2, top + (height - m.y) / 2), 68, 0, bar_pages.GREEN)
      m = measure_text_cached(font, bar_pages.PAGES[0], 22, 0)
      rl.draw_text_ex(font, bar_pages.PAGES[0], rl.Vector2(four.x + (four.width - m.x) / 2, top + height * 0.72), 22, 0,
                      rl.WHITE)
      bar_pages.draw_dots(four, 0)
    finally:
      rl.rl_pop_matrix()
