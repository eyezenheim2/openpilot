"""The car's 12 V battery, left of the temperature at the top right of the driving view: a small car-battery icon
(a white box with two terminal posts on top) that fills up like a phone battery, the fill's colour showing its health
(pandaStates[0].voltage, what the panda reads on the harness). How full it is comes from the voltage: empty at
11.8 V, full at 12.7 V; with the engine running it shows full. No number.

With the engine running the alternator holds it around 13.5-14.5 V, so a low reading while driving means the
charging isn't keeping up, and a low one at a stop (engine off, before the comma sleeps) means a weak battery:
  green   12.4 V and up   fine
  orange  12.0-12.4 V     low
  red     below 12.0 V    weak / not charging
Hidden when the "car battery icon" toggle (ShowBatteryBadge) is off. A tap on the top right corner of the driving
view (the temperature and the battery's spot, tap_rect) shows it, and the next tap there hides it again: it flips
the same toggle, so the settings and sunnylink follow. Two gentle knocks on the comma do the same
(selfdrive/locationd/knockd.py). Only drawn with a sane reading (between 6 and
20 V), so it never shows garbage before the panda is up.
Draws only rectangles: raylib_nb has no draw_triangle (calling it crashed the UI, see net_badge.py)."""
import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.widgets import Widget

LOW_V, WEAK_V = 12.4, 12.0
EMPTY_V, FULL_V = 11.8, 12.7  # the fill: empty at 11.8 V, full at 12.7 V (resting); charging shows full
GAP = 14
SHADOW = rl.Color(0, 0, 0, 150)
WHITE = rl.Color(240, 240, 240, 230)  # the outline and posts
GREEN, ORANGE, RED = rl.Color(60, 200, 90, 255), rl.Color(255, 160, 40, 255), rl.Color(255, 70, 60, 255)


def battery_volts(sm) -> float | None:
  if not sm.seen['pandaStates'] or len(sm['pandaStates']) == 0:
    return None
  v = sm['pandaStates'][0].voltage / 1000.0
  return v if 6.0 < v < 20.0 else None


def volts_color(v: float) -> rl.Color:
  return RED if v < WEAK_V else ORANGE if v < LOW_V else GREEN


def fill_fraction(v: float) -> float:
  return min(1.0, max(0.0, (v - EMPTY_V) / (FULL_V - EMPTY_V)))


class BatteryBadge(Widget):
  def __init__(self):
    super().__init__()
    self._shown = True  # the ShowBatteryBadge toggle, read about three times a second (a knock flips it, knockd.py)
    self._param_checked = -10.0
    self.right: float | None = None  # where the temperature starts (None: the screen's right edge)
    self.left: float | None = None  # where it ends, for the Wi-Fi and upload icons drawn left of it
    self.tap_rect: rl.Rectangle | None = None  # the top right corner a tap shows or hides it in (set while drawn)

  def toggle(self) -> None:
    """A tap on the corner: show it if hidden, hide it if shown, right away (not after the once-a-second read)."""
    self._shown = not self._shown
    self._param_checked = rl.get_time()
    ui_state.params.put_bool("ShowBatteryBadge", self._shown)

  def _render(self, content: rl.Rectangle) -> None:
    self.left = self.right
    now = rl.get_time()
    if now - self._param_checked > 0.3:
      self._param_checked = now
      self._shown = ui_state.params.get_bool("ShowBatteryBadge")
    # the tap zone: from a little left of where the battery sits to the screen's right edge, top strip
    edge = content.x + content.width
    tap_left = (self.right if self.right is not None else edge) - GAP - 38 - 30
    self.tap_rect = rl.Rectangle(tap_left, content.y, edge - tap_left, 80)
    v = battery_volts(ui_state.sm)
    if not self._shown or v is None:
      return
    x = (self.right if self.right is not None else content.x + content.width) - GAP
    y = content.y + 18
    color = volts_color(v)
    # a car battery: a white box with its two terminal posts on top, filled from the left by the charge
    bw, bh = 38, 18  # the box
    pw, ph = 6, 3  # each terminal post
    bx, by = x - bw, y + 5
    posts = (bx + 5, bx + bw - 5 - pw)
    rl.draw_rectangle_rec(rl.Rectangle(bx - 1, by - 1, bw + 2, bh + 2), SHADOW)
    for px in posts:
      rl.draw_rectangle_rec(rl.Rectangle(px - 1, by - ph - 1, pw + 2, ph + 1), SHADOW)
      rl.draw_rectangle_rec(rl.Rectangle(px, by - ph, pw, ph), WHITE)
    rl.draw_rectangle_lines_ex(rl.Rectangle(bx, by, bw, bh), 2, WHITE)
    full_w = bw - 6
    inner = max(3.0, full_w * fill_fraction(v))  # always a sliver, so an empty (red) battery still shows its colour
    rl.draw_rectangle_rec(rl.Rectangle(bx + 3, by + 3, inner, bh - 6), color)
    self.left = bx - 4
