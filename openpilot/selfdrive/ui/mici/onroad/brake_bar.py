"""The driving screen's brake bar: a thin bar along the bottom edge, end to end, filling green -> yellow -> red with how
hard the car is braking, a red marker at the end of the fill and grey for the rest.

How hard is whichever is stronger: the driver's foot (the car's own brake pedal pressure, VSA_STATUS USER_BRAKE, which
the car reports from 0 to about 0.9 on a firm press) or openpilot's braking (its accel request while it controls the
speed, out of the car's 3.5 m/s2 limit). The car reports no pressure for openpilot's own braking, hence the request."""
import raylib_nb as rl

PEDAL_FULL = 0.9  # USER_BRAKE at a firm press (Dec 15 2026 drive: up to 0.875)
OP_FULL = 3.5  # m/s2: the car's braking limit
HEIGHT = 12  # px, at the very bottom
SMOOTH = 0.35  # of the way to the new value each frame, so it doesn't flicker
STOPS = ((0.0, (60, 186, 84)), (0.3, (166, 214, 8)), (0.5, (255, 230, 0)), (0.7, (255, 160, 0)), (1.0, (255, 59, 48)))
TRACK = rl.Color(58, 58, 58, 255)
MARK = rl.Color(255, 59, 48, 255)


def brake_fraction(pedal_brake: float, op_accel: float, op_long_active: bool) -> float:
  """0..1: the stronger of the driver's pedal pressure and openpilot's braking request."""
  foot = max(pedal_brake, 0.0) / PEDAL_FULL
  op = max(-op_accel, 0.0) / OP_FULL if op_long_active else 0.0
  return min(max(foot, op), 1.0)


def _color(c):
  return rl.Color(c[0], c[1], c[2], 255)


class BrakeBar:
  def __init__(self):
    self.shown = 0.0

  def update(self, sm) -> float:
    cs, cc = sm['carState'], sm['carControl']
    target = brake_fraction(cs.deprecated.brake, cc.actuators.accel, cc.longActive)
    self.shown += (target - self.shown) * SMOOTH
    if self.shown < 0.005:
      self.shown = 0.0
    return self.shown

  def render(self, rect: rl.Rectangle, sm) -> None:
    frac = self.update(sm)
    x, w = rect.x, rect.width
    y = rect.y + rect.height - HEIGHT
    rl.draw_rectangle_rec(rl.Rectangle(x, y, w, HEIGHT), TRACK)
    fill = w * frac
    if fill <= 0:
      return
    rl.begin_scissor_mode(int(x), int(y), int(fill + 1), HEIGHT)  # the gradient is laid over the whole width, shown up to the fill
    for (a, ca), (b, cb) in zip(STOPS, STOPS[1:]):
      rl.draw_rectangle_gradient_h(int(x + w * a), int(y), int(w * (b - a)) + 1, HEIGHT, _color(ca), _color(cb))
    rl.end_scissor_mode()
    rl.draw_rectangle_rec(rl.Rectangle(x + fill - 3, y - 4, 6, HEIGHT + 4), MARK)
