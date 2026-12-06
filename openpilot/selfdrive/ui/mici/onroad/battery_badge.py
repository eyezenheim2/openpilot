"""The car's 12 V battery, left of the temperature at the top right of the driving view: a small battery icon whose
fill shows the voltage, and the voltage itself (pandaStates[0].voltage, what the panda reads on the harness).

With the engine running the alternator holds it around 13.5-14.5 V, so a low reading while driving means the
charging isn't keeping up, and a low one at a stop (engine off, before the comma sleeps) means a weak battery:
  white   12.4 V and up   fine
  orange  12.0-12.4 V     low
  red     below 12.0 V    weak / not charging
Only drawn with a sane reading (between 6 and 20 V), so it never shows garbage before the panda is up.
Draws only rectangles and text: raylib_nb has no draw_triangle (calling it crashed the UI, see net_badge.py)."""
import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget

LOW_V, WEAK_V = 12.4, 12.0
EMPTY_V, FULL_V = 11.8, 12.7  # the fill: empty at 11.8 V, full at 12.7 V (resting); charging shows full
TEXT_SIZE = 26
GAP = 14
SHADOW = rl.Color(0, 0, 0, 150)
WHITE, ORANGE, RED = rl.Color(240, 240, 240, 230), rl.Color(255, 160, 40, 255), rl.Color(255, 70, 60, 255)


def battery_volts(sm) -> float | None:
  if not sm.seen['pandaStates'] or len(sm['pandaStates']) == 0:
    return None
  v = sm['pandaStates'][0].voltage / 1000.0
  return v if 6.0 < v < 20.0 else None


def volts_color(v: float) -> rl.Color:
  return RED if v < WEAK_V else ORANGE if v < LOW_V else WHITE


def fill_fraction(v: float) -> float:
  return min(1.0, max(0.0, (v - EMPTY_V) / (FULL_V - EMPTY_V)))


class BatteryBadge(Widget):
  def __init__(self):
    super().__init__()
    self.right: float | None = None  # where the temperature starts (None: the screen's right edge)
    self.left: float | None = None  # where it ends, for the Wi-Fi and upload icons drawn left of it

  def _render(self, content: rl.Rectangle) -> None:
    self.left = self.right
    v = battery_volts(ui_state.sm)
    if v is None:
      return
    x = (self.right if self.right is not None else content.x + content.width) - GAP
    y = content.y + 18
    color = volts_color(v)
    text = f"{v:.1f}V"
    font = gui_app.font(FontWeight.BOLD)
    size = measure_text_cached(font, text, TEXT_SIZE, 0)
    tx = x - size.x
    rl.draw_text_ex(font, text, rl.Vector2(tx + 1, y + 1), TEXT_SIZE, 0, SHADOW)
    rl.draw_text_ex(font, text, rl.Vector2(tx, y), TEXT_SIZE, 0, color)

    # the battery: an outline with two terminals on top, filled by the voltage
    bw, bh = 26, 16
    bx, by = tx - 8 - bw, y + 6
    rl.draw_rectangle_rec(rl.Rectangle(bx - 1, by - 1, bw + 2, bh + 2), SHADOW)
    rl.draw_rectangle_lines_ex(rl.Rectangle(bx, by, bw, bh), 2, color)
    rl.draw_rectangle_rec(rl.Rectangle(bx + 4, by - 4, 5, 3), color)
    rl.draw_rectangle_rec(rl.Rectangle(bx + bw - 9, by - 4, 5, 3), color)
    inner = (bw - 6) * fill_fraction(v)
    if inner > 0:
      rl.draw_rectangle_rec(rl.Rectangle(bx + 3, by + 3, inner, bh - 6), color)
    self.left = bx - 4
