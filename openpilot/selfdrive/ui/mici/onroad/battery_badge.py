"""The car's 12 V battery, left of the temperature at the top right of the driving view: a small car-battery icon
(a box with two terminal posts on top) whose fill and colour show its health (pandaStates[0].voltage, what the
panda reads on the harness); the charge as a percentage inside it (from the voltage: 11.8 V = 0 %, 12.7 V = 100 %;
with the engine running it reads 100 %).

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
GAP = 14
TEXT_SIZE = 14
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
    # a car battery: a box with its two terminal posts on top, filled dimly by the charge, the percentage inside
    pct = round(fill_fraction(v) * 100)
    bw, bh = 38, 18  # the box
    pw, ph = 6, 3  # each terminal post
    bx, by = x - bw, y + 5
    posts = (bx + 5, bx + bw - 5 - pw)
    rl.draw_rectangle_rec(rl.Rectangle(bx - 1, by - 1, bw + 2, bh + 2), SHADOW)
    for px in posts:
      rl.draw_rectangle_rec(rl.Rectangle(px - 1, by - ph - 1, pw + 2, ph + 1), SHADOW)
      rl.draw_rectangle_rec(rl.Rectangle(px, by - ph, pw, ph), color)
    rl.draw_rectangle_lines_ex(rl.Rectangle(bx, by, bw, bh), 2, color)
    inner = (bw - 6) * pct / 100
    if inner > 0:
      rl.draw_rectangle_rec(rl.Rectangle(bx + 3, by + 3, inner, bh - 6), rl.Color(color.r, color.g, color.b, 90))
    text = f"{pct}%"
    font = gui_app.font(FontWeight.BOLD)
    size = measure_text_cached(font, text, TEXT_SIZE, 0)
    tx, ty = bx + (bw - size.x) / 2, by + (bh - size.y) / 2
    rl.draw_text_ex(font, text, rl.Vector2(tx + 1, ty + 1), TEXT_SIZE, 0, SHADOW)
    rl.draw_text_ex(font, text, rl.Vector2(tx, ty), TEXT_SIZE, 0, color)
    self.left = bx - 4
