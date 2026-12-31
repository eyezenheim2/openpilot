"""Cars in the right blind spot at night, from the right side camera: headlights that keep up with the car.

In the dark the camera shows lights, not cars, and most lights aren't cars. At speed everything that stands still
(street lights, signs, buildings, their reflections on a wet road) slides back, toward the right of the picture; a car
keeping pace stays put and one that's passing moves forward, to the left. So a light counts when it's where headlights
are (BAND: the horizon; MAX_X: left of the door pillar, further right is well behind), is a lamp itself (LAMP: a white
core; the beams of a car behind on a wall or a wet road have none), and either
- keeps up: big enough to be close (MIN_AREA), followed for MIN_AGE_S while not sliding back faster than MAX_BACK, or
- is very big (BIG cells of white core, in BIG_OF of the last pictures): right beside, also a truck being passed, whose
  headlights slide back.

Needs the car moving (MIN_MPH): stopped, every light stands still. Never says a lane is clear: a car with its lights off,
one whose headlights are already ahead of the camera's view, or one it's too dark or wet to see, isn't seen.
"""
import numpy as np

SIZE = (640, 360)  # the picture it's tuned on
CELL = 4  # px: lights are found on a grid this coarse
LIT = 130.0  # a cell's mean brightness (max of R, G, B) to be part of a light
SAT = 243.0  # a cell this bright is a lamp itself
MAX_LIT = 4000  # more lit cells than this: the whole picture is washed out, not lights
BAND = (212.0, 246.0)  # px: headlights beside and behind are between these heights (beams on the road lie lower)
MIN_X = 90.0  # px: further left (ahead), a light that keeps up is a far-off sign or building
BIG_BAND = (215.0, 275.0)  # ... with their glare and its reflection in one
MAX_X = 398.0  # px: further right, a headlight is well behind, or behind in the car's own lane
MIN_AREA = 96  # px
LAMP = 247.0
BIG, BIG_OF = 4, (3, 5)
MIN_MPH = 25.0
MATCH_PX = 28.0  # a light moves at most this far from where it was expected between two pictures
GAP_S = 0.5  # a track ends when its light isn't seen for this long
MIN_AGE_S = 0.8
MAX_BACK = 12.0  # px/s to the right: sliding back at most this slowly
SPAN_S = 1.0  # its speed is measured over this long
HOLD_S = 1.5  # after the last picture with one


def spots(rgb: np.ndarray) -> list[tuple[float, float, int, float]]:
  """The lights in the picture: (x, y, area, peak)."""
  h, w = rgb.shape[0] // CELL * CELL, rgb.shape[1] // CELL * CELL
  g = rgb[:h, :w].max(2).reshape(h // CELL, CELL, w // CELL, CELL).mean((1, 3), dtype=np.float32)
  on = {(int(y), int(x)) for y, x in np.argwhere(g > LIT)}
  if len(on) > MAX_LIT:
    return []
  out = []
  while on:
    todo = [on.pop()]
    cells = list(todo)
    while todo:
      y, x = todo.pop()
      for c in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1), (y + 1, x + 1), (y - 1, x - 1), (y + 1, x - 1), (y - 1, x + 1)):
        if c in on:
          on.remove(c)
          todo.append(c)
          cells.append(c)
    a = np.array(cells)
    s = g[a[:, 0], a[:, 1]]
    k = s > max(LIT, float(s.max()) - 30)  # the light itself, not its glow on the road: that stretches and shrinks
    out.append((float((a[k, 1] * s[k]).sum() / s[k].sum() + 0.5) * CELL, float((a[k, 0] * s[k]).sum() / s[k].sum() + 0.5) * CELL,
                len(cells) * CELL * CELL, float(s.max()), int((s > SAT).sum()), int(np.ptp(a[k, 1]) + 1), int(np.ptp(a[k, 0]) + 1)))
  return out


class NightCars:
  def __init__(self):
    self.tracks: list[list[tuple]] = []  # each: (t, x, y, area, peak), ...
    self.last_car = -1e9
    self.big: list[bool] = []
    self.where: tuple[float, float] | None = None  # the light that counted last

  @staticmethod
  def speed(track, span: float = SPAN_S) -> tuple[float, float]:
    """px/s across and down, over the last `span` s."""
    p = [q for q in track if track[-1][0] - q[0] <= span]
    if len(p) < 3:
      return 0.0, 0.0
    t = np.array([q[0] for q in p]) - p[0][0]
    t -= t.mean()
    d = float((t * t).sum())
    return float((t * [q[1] for q in p]).sum()) / d, float((t * [q[2] for q in p]).sum()) / d

  def follow(self, t: float, lights) -> None:
    left = list(lights)
    self.tracks = [k for k in self.tracks if t - k[-1][0] <= GAP_S]
    for k in sorted(self.tracks, key=len, reverse=True):
      vx, vy = self.speed(k)
      dt = t - k[-1][0]
      x, y = k[-1][1] + vx * dt, k[-1][2] + vy * dt
      near = [(float(np.hypot(s[0] - x, s[1] - y)), s) for s in left if 0.25 < s[2] / k[-1][3] < 4]
      if near and (best := min(near, key=lambda n: n[0]))[0] <= MATCH_PX:
        k.append((t, *best[1]))
        del k[:-40]
        left.remove(best[1])
    self.tracks += [[(t, *s)] for s in left]

  def update(self, rgb: np.ndarray | None, t: float, mph: float, lights=None) -> bool:
    """True: a car's headlights beside or close behind on the right."""
    lights = spots(rgb) if lights is None else lights
    self.follow(t, lights)
    if mph < MIN_MPH:
      self.last_car, self.where, self.big = -1e9, None, []
      return False
    big = [s for s in lights if s[4] >= BIG and BIG_BAND[0] <= s[1] <= BIG_BAND[1] and s[0] <= MAX_X]
    self.big = (self.big + [bool(big)])[-BIG_OF[1]:]
    if big and sum(self.big) >= BIG_OF[0]:
      self.last_car, self.where = t, big[0][:2]
    for k in self.tracks:
      _, x, y, area, peak = k[-1][:5]
      if k[-1][0] < t or t - k[0][0] < MIN_AGE_S or not (BAND[0] <= y <= BAND[1] and MIN_X <= x <= MAX_X) or area < MIN_AREA or peak < LAMP:
        continue
      if self.speed(k)[0] <= MAX_BACK:
        self.last_car, self.where = t, (x, y)
    return t - self.last_car <= HOLD_S
