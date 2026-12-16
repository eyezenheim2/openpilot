"""The driving screen's brake bar: a thin pill-shaped bar (round ends) along the bottom edge, end to end, filling
green -> yellow -> red with how hard the car is braking, a red marker at the end of the fill and grey for the rest.

How hard is whichever is stronger: the driver's foot (the car's own brake pedal pressure, VSA_STATUS USER_BRAKE, which
the car reports from 0 to about 0.9 on a firm press) or openpilot's braking (its accel request while it controls the
speed, out of the car's 3.5 m/s2 limit). The car reports no pressure for openpilot's own braking, hence the request. With `ai_only` (the comma 3X) it shows
openpilot's braking alone: the driver's foot doesn't fill it."""
import raylib_nb as rl

PEDAL_FULL = 0.9  # USER_BRAKE at a firm press (Dec 15 2026 drive: up to 0.875)
OP_FULL = 3.5  # m/s2: the car's braking limit
HEIGHT = 12  # px
BOTTOM_GAP = 3  # px above the bottom edge, so the round ends show
COLUMN = 2  # px: the fill is drawn in thin columns, each cut to the pill's round ends
SMOOTH = 0.35  # of the way to the new value each frame, so it doesn't flicker
STOPS = ((0.0, (60, 186, 84)), (0.3, (166, 214, 8)), (0.5, (255, 230, 0)), (0.7, (255, 160, 0)), (1.0, (255, 59, 48)))
TRACK = rl.Color(58, 58, 58, 255)
MARK = rl.Color(255, 59, 48, 255)


def brake_fraction(pedal_brake: float, op_accel: float, op_long_active: bool, ai_only: bool = False) -> float:
  """0..1: the stronger of the driver's pedal pressure and openpilot's braking request (openpilot's alone: `ai_only`)."""
  foot = 0.0 if ai_only else max(pedal_brake, 0.0) / PEDAL_FULL
  op = max(-op_accel, 0.0) / OP_FULL if op_long_active else 0.0
  return min(max(foot, op), 1.0)


def _color(c):
  return rl.Color(c[0], c[1], c[2], 255)


def color_at(f: float) -> tuple[int, int, int]:
  """The gradient's color at f (0..1 across the whole bar)."""
  for (a, ca), (b, cb) in zip(STOPS, STOPS[1:]):
    if f <= b:
      k = (f - a) / (b - a)
      return tuple(round(ca[i] + (cb[i] - ca[i]) * k) for i in range(3))
  return STOPS[-1][1]


def pill_half(px: float, length: float, r: float) -> float:
  """Half the pill's height at px along a pill `length` long with round ends of radius r (0 outside it)."""
  if px < 0 or px > length:
    return 0.0
  d = min(px, length - px)
  if d >= r:
    return r
  return (r * r - (r - d) ** 2) ** 0.5


class BrakeBar:
  def __init__(self, ai_only: bool = False):
    self.shown = 0.0
    self.ai_only = ai_only  # openpilot's braking only, not the driver's foot

  def update(self, sm) -> float:
    cs, cc = sm['carState'], sm['carControl']
    target = brake_fraction(cs.deprecated.brake, cc.actuators.accel, cc.longActive, self.ai_only)
    self.shown += (target - self.shown) * SMOOTH
    if self.shown < 0.005:
      self.shown = 0.0
    return self.shown

  def render(self, rect: rl.Rectangle, sm) -> None:
    frac = self.update(sm)
    x, w = rect.x, rect.width
    y = rect.y + rect.height - HEIGHT - BOTTOM_GAP
    r = HEIGHT / 2
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, HEIGHT), 1.0, 12, TRACK)
    fill = w * frac
    if fill <= 0:
      return
    # the fill is a pill of its own (round at both ends), colored by where it is on the whole bar's gradient
    cx = 0.0
    while cx < fill:
      half = pill_half(cx + COLUMN / 2, fill, r)
      if half > 0:
        color = _color(color_at((cx + COLUMN / 2) / w))
        rl.draw_rectangle_rec(rl.Rectangle(x + cx, y + r - half, COLUMN, 2 * half), color)
      cx += COLUMN
    rl.draw_rectangle_rounded(rl.Rectangle(x + min(max(fill, r), w - r) - 3, y - 3, 6, HEIGHT + 6), 1.0, 8, MARK)
