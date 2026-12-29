"""The BLENDFUL button beside the speed on the regular driving screens (the car dashboard has its own, panel_buttons.py):
a tap turns Blendful (the gentle nudge toward the lane's centre, sunnypilot/modeld_v2/blendful.py) on or off while
driving. Its border is green while it's on, grey while it's off. modeld reads the setting as it runs, so nothing restarts.
Blendful only runs with a downloaded model: with the Default model the button is dim and a tap only says so.
"""
import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.onroad.hud_renderer import four_speed_slot_right
from openpilot.selfdrive.ui.onroad.panel_buttons import BIG, draw_button
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

PARAM = "Blendful"
LABEL = "BLENDFUL"
GREEN = rl.Color(47, 208, 138, 255)
GREEN_FILL = rl.Color(20, 70, 48, 215)
GREY = rl.Color(255, 255, 255, 90)
DARK_FILL = rl.Color(10, 13, 18, 185)
TEXT_ON = rl.Color(255, 255, 255, 255)
TEXT_OFF = rl.Color(255, 255, 255, 165)
TEXT_NA = rl.Color(255, 255, 255, 80)

# right of the speed's digits, under the padlock / recording icon's row
GAP_X, TOP, WIDTH, HEIGHT, TEXT_SIZE, BORDER = 22.0, 222.0, 250.0, 72.0, 40, 7
TOUCH = 20.0  # px around it that count as on it
VIEW_GAP, VIEW_W = 34.0, 160.0  # the VIEW button right of it

READ_S = 0.5  # how often the setting is read (it can change in the settings or sunnylink)
HOLD_S = 2.0  # a tap's new state shows this long before the setting is read again (it's written in the background)
MESSAGE_S = 2.5


class ViewButton:
  """VIEW right of the BLENDFUL button on the regular driving screens: the next onroad view (augmented_road_view.py). The car
  dashboard has it in its top bar, Cam View beside the camera offset."""
  @staticmethod
  def rect(content: rl.Rectangle) -> rl.Rectangle:
    b = BlendfulButton.rect(content)
    return rl.Rectangle(b.x + b.width + VIEW_GAP, b.y, VIEW_W, b.height)

  @classmethod
  def hit(cls, x: float, y: float, content: rl.Rectangle) -> bool:
    r = cls.rect(content)
    return r.x - (VIEW_GAP - TOUCH) <= x <= r.x + r.width + TOUCH and r.y - TOUCH <= y <= r.y + r.height + TOUCH

  @classmethod
  def draw(cls, content: rl.Rectangle) -> None:
    r = cls.rect(content)
    rl.draw_rectangle_rounded(r, 0.5, 12, DARK_FILL)
    rl.draw_rectangle_rounded_lines_ex(r, 0.5, 12, 3, GREY)
    font = gui_app.font(FontWeight.BOLD)
    m = measure_text_cached(font, "VIEW", TEXT_SIZE)
    rl.draw_text_ex(font, "VIEW", rl.Vector2(r.x + (r.width - m.x) / 2, r.y + (r.height - m.y) / 2), TEXT_SIZE, 0, TEXT_ON)


class BlendfulButton:
  def __init__(self):
    self.on = False
    self._next_read = 0.0
    self._message_until = 0.0
    self._failed = False  # set if it ever errors: the screen goes on without it

  @staticmethod
  def rect(content: rl.Rectangle) -> rl.Rectangle:
    return rl.Rectangle(four_speed_slot_right(content) + GAP_X, content.y + TOP, WIDTH, HEIGHT)

  @staticmethod
  def available() -> bool:
    return bool(ui_state.active_runner_tinygrad)

  def hit(self, x: float, y: float, content: rl.Rectangle) -> bool:
    r = self.rect(content)
    return not self._failed and r.x - TOUCH <= x <= r.x + r.width + TOUCH and r.y - TOUCH <= y <= r.y + r.height + TOUCH

  def draw_big(self, content: rl.Rectangle) -> None:
    """The held button much bigger, under itself (as the dashboard's: panel_buttons.py)."""
    r = self.rect(content)
    ok = self.available()
    draw_button(rl.Rectangle(r.x, r.y + r.height + 40, 206 * BIG, 76 * BIG), LABEL, self.on and ok,
                "NEEDS MODEL" if not ok else "ON" if self.on else "OFF", "" if ok else "needs a model", scale=BIG)

  def tap(self, now: float, x: float, y: float, content: rl.Rectangle) -> bool:
    """A tap on the button switches Blendful. True if the tap was on it."""
    if not self.hit(x, y, content):
      return False
    if not self.available():
      self._message_until = now + MESSAGE_S
      return True
    self.on = not self.on
    self._next_read = now + HOLD_S
    ui_state.params.put_bool(PARAM, self.on)
    return True

  def message(self, now: float) -> str:
    return "BLENDFUL NEEDS A DOWNLOADED MODEL" if now < self._message_until else ""

  def render(self, now: float, content: rl.Rectangle) -> None:
    if self._failed:
      return
    try:
      self._draw(now, content)
    except Exception:
      cloudlog.exception("the blendful button failed, the screen goes on without it")
      self._failed = True

  def _draw(self, now: float, content: rl.Rectangle) -> None:
    if now >= self._next_read:
      self.on = ui_state.params.get_bool(PARAM)
      self._next_read = now + READ_S
    available = self.available()
    on = self.on and available
    r = self.rect(content)
    rl.draw_rectangle_rounded(r, 0.5, 12, GREEN_FILL if on else DARK_FILL)
    rl.draw_rectangle_rounded_lines_ex(r, 0.5, 12, BORDER if on else 3, GREEN if on else GREY)
    font = gui_app.font(FontWeight.BOLD)
    m = measure_text_cached(font, LABEL, TEXT_SIZE)
    rl.draw_text_ex(font, LABEL, rl.Vector2(r.x + (r.width - m.x) / 2, r.y + (r.height - m.y) / 2), TEXT_SIZE, 0,
                    TEXT_ON if on else TEXT_OFF if available else TEXT_NA)
