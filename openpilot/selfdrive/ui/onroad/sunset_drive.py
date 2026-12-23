"""Sunset Drive: the comma 3X's stylized driving view (OnroadStyle 1), a drawn world seen from behind and above our car.

The road, the lane lines, the path and the other cars come from what the model and the car's sensors see, as in the top
view (top_view.py), which this builds on. The sky, the hills and the roadside are only scenery: the palms, the posts,
the road's stripes and the dashes go by at our speed, and the camera and the hills turn with us, but they show nothing
real. Nothing shakes: the road is the model's made steady (SteadyRoad), so it bends and shifts smoothly and only for a
real change, and the camera and the hills go by that too. Our lane is always drawn equally wide, and every other car in
the middle of the lane it's in, sliding over only when it really changes lanes. No camera picture is drawn. It's sunset
while it's light out and night when it's dark.

Our car is the Comet, an original low coupe: deep teal, an off-center copper stripe, a louvred rear window and one
full-width tail light that's thin in the middle and flares toward the corners. It leans in turns, lifts its tail under
braking, and the light flares with the brakes. The car ahead glows amber as we close in on it.
"""
import functools
import math

import numpy as np
import raylib_nb as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.mici.onroad import top_view as tv
from openpilot.selfdrive.ui.onroad.still_panels import gradient
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import gui_app

TEAL, TEAL_HI, TEAL_LO = (16, 104, 112), (46, 158, 160), (7, 56, 66)
COPPER, COPPER_HI = (206, 122, 66), (246, 178, 116)
GLASS, GLASS_HI, DARK, TIRE = (16, 22, 32), (58, 78, 98), (14, 17, 22), (9, 10, 13)
LIGHT, LIGHT_HOT = (236, 58, 66), (255, 196, 176)
AMBER = (255, 166, 40)
PAINTS = ((206, 198, 186), (92, 98, 118), (168, 84, 62), (122, 120, 88), (58, 62, 80), (186, 150, 96))  # the other cars
PATH_COLORS = {UIStatus.DISENGAGED: ((128, 134, 146), (190, 196, 206)), UIStatus.OVERRIDE: ((222, 228, 236), (255, 255, 255))}
PATH_ON = ((0, 196, 178), (150, 255, 236))

# the world's colors: (at sunset, at night)
SKY_TOP, SKY_MID, HAZE = ((62, 40, 104), (6, 8, 26)), ((222, 96, 112), (26, 24, 66)), ((255, 190, 128), (74, 58, 116))
GROUND_FAR, GROUND_NEAR = ((206, 128, 108), (44, 38, 76)), ((84, 54, 78), (14, 16, 30))
HILLS_FAR, HILLS_NEAR, PALM = ((176, 84, 112), (40, 34, 78)), ((112, 58, 96), (24, 22, 50)), ((44, 28, 56), (8, 10, 22))
ROAD, ROAD_BAND, SHOULDER = ((66, 58, 76), (28, 30, 44)), ((72, 63, 82), (32, 34, 49)), ((108, 78, 90), (38, 38, 58))
SUN, LANE, EDGE = ((255, 232, 164), (214, 220, 240)), ((255, 228, 190), (255, 222, 178)), ((255, 170, 120), (255, 140, 104))

# chase camera: behind our car and a little above it, looking slightly down
CAM_HEIGHT, CAM_BACK = 3.1, 8.2  # m
CAM_PITCH, CAM_FOVY = 8.2, 54.0  # deg
CENTER_Y, CENTER_Y_PLAIN = 0.5, 0.41  # higher without the dashboard screen, clear of the gear letters
CAM_SWING = 0.09  # rad: how far it swings into a turn
STRAIGHT = 0.0004  # 1/m: steering less than this is only keeping the lane, the hills don't turn for it
ROAD_STEP = 4.5  # m
CAR_WIDTH = 1.85  # m
PATH_HALF = 0.72  # m
LANE_W = 3.7  # m: our lane as drawn, whatever its real width
REAR = tv.EGO_CENTER_X - tv.EGO_LEN / 2  # m: our tail
# the car ahead: shown even when the model is unsure of it, and a little while after it's lost
LEAD_PROB, LEAD_PROB_KEEP, LEAD_HOLD_S = 0.2, 0.1, 1.5
LEAD_FAR, LEAD_DRAWN_FAR = 120.0, 36.0  # m: counted no further than this, drawn no further than this
# the other cars' lanes: 0 ours, -1 the one to the left ...
LANE_LEAVE, LANE_LEAVE_S = 0.65, 0.6  # lanes away from the middle of its lane, this long: it changed lanes
LANE_SLIDE_S = 0.9  # s it takes to slide over
LANE_OFF = (2.8, 2.4)  # lanes from ours: further is off our road, not drawn (until it's back under the second)
ROOM_HOLD_S = 4.0  # s the road stays widened after a car was drawn beyond its edge
SAME_CAR = 6.0  # m: two cars this close in one lane are one car seen twice
PALM_EVERY, POST_EVERY, SCENERY_FAR = 26.0, 13.0, 150.0  # m
SCENERY_FADE = 30.0  # m: over this far they fade in at the end of the road
PALM_SPREAD = 9.0  # m: a palm stands up to this much past its even place
NIGHT_LIGHT = (12.0, 30.0)  # ui_state.light_sensor (0 dark to 100 bright): night below the first, sunset above the second
# the steady road. FIT_X: where along the model's lines it's measured; ROAD_X: where it's drawn (m ahead)
FIT_X, ROAD_X = np.arange(0.0, 73.0, 6.0), np.linspace(0.0, 190.0, 96)
FIT_W = 1.0 / (1.0 + FIT_X / 30.0)
MAX_CURVE = 0.008  # 1/m, drawn
PATH_SHIFT_X = 40.0  # m ahead: where a path to another lane has got there


def night_amount(light: float, now: float = 0.0) -> float:
  """1 for night, 0 for sunset; in between it stays what it is now, so passing street lights don't flicker the world."""
  return 1.0 if light < NIGHT_LIGHT[0] else 0.0 if light > NIGHT_LIGHT[1] else now


class Steady:
  """A value that stands still until the measurement is more than band away from it, then follows smoothly."""
  def __init__(self, rc: float, band: float, dt: float):
    self.k, self.band, self.x = dt / (rc + dt), band, None

  def update(self, v: float) -> float:
    if self.x is None:
      self.x = float(v)
    else:
      e = float(v) - self.x
      self.x += self.k * math.copysign(max(0.0, abs(e) - self.band), e)
    return self.x


class SteadyRoad:
  """The model's road as one rigid shape: a single curve that every line shares and a distance to the side for each line,
  each made steady. The model's own lines shake a little, each in its own way, with every picture."""
  def __init__(self, dt: float):
    self._curve = Steady(0.6, 0.00012, dt)  # the band is 0.15 m at 50 m
    self._lanes = [Steady(0.6, 0.12, dt) for _ in range(4)]
    self._probs = [Steady(0.6, 0.08, dt) for _ in range(4)]
    self._edges = [Steady(1.2, 0.5, dt) for _ in range(2)]
    self._shift = Steady(0.5, 0.4, dt)
    self._width = Steady(1.0, 0.1, dt)  # our lane's
    self.probs = np.zeros(4, dtype=np.float32)
    self.room = [0.0, 0.0]  # m as drawn, left and right: the road reaches at least this far, for the cars drawn on it
    self.moved = 0  # lanes we've moved to the right (_relabel())

  @property
  def width(self) -> float:
    """Our lane's real width, m."""
    return self._width.x or 3.6

  def lane(self) -> tuple[float, float]:
    """(middle, width) of our lane as drawn, m to the right of us. Without lane lines to go by it's around us."""
    left, right = self._lanes[1].x, self._lanes[2].x
    if left is None or right is None or not 2.0 < right - left < 6.0:
      return 0.0, LANE_W
    k = LANE_W / self.width
    sure = self.lane_sure()
    return (left + right) / 2 * k * sure, LANE_W + ((right - left) * k - LANE_W) * sure

  def lane_sure(self) -> float:
    """0 to 1: how sure the model is of the lines on both sides of us."""
    return float(np.interp(min(self._probs[1].x or 0.0, self._probs[2].x or 0.0), (0.1, 0.4), (0.0, 1.0)))

  def bend(self, x: float) -> float:
    return (self._curve.x or 0.0) * x * x

  def edge(self, side: int) -> float:
    """How far to that side the road reaches as drawn, by what the model sees; 0 if unknown."""
    e = self._edges[(side + 1) // 2].x
    return 0.0 if e is None else side * e * LANE_W / self.width

  def lanes_beside(self) -> tuple[int, int]:
    """How many lanes there's road for to the left and right of ours, at least 1 and at most 2 (2 if unknown)."""
    out, (mid, _) = [], self.lane()
    mid *= self.width / LANE_W
    for side, e in zip((-1, 1), self._edges, strict=True):
      out.append(2 if e.x is None else min(2, max(1, round((side * (e.x - mid)) / self.width - 0.5))))
    return out[0], out[1]

  def update(self, path: np.ndarray, lanes: list[np.ndarray], probs, edges: list[np.ndarray], stds):
    at = lambda ln: np.interp(FIT_X, ln[:, 0], ln[:, 1])
    lane_y = [at(ln) if ln.shape[0] >= 2 else None for ln in lanes]
    edge_y = [at(e) if e.shape[0] >= 2 else None for e in edges]
    probs = [float(probs[i]) if i < len(probs) and lane_y[i] is not None else 0.0 for i in range(4)]
    sure = [(y, p) for y, p in zip(lane_y, probs, strict=True) if p > 0.2]
    sure += [(y, 0.3) for i, y in enumerate(edge_y) if y is not None and i < len(stds) and stds[i] < 0.6]
    if not sure and path.shape[0] >= 2 and path[-1, 0] > FIT_X[-1]:  # no lines to go by
      sure.append((at(path), 1.0))
    # one heading and one curve for all of them, least squares, each line with its own distance to the side
    heading = curve = 0.0
    if sure:
      w = np.array([p for _, p in sure])
      y = (w[:, None] * np.array([y for y, _ in sure])).sum(axis=0) / w.sum()
      c2, heading, _ = np.polyfit(FIT_X, y, 2, w=np.sqrt(FIT_W))
      curve = float(c2)
      self._curve.update(min(MAX_CURVE, max(-MAX_CURVE, curve)))
    bend = heading * FIT_X + curve * FIT_X ** 2
    side = lambda y: float(np.mean((y - bend)[:4]))  # over the first 18 m

    want = [side(y) if y is not None else None for y in lane_y]
    self._relabel(want)
    for i, y in enumerate(want):
      if y is not None and (probs[i] > 0.2 or self._lanes[i].x is None):
        self._lanes[i].update(y)
      self._probs[i].update(probs[i])
    if want[1] is not None and want[2] is not None and min(probs[1], probs[2]) > 0.3:
      self._width.update(min(4.6, max(2.6, want[2] - want[1])))
    self.probs = np.array([p.x for p in self._probs], dtype=np.float32)
    for i, y in enumerate(edge_y):
      if y is not None and (self._edges[i].x is None or (i < len(stds) and stds[i] < 1.0)):
        self._edges[i].update(side(y))
    if path.shape[0] >= 2:
      x = min(PATH_SHIFT_X, float(path[-1, 0]))  # a path to the side of where the road goes: a lane change
      self._shift.update(float(np.interp(x, path[:, 0], path[:, 1])) - heading * x - curve * x * x if x > 15.0 else 0.0)

  def _relabel(self, want: list):
    """Once we're over a line the model counts its lines from our new lane: ours move along, so nothing on screen jumps."""
    now = [s.x for s in self._lanes]
    if any(v is None for v in want + now):
      return
    cost = {k: abs(want[1] - now[1 + k]) + abs(want[2] - now[2 + k]) for k in (-1, 0, 1)}
    k = min(cost, key=cost.get)
    if k == 0 or cost[k] > cost[0] - 1.5:
      return
    self.moved += k
    probs = [s.x for s in self._probs]
    for i in range(4):
      self._lanes[i].x = now[i + k] if 0 <= i + k < 4 else want[i]
      self._probs[i].x = probs[i + k] if 0 <= i + k < 4 else 0.0

  def lines(self) -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
    """(road edges, lane lines, path) to draw, each (n, 2): x ahead, y to the right; empty if never seen. All of it is
    drawn so much narrower or wider that our lane is LANE_W."""
    bend, k = self.bend(ROAD_X), LANE_W / self.width
    line = lambda y: np.column_stack((ROAD_X, bend + y * k)).astype(np.float32) if y is not None else np.zeros((0, 2), dtype=np.float32)
    shown = [s.x for s, p in zip(self._lanes, self._probs, strict=True) if s.x is not None and (p.x or 0.0) > 0.2]
    edges = []
    for side, e, room in zip((-1, 1), self._edges, self.room, strict=True):  # the road is at least as wide as the lines on it
      edges.append(line(None if e.x is None else side * max([side * e.x, 2.0] + [side * y + 0.3 for y in shown] + [room / k])))
    t = np.clip(ROAD_X / PATH_SHIFT_X, 0.0, 1.0)
    return edges, [line(s.x) for s in self._lanes], line((self._shift.x or 0.0) * t * t * (3 - 2 * t))


LINE_STEPS = np.linspace(0.0, 1.0, 30)


def closing_glow(d_rel: float, v_rel: float, v_ego: float) -> float:
  """0 to 1: how strongly the car ahead glows amber, from how fast we close in and how small the gap is."""
  closing = np.interp(-v_rel, (0.5, 6.0), (0.0, 1.0))
  gap = np.interp(d_rel / max(v_ego, 3.0), (0.6, 1.2), (0.6, 0.0))
  return float(max(closing, gap if v_ego > 1.0 else 0.0))


def path_colors(status) -> tuple[tuple, tuple]:
  return PATH_COLORS.get(status, PATH_ON)


def _mix(a, b, k: float):
  return tuple(int(x + (y - x) * k) for x, y in zip(a, b, strict=True))


def _rgba(rgb, alpha: float = 1.0) -> rl.Color:
  return rl.Color(*rgb, int(255 * min(1.0, max(0.0, alpha))))


def _packed(rgb) -> np.ndarray:
  """(..., 3) colors, opaque, as rl.cpu.triangles takes them."""
  c = np.clip(np.asarray(rgb), 0, 255).astype(np.uint32)
  return c[..., 0] | c[..., 1] << 8 | c[..., 2] << 16 | np.uint32(255 << 24)


def _draw_list(pts: np.ndarray, colors: np.ndarray):
  if len(pts):
    rl.cpu.target_raylib()
    rl.cpu.triangles(np.ascontiguousarray(pts, dtype=np.float32), np.ascontiguousarray(colors, dtype=np.uint32), rl.cpu.TRIANGLE_LIST)


@functools.lru_cache(maxsize=256)
def _strip_pieces(n: int, dashed: bool) -> np.ndarray:
  """The corners of a strip's pieces (two triangles each) among its n left points and then its n right points."""
  i = np.arange(0, n - 1, 2 if dashed else 1)
  return np.column_stack((i, i + 1, n + i, n + i, i + 1, n + i + 1))


def pack_shapes(shapes) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
  """(polygon, rgb, alpha) shapes as one list of triangles, so a whole car is a single draw: points, rgb, alpha per corner."""
  pts, rgbs, alphas = [], [], []
  for p, rgb, a in shapes:
    n = len(p) - 2
    tri = np.empty((n * 3, 2), dtype=np.float32)
    tri[0::3], tri[1::3], tri[2::3] = p[0], p[1:-1], p[2:]
    pts.append(tri)
    rgbs.append(np.full(n * 3, rgb[0] | rgb[1] << 8 | rgb[2] << 16, dtype=np.uint32))
    alphas.append(np.full(n * 3, a, dtype=np.float32))
  return np.concatenate(pts), np.concatenate(rgbs), np.concatenate(alphas)


def _oval(x, y, rx, ry, n=20) -> np.ndarray:
  a = np.linspace(0, 2 * math.pi, n, endpoint=False)
  return np.column_stack((x + rx * np.cos(a), y + ry * np.sin(a)))


def _mirror(pts) -> np.ndarray:
  """A shape from its right half, bottom to top."""
  p = np.asarray(pts, dtype=float)
  return np.vstack((p, (p * (-1, 1))[::-1]))


def comet_shapes(roll: float = 0.0, lift: float = 0.0, brake: float = 0.0) -> list:
  """The Comet from behind, as (polygon, rgb, alpha) back to front, every polygon convex. One unit is its width; x right,
  y up from the road under its middle. roll (rad) leans the body over its wheels, lift raises its tail."""
  out = []
  c, s = math.cos(roll), math.sin(roll)

  def add(p, rgb, a=1.0, body=True):
    p = np.asarray(p, dtype=float)
    if body:
      x, y = p[:, 0], p[:, 1] - 0.12
      p = np.column_stack((x * c + y * s, -x * s + y * c + 0.12 + lift))
    out.append((p, rgb, a))

  add(_oval(0, 0.015, 0.6, 0.065, 28), (0, 0, 0), 0.28, body=False)
  add(_oval(0, 0.02, 0.53, 0.045, 28), (0, 0, 0), 0.4, body=False)
  add(_oval(0, -0.02, 0.46, 0.035, 24), LIGHT, 0.12 + 0.3 * brake, body=False)  # the tail light on the road
  for side in (-1, 1):
    add(_mirror([(0.085, 0.0), (0.1, 0.03), (0.1, 0.24)]) + (side * 0.385, 0), TIRE, body=False)
  # tail: wide hips over a dark diffuser
  add(_mirror([(0.39, 0.07), (0.46, 0.13), (0.46, 0.22)]), DARK)
  add(_mirror([(0.45, 0.16), (0.5, 0.21), (0.505, 0.3), (0.47, 0.385), (0.38, 0.43)]), TEAL_LO)
  add(_mirror([(0.46, 0.215), (0.495, 0.25), (0.495, 0.305), (0.46, 0.38), (0.37, 0.425)]), TEAL)
  add(_mirror([(0.472, 0.352), (0.455, 0.385), (0.37, 0.425)]), TEAL_HI, 0.55)
  # cabin: roof seen from a little above, pillars, then the louvred window
  add(_mirror([(0.335, 0.42), (0.225, 0.63), (0.17, 0.7)]), TEAL)
  add(_mirror([(0.222, 0.632), (0.168, 0.7)]), TEAL_HI, 0.8)
  add(_mirror([(0.285, 0.435), (0.2, 0.618)]), GLASS)
  for i in range(4):  # louvres, each a lit front edge
    y = 0.46 + 0.04 * i
    half = 0.285 - (y - 0.435) * 0.465 - 0.012
    add(_mirror([(half, y), (half - 0.008, y + 0.016)]), GLASS_HI, 0.85)
  # the stripe: over the roof and down the tail, off center to the right
  for (x0, x1, y0), (x2, x3, y1) in (((0.085, 0.145, 0.632), (0.066, 0.113, 0.7)), ((0.135, 0.225, 0.335), (0.12, 0.2, 0.425))):
    add([(x0, y0), (x1, y0), (x3, y1), (x2, y1)], COPPER)
    add([(x0, y0), (x0 + 0.012, y0), (x2 + 0.01, y1), (x2, y1)], COPPER_HI)
  # a ducktail lip
  add(_mirror([(0.395, 0.41), (0.375, 0.452)]), TEAL_HI)
  add(_mirror([(0.4, 0.4), (0.395, 0.415)]), TEAL_LO)
  # the tail light: thin in the middle, flaring to the corners
  add(_mirror([(0.47, 0.258), (0.485, 0.285), (0.465, 0.33)]), (10, 22, 28), 0.9)
  if brake > 0.02:
    for grow, a in ((0.05, 0.14), (0.025, 0.24)):
      add(_mirror([(0.47, 0.262 - grow), (0.49 + grow, 0.29), (0.47, 0.322 + grow)]), LIGHT, a * brake)
  red, core = _mix((176, 30, 44), LIGHT, 0.35 + 0.65 * brake), _mix((255, 120, 110), LIGHT_HOT, brake)
  for side in (-1, 1):
    add(np.array([(0.0, 0.289), (0.46, 0.266), (0.478, 0.29), (0.458, 0.322), (0.0, 0.299)]) * (side, 1), red)
    add(np.array([(0.12, 0.2925), (0.45, 0.283), (0.462, 0.292), (0.447, 0.304), (0.12, 0.2955)]) * (side, 1), core, 0.6 + 0.4 * brake)
  # diffuser fins and twin copper tailpipes
  for x in (-0.24, -0.12, 0.0, 0.12, 0.24):
    add([(x - 0.006, 0.08), (x + 0.006, 0.08), (x + 0.006, 0.16), (x - 0.006, 0.16)], (46, 54, 64))
  for x in (-0.055, 0.055):
    add(_oval(x, 0.125, 0.036, 0.03, 16), COPPER)
    add(_oval(x, 0.125, 0.024, 0.02, 14), (8, 8, 10))
  return out


@functools.lru_cache(maxsize=256)
def _comet(roll: int, lift: int, brake: int):
  return pack_shapes(comet_shapes(roll / 400, lift / 500, brake / 10))


def _palm() -> np.ndarray:
  """A palm as triangles, (3 n, 2) in m: x right, y up from its foot."""
  tris = []
  ys = np.linspace(0.0, 6.6, 5)
  xs, half = 0.018 * ys ** 2, np.linspace(0.2, 0.1, 5)
  for i in range(4):
    a, b = (xs[i] - half[i], ys[i]), (xs[i] + half[i], ys[i])
    c, d = (xs[i + 1] + half[i + 1], ys[i + 1]), (xs[i + 1] - half[i + 1], ys[i + 1])
    tris += [a, b, c, a, c, d]
  top = np.array([xs[-1], ys[-1]])
  for deg, length in ((168, 2.6), (140, 2.5), (108, 2.1), (72, 2.1), (40, 2.5), (12, 2.6), (-18, 2.0), (198, 2.0)):
    way = np.array([math.cos(math.radians(deg)), math.sin(math.radians(deg))])
    bend, tip = top + way * length * 0.55 + (0, 0.25), top + way * length - (0, 0.75)
    side = np.array([-way[1], way[0]]) * 0.26
    tris += [top, bend + side, bend - side, bend + side, tip, bend - side]
  return np.array(tris, dtype=np.float32)


def car_template(length: float, width: float, height: float, body: str) -> tuple:
  """Another car, low-poly, in local world axes (x right, y up, z backward) around its middle: triangles (n, 3, 3), their
  normals, color keys and shading. In drawing order: each part covers the ones before it, seen from behind and above."""
  tris, normals, keys = [], [], []
  hw, hl = width / 2, length / 2

  def add(poly, normal, key):
    p, n = np.array(poly, dtype=float), np.array(normal, dtype=float)
    for i in range(1, len(p) - 1):
      tris.append((p[0], p[i], p[i + 1]))
      normals.append(n / np.linalg.norm(n))
      keys.append(key)

  for s in (-1, 1):  # tires, from behind
    x0, x1 = s * (hw - 0.3), s * (hw - 0.04)
    add([(x0, 0, hl - 0.5), (x1, 0, hl - 0.5), (x1, 0.45, hl - 0.5), (x0, 0.45, hl - 0.5)], (0, 0, 1), TIRE)
  belt = 0.62 * height if body == 'suv' else 0.64 * height
  tail, nose = hl, -hl
  # the body: rear (a dark bumper below), the deck, then the sides with their wheels
  add([(-hw, 0.55, tail), (hw, 0.55, tail), (hw * 0.95, belt, tail - 0.08), (-hw * 0.95, belt, tail - 0.08)], (0, 0.1, 1), 'paint')
  add([(-hw * 0.97, 0.26, tail), (hw * 0.97, 0.26, tail), (hw, 0.55, tail), (-hw, 0.55, tail)], (0, -0.1, 1), DARK)
  add([(-hw * 0.95, belt, tail - 0.08), (hw * 0.95, belt, tail - 0.08), (hw * 0.9, belt - 0.06, nose + 0.1), (-hw * 0.9, belt - 0.06, nose + 0.1)], (0, 1, 0), 'paint')
  for s in (-1, 1):
    add([(s * hw, 0.26, tail), (s * hw, 0.26, nose), (s * hw, 0.55, nose), (s * hw, 0.55, tail)], (s, 0, 0), DARK)
    add([(s * hw, 0.55, tail), (s * hw, 0.55, nose), (s * hw * 0.9, belt - 0.06, nose + 0.1), (s * hw * 0.95, belt, tail - 0.08)], (s, 0.15, 0), 'paint')
    for z in (hl - 0.85, -hl + 0.85):
      ring = np.radians(np.arange(0, 360, 36))
      for rad, key in ((0.35, TIRE), (0.2, 'rim')):
        add([(s * (hw + 0.01), 0.34 + rad * math.sin(a), z + rad * math.cos(a)) for a in ring], (s, 0, 0), key)
  # tail lights, wrapping the corners, and a plate
  for s in (-1, 1):
    lo, hi = belt - 0.26, belt - 0.09
    add([(s * hw * 0.55, lo, tail), (s * hw * 0.97, lo, tail), (s * hw * 0.95, hi, tail - 0.05), (s * hw * 0.6, hi, tail - 0.05)], (0, 0, 1), 'brake')
  add([(-0.2, 0.6, tail + 0.01), (0.2, 0.6, tail + 0.01), (0.2, 0.72, tail), (-0.2, 0.72, tail)], (0, 0, 1), 'rim')
  # the cabin, narrower at the top: (z at the bottom rear, top rear, top front, bottom front)
  zs = {'sedan': (hl - 0.75, hl - 1.5, -0.35, -1.15), 'suv': (hl - 0.12, hl - 0.5, -0.45, -1.25), 'hatch': (hl - 0.12, hl - 0.75, -0.35, -1.1)}[body]
  bot, top = hw * 0.9, hw * 0.7
  faces = [([(-bot, belt, zs[0]), (bot, belt, zs[0]), (top, height, zs[1]), (-top, height, zs[1])], (0, zs[0] - zs[1], height - belt))]
  faces += [([(s * bot, belt, zs[0]), (s * bot, belt, zs[3]), (s * top, height, zs[2]), (s * top, height, zs[1])], (s * (height - belt), bot - top, 0)) for s in (-1, 1)]
  for poly, n in faces:
    q = np.array(poly)
    add(q, n, 'paint')
    c = q.mean(axis=0)
    add(c + (q - c) * (0.86, 0.74, 0.86), n, GLASS)
  add([(-top, height, zs[1]), (top, height, zs[1]), (top, height, zs[2]), (-top, height, zs[2])], (0, 1, 0), 'paint')
  normals = np.array(normals)
  shade = 0.62 + 0.38 * np.clip(normals @ tv.LIGHT, 0.0, 1.0)
  return np.array(tris), normals, keys, shade


def roadside(every: float, spread: float, driven: float) -> tuple[np.ndarray, ...]:
  """What stands beside the road now that we've driven that many m, far to near, left and right in turn: each one's number
  (it keeps it as we pass), side (-1, 1), own random 0 to 1, and m ahead of us."""
  first, last = math.floor((driven - spread - tv.BEHIND) / every), math.floor((driven + SCENERY_FAR) / every)
  n = np.repeat(np.arange(last, first - 1, -1), 2)
  side = np.tile((-1.0, 1.0), len(n) // 2)
  own = (np.sin((n % 9973) * 12.9898 + side * 4.1) * 43758.5453) % 1.0
  return n, side, own, n * every + own * spread - driven


PALM_SHAPE = _palm()
POST_SHAPE = np.array([(-0.06, 0), (0.06, 0), (0.06, 0.95), (-0.06, 0), (0.06, 0.95), (-0.06, 0.95),
                       (-0.06, 0.68), (0.06, 0.68), (0.06, 0.88), (-0.06, 0.68), (0.06, 0.88), (-0.06, 0.88)], dtype=np.float32)


class SunsetDrive(tv.TopView):
  DIST_SCALE, DIST_BLEND = 0.36, 9.0  # the cars ahead closer than they are, so they're big enough to see from this low
  PATH_WHEN_OFF = True  # in grey
  LEAD_JUMP = 30.0

  def __init__(self):
    super().__init__(comma_lines=True)
    self._cars = {}
    for body in tv.SHELL_SIZE:
      tris, normals, keys, shade = car_template(*tv.SHELL_SIZE[body], body)
      paint, lamp = (np.array([k == want for k in keys]) for want in ('paint', 'brake'))
      fixed = np.array([(96, 100, 110) if k == 'rim' else k if isinstance(k, tuple) else (0, 0, 0) for k in keys], dtype=np.float32)
      self._cars[body] = tris, normals, shade.astype(np.float32)[:, None], paint[:, None], lamp[:, None], fixed
    dt = 1 / gui_app.target_fps
    self._night = FirstOrderFilter(0.0, 1.5, dt, initialized=False)
    self._is_night = 0.0
    self._road = SteadyRoad(dt)
    self._lead_x = FirstOrderFilter(0.0, 0.4, dt, initialized=False)  # calmer: an unsure lead's distance jumps about
    self._lead_last: tuple | None = None
    self._lead_seen = -1e9
    self._moved = 0
    self._room = [FirstOrderFilter(0.0, 0.5, dt) for _ in range(2)]
    self._room_want, self._room_until = [0.0, 0.0], [-1e9, -1e9]
    self._dt = dt
    self._path_end = FirstOrderFilter(0.0, 0.5, dt, initialized=False)
    self._roll, self._lift = FirstOrderFilter(0.0, 0.35, dt), FirstOrderFilter(0.0, 0.25, dt)
    self._brake, self._glow = FirstOrderFilter(0.0, 0.08, dt), FirstOrderFilter(0.0, 0.3, dt)
    self._swing, self._turn = FirstOrderFilter(0.0, 0.5, dt), FirstOrderFilter(0.0, 0.4, dt)
    self._heading = 0.0
    self._drawn_at: float | None = None
    self._horizon = 0.0

  def _new_look(self) -> tuple:
    return self._rng.choice(PAINTS), super()._new_look()[1]

  def _c(self, pair) -> tuple[int, int, int]:
    return _mix(*pair, self._night.x)

  def _fog(self, rgb, a: float, depth: float) -> rl.Color:
    t = min(1.0, max(0.0, (depth - tv.FOG_NEAR) / (tv.FOG_FAR - tv.FOG_NEAR)))
    return _rgba(_mix(rgb, self._c(GROUND_FAR), t), a)

  def prepare(self, rect: rl.Rectangle):
    driven = self._odometer
    super().prepare(rect)
    now = rl.get_time()  # by the clock, not by counting pictures: some take longer, and the scenery would stutter
    dt = min(0.2, max(0.0, now - self._drawn_at)) if self._drawn_at is not None else 0.0
    self._drawn_at = now
    sm = ui_state.sm
    cs, cc = sm['carState'], sm['carControl']
    v_ego, curvature = max(0.0, cs.vEgo), sm['controlsState'].curvature  # positive: to the right
    self._odometer = driven + v_ego * dt
    if ui_state.light_sensor >= 0:
      self._is_night = night_amount(ui_state.light_sensor, self._is_night)
    self._night.update(self._is_night)
    if self._path.shape[0] >= 2:
      self._road.update(self._path, self._lanes, self._lane_probs, self._edges, self._edge_stds)
    self._swing.update(min(CAM_SWING, max(-CAM_SWING, self._road.bend(22.0) / 22.0 * 0.5)))
    turn = self._turn.update(math.copysign(max(0.0, abs(curvature) - STRAIGHT), curvature))
    self._heading = (self._heading + v_ego * turn * dt) % (2 * math.pi)
    self._roll.update(float(np.clip(-v_ego ** 2 * curvature * 0.016, -0.055, 0.055)))  # the body leans out of a turn
    self._lift.update(float(np.clip(-cs.aEgo * 0.006, -0.012, 0.022)))
    self._brake.update(1.0 if cs.brakePressed or (cc.longActive and cc.actuators.accel < -0.5) else 0.0)
    lead = sm['radarState'].leadOne if sm.valid['radarState'] else None
    self._glow.update(closing_glow(lead.dRel, lead.vRel, v_ego) if lead is not None and lead.present else 0.0)

  def aim(self, rect: rl.Rectangle):
    """Places the camera: behind our car, swinging a little into turns."""
    yaw, pitch = self._swing.x, math.radians(CAM_PITCH)
    way = np.array([math.sin(yaw) * math.cos(pitch), -math.sin(pitch), -math.cos(yaw) * math.cos(pitch)])
    eye = tv._wp(tv.EGO_CENTER_X - CAM_BACK * math.cos(yaw), -CAM_BACK * math.sin(yaw), CAM_HEIGHT)
    self._cam = tv._Camera(eye, eye + way, CAM_FOVY, rect, CENTER_Y if ui_state.cluster_ui else CENTER_Y_PLAIN)
    self._horizon = self._cam.cy - self._cam.focal * math.tan(pitch)

  def backdrop_key(self) -> tuple:
    """All that the still part of the picture is made of: the same key, the same pixels (left and right of the sun)."""
    colors = tuple(self._c(p) for p in (SKY_TOP, SKY_MID, HAZE, HILLS_FAR, HILLS_NEAR, GROUND_FAR, GROUND_NEAR))
    return colors, round(self._horizon, 2), self._cam.cx

  def draw(self, rect: rl.Rectangle, holes=()):
    """`holes`: parts covered by the dashboard's panels later, where sky and ground needn't be drawn (still_panels.py)."""
    self.aim(rect)
    self.draw_backdrop(rect, holes, self._swing.x, self._heading)
    self._draw_scene()
    self._draw_stop_sign_badge(rect)

  # --- where the other cars are drawn
  def _camera_lead(self) -> tuple[float, float, float] | None:
    """The car ahead, also when the model is unsure of it: from the model, or what openpilot follows, or for a moment
    where it was last."""
    sm = ui_state.sm
    if str(sm['carState'].gearShifter) == 'park':
      return super()._camera_lead()
    now, seen = rl.get_time(), None
    leads = sm['modelV2'].leadsV3
    lead = leads[0] if len(leads) else None
    if lead is not None and len(lead.x) and lead.x[0] > 0.0 and lead.prob > (LEAD_PROB_KEEP if self._lead_last else LEAD_PROB):
      seen = float(lead.x[0]), float(lead.y[0]) + self._camera_offset, float(lead.a[0]) if len(lead.a) else 0.0
    elif sm.valid['radarState'] and sm['radarState'].leadOne.present:
      one = sm['radarState'].leadOne
      seen = float(one.dRel), -float(one.yRel), float(one.aLeadK)
    if seen is not None:
      self._lead_last, self._lead_seen = (min(seen[0], LEAD_FAR), *seen[1:]), now
    elif now - self._lead_seen > LEAD_HOLD_S:
      self._lead_last = None
    return self._lead_last

  def _lane_of(self, x: float, y: float) -> float:
    """How many lanes to the right of the middle of ours a car is, by the model's own lines out there."""
    at = lambda ln: float(np.interp(x, ln[:, 0], ln[:, 1]))
    left, right, probs = self._lanes[1], self._lanes[2], self._lane_probs
    if min(left.shape[0], right.shape[0]) >= 2 and len(probs) > 2 and min(probs[1], probs[2]) > 0.3:
      mid = (at(left) + at(right)) / 2
    else:
      mid = at(self._path) if self._path.shape[0] >= 2 else 0.0
    return (y - mid) / self._road.width

  def _pick_cars(self, cars: list[tuple]) -> list[tuple]:
    """Gives every car a lane, and leaves out those off our road and a car seen twice."""
    moved, self._moved = self._road.moved - self._moved, self._road.moved
    if moved:  # we're in another lane now: the others stay where they are on the road
      for car in (*self._objects.values(), self._lead_slot):
        if 'lane' in car:
          car['lane'], car['at'] = car['lane'] - moved, car['at'] - moved
    if str(ui_state.sm['carState'].gearShifter) == 'park':
      return cars
    left, right = self._road.lanes_beside()
    now, taken, out = rl.get_time(), [], []
    for x, y, look, a, is_lead, born, car in sorted(cars, key=lambda c: (not c[4], c[0])):  # the lead first, then near to far
      lane = 0.0 if is_lead else self._lane_of(x, y)
      if 'lane' not in car:
        car['lane'] = round(lane)
        car['at'], car['left'], car['off'], car['twice'] = float(car['lane']), None, False, False
        car['show'] = FirstOrderFilter(1.0, 0.15, self._dt)
      if is_lead:
        car['lane'], car['left'] = 0, None
      elif abs(lane - car['lane']) <= LANE_LEAVE:
        car['left'] = None
      elif car['left'] is None:
        car['left'] = now
      elif now - car['left'] >= LANE_LEAVE_S:
        car['lane'], car['left'] = round(lane), None
      car['off'] = abs(lane) > LANE_OFF[1 if car['off'] else 0]
      drawn = min(right, max(-left, car['lane']))
      step = self._dt / LANE_SLIDE_S
      car['at'] += min(step, max(-step, drawn - car['at']))
      near = SAME_CAR * (1.4 if car['twice'] else 1.0)
      car['twice'] = any(lane2 == drawn and abs(x - x2) < max(near, 0.25 * x2 if lead2 else 0.0) for x2, lane2, lead2 in taken)
      hide = car['off'] or car['twice']
      if not hide:
        taken.append((x, drawn, is_lead))
      shown = car['show'].update(0.0 if hide else 1.0)
      if shown > 0.02:
        out.append((x, y, look, a * shown, is_lead, born, car))
    self._make_room([lane for _, lane, _ in taken], now)
    return out

  def _make_room(self, lanes: list[int], now: float):
    """Widens the road where a car is in a lane the model sees no road for, so it isn't drawn on the edge."""
    mid, width = self._road.lane()
    for i, side in enumerate((-1, 1)):
      most = max([side * lane for lane in lanes] + [0])
      need = side * mid + (most + 0.5) * width + 0.3 if most else 0.0
      if need >= self._room_want[i] - 0.5 and most:
        self._room_want[i], self._room_until[i] = need, now + ROOM_HOLD_S
      elif now > self._room_until[i]:
        self._room_want[i] = need
      edge = self._road.edge(side)
      self._road.room[i] = self._room[i].update(max(self._room_want[i], edge)) if edge else 0.0

  def _place_car(self, x: float, y: float, car: dict, is_lead: bool, to_display) -> tuple[float, float]:
    x_d, y_d = to_display(x, y)
    if str(ui_state.sm['carState'].gearShifter) == 'park' or 'at' not in car:
      return x_d, y_d
    if is_lead:
      x_d = min(LEAD_DRAWN_FAR, max(x_d, tv.EGO_CENTER_X + tv.CAR_LEN / 2 + tv.MIN_DISPLAY_GAP))
    mid, width = self._road.lane()
    return x_d, self._road.bend(max(0.0, x_d)) + mid + car['at'] * width

  def _drawn_road(self) -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
    return self._road.lines()

  # --- scenery
  def draw_backdrop(self, rect: rl.Rectangle, holes=(), swing: float = 0.0, heading: float = 0.0):
    """Sky, sun, hills and ground. The hills turn with us, but behind the dashboard's dark panels, kept as ready pictures
    (still_panels.py), they're drawn once, without swing and heading, and stand still."""
    x0, x1, hor = rect.x, rect.x + rect.width, round(self._horizon)
    top, mid, haze = _rgba(self._c(SKY_TOP)), _rgba(self._c(SKY_MID)), _rgba(self._c(HAZE))
    knee = round(rect.y + (hor - rect.y) * 0.62)
    far, near = _rgba(self._c(GROUND_FAR)), _rgba(self._c(GROUND_NEAR))
    low = round(hor + (rect.y + rect.height - hor) * 0.45)
    for y0, y1, a, b in ((rect.y, knee, top, mid), (knee, hor, mid, haze)):
      gradient(x0, y0, x1, y1, a, b, holes)
    night, focal = self._night.x, self._cam.focal
    # the sun ahead of us, sinking, cut by bands of haze; at night a small pale moon higher up
    sx, r = self._cam.cx - focal * math.tan(swing), rect.height * (0.135 - 0.095 * night)
    sy = hor - r * (0.62 + 3.0 * night)
    tv._fan2d(_oval(sx, sy, r * 1.3, r * 1.3, 32), _rgba(self._c(SUN), 0.16))
    tv._fan2d(_oval(sx, sy, r, r, 40), _rgba(self._c(SUN)))
    if night < 0.95:
      for k in range(4):
        y = sy + r * (0.02 + 0.19 * k)
        half, h = math.sqrt(max(0.0, 1 - ((y - sy) / r) ** 2)) * r + 2, r * (0.03 + 0.015 * k)
        c = _mix(self._c(SKY_MID), self._c(HAZE), min(1.0, max(0.0, (y - knee) / max(1, hor - knee))))
        rl.draw_rectangle_rec(rl.Rectangle(sx - half, y, 2 * half, h), _rgba(c, 1.0 - night))
    # two rows of hills that turn with us
    xs = np.linspace(x0, x1, 49)
    ang = np.arctan((xs - self._cam.cx) / focal) + swing + heading
    for pair, tall, waves in ((HILLS_FAR, 0.085, ((5, 0.3), (11, 2.1), (23, 4.0))), (HILLS_NEAR, 0.045, ((7, 1.2), (17, 0.4), (31, 3.0)))):
      up = sum(np.sin(k * ang + p) / (i + 1.4) for i, (k, p) in enumerate(waves))
      ys = hor - rect.height * tall * np.clip(0.55 + 0.4 * up, 0.08, 1.3)
      tv._strip2d(np.column_stack((xs, ys)), np.column_stack((xs, np.full(xs.size, hor + 1.0))), _rgba(self._c(pair)))
    # the ground last, over the part of the sun that has set
    for y0, y1, a, b in ((hor, low, far, near), (low, rect.y + rect.height, near, near)):
      gradient(x0, y0, x1, y1, a, b, holes)

  def _draw_roadside(self, edges: list[np.ndarray]):
    """Palms and reflector posts beside the road, going by as we drive. All in one draw, far to near."""
    if any(e.shape[0] < 2 for e in edges):
      return
    for shape, every, spread, off in ((POST_SHAPE, POST_EVERY, 0.0, 1.6), (PALM_SHAPE, PALM_EVERY, PALM_SPREAD, 5.0)):
      palm = shape is PALM_SHAPE
      n, side, own, xs = roadside(every, spread, self._odometer)
      left, right = (np.interp(xs, e[:, 0], e[:, 1]) for e in edges)
      ys = np.where(side < 0, left, right) + side * (off + (own * 5.0 if palm else 0.0))
      scr, z = self._cam.project(np.column_stack((ys, np.zeros(xs.size), -xs)))
      px = self._cam.focal / np.maximum(z, 0.1)
      show = (z > 3.0) & (np.abs(scr[:, 0] - self._cam.cx) < self._cam.cx + 3 * px)
      scr, z, px, n, side, own, xs = scr[show], z[show], px[show], n[show], side[show], own[show], xs[show]
      k = px * ((0.8 + 0.5 * own) if palm else 1.0)
      scale = np.column_stack((k * np.where(n % 3 > 0, side, -side), -k))
      pts = (scr[:, None, :] + shape[None] * scale[:, None, :]).reshape(-1, 2)
      fog = np.clip((z - 35.0) / 130.0, 0.0, 0.85)[:, None]
      haze = np.array(self._c(HAZE))
      colors = np.repeat(_packed(np.array(self._c(PALM)) * (1 - fog) + haze * fog), len(shape)).reshape(len(z), len(shape))
      if not palm:
        colors[:, 6:] = _packed(np.array(AMBER) * (1 - fog) + haze * fog)[:, None]
      seen = (255 * np.clip((SCENERY_FAR - xs) / SCENERY_FADE, 0.0, 1.0)).astype(np.uint32)[:, None]
      _draw_list(pts, ((colors & np.uint32(0xFFFFFF)) | seen << np.uint32(24)).reshape(-1))

  # --- the road
  def _draw_road(self, edges: list[np.ndarray], lanes: list[np.ndarray]):
    left, right = self._extend_back(edges[0]), self._extend_back(edges[1])
    if left.shape[0] >= 2 and right.shape[0] >= 2:
      # shoulder, road, shoulder side by side, each stretch a little lighter or darker than the next so our speed shows
      n = np.arange(math.floor((self._odometer - tv.BEHIND) / ROAD_STEP), math.ceil((self._odometer + 190.0) / ROAD_STEP) + 1)
      xs = np.clip(n * ROAD_STEP - self._odometer, -tv.BEHIND, 190.0)
      road = [self._c(ROAD if k else ROAD_BAND) for k in n[:-1] // 2 % 2]
      yl, yr = np.interp(xs, left[:, 0], left[:, 1]), np.interp(xs, right[:, 0], right[:, 1])
      self._strips([(xs, yl - 1.2, yl, self._c(SHOULDER), 1.0, None), (xs, yl, yr, road, 1.0, None), (xs, yr, yr + 1.2, self._c(SHOULDER), 1.0, None)])
    self._draw_roadside(edges)
    lines = []
    for edge in edges:
      e = self._extend_back(edge)
      if e.shape[0]:
        lines.append(self._line(e, 0.07, -tv.BEHIND, 140.0, self._c(EDGE), 0.5))
    for i, lane in enumerate(lanes):
      ln = self._extend_back(lane)
      prob = float(self._road.probs[i])
      if ln.shape[0] == 0 or prob < 0.05:
        continue
      ours = i in (1, 2)
      if ours:
        lines.append(self._line(ln, 0.08 + 0.16 * prob, -tv.BEHIND, 60.0, self._c(LANE), 0.22 * prob))
      lines.append(self._line(ln, self._line_half(prob), -tv.BEHIND, 120.0, self._c(LANE), 0.95 * min(1.0, prob * 1.4), None if ours else (12.0, 3.0)))
    self._strips(lines)

  def _line(self, line: np.ndarray, half: float, x0: float, x1: float, rgb, a: float, dash: tuple | None = None) -> tuple:
    """A strip half m to each side of line, for _strips. dash: (every, on) m, going by as we drive."""
    x1 = min(x1, float(line[-1, 0]))
    if dash is not None:
      every, on = dash
      starts = np.arange(math.floor((self._odometer + x0) / every), math.ceil((self._odometer + x1) / every)) * every - self._odometer
      xs = np.clip(np.column_stack((starts, starts + on)).reshape(-1), x0, x1)
    else:
      d0 = x0 - 2.5  # closer together near the camera, where a line bends most on the screen
      xs = d0 + 2.5 * (max(x1 - d0, 3.0) / 2.5) ** LINE_STEPS
    ys = np.interp(xs, line[:, 0], line[:, 1])
    return xs, ys - half, ys + half, rgb, a, dash

  def _strips(self, strips: list[tuple]):
    """Ground strips (xs, y left, y right, color or a list of one per piece, alpha, dash), in this order, all in one draw."""
    ahead, across, pieces, rgbs, alphas, at = [], [], [], [], [], 0
    for xs, yl, yr, rgb, a, dash in strips:
      n = len(xs)
      if n < 2 or a <= 0.01:
        continue
      ahead += (xs, xs)
      across += (yl, yr)
      p = _strip_pieces(n, dash is not None)
      pieces.append(p + at)
      rgbs += rgb if isinstance(rgb, list) else [rgb] * len(p)
      alphas += [int(255 * min(1.0, a))] * len(p)
      at += 2 * n
    if not pieces:
      return
    # tv._Camera.project for points on the ground, (y, 0, -x) in the world
    cam = self._cam
    eye, f, r, u = cam.eye, cam.f, cam.r, cam.u
    dx, dy, dz = np.concatenate(across) - eye[0], -eye[1], -np.concatenate(ahead) - eye[2]
    z = dx * f[0] + dy * f[1] + dz * f[2]
    k = cam.focal / np.maximum(z, 1e-6)
    scr = np.empty((len(z), 2), dtype=np.float32)
    scr[:, 0] = cam.cx + (dx * r[0] + dy * r[1] + dz * r[2]) * k
    scr[:, 1] = cam.cy - (dx * u[0] + dy * u[1] + dz * u[2]) * k
    pieces, rgb, alpha = np.concatenate(pieces), np.array(rgbs, dtype=np.float32), np.array(alphas, dtype=np.uint32)
    depth = z[pieces]
    ok = depth.min(axis=1) >= tv.NEAR
    if not ok.all():
      pieces, rgb, alpha, depth = pieces[ok], rgb[ok], alpha[ok], depth[ok]
    fog = np.clip((depth.mean(axis=1) - tv.FOG_NEAR) / (tv.FOG_FAR - tv.FOG_NEAR), 0.0, 1.0)[:, None]
    colors = (_packed(rgb * (1 - fog) + np.array(self._c(GROUND_FAR)) * fog) & np.uint32(0xFFFFFF)) | alpha << np.uint32(24)
    _draw_list(scr[pieces.reshape(-1)], np.repeat(colors, 6))

  def _draw_path(self, path: np.ndarray, end: float):
    main, light = path_colors(ui_state.status)
    start = REAR + 1.0
    end = min(end, self._path_end.update(end))  # the plan's length shakes; it never reaches into the car ahead
    if end <= start + 0.5:
      return
    path = self._extend_back(path)
    strips = [self._line(path, PATH_HALF, start, end, main, 0.5)]
    for side in (-1, 1):  # bright edges with a little glow outside
      edge = path + np.float32((0.0, side * PATH_HALF))
      strips += [self._line(edge, 0.16, start, end, main, 0.35), self._line(edge, 0.06, start, end, light, 0.95)]
    self._strips(strips)

  # --- cars
  def _draw_lead_glow(self, x_center: float, y: float, alpha: float, scale: float):
    glow = self._glow.x * alpha
    if glow < 0.02:
      return
    scr, z = self._cam.project(np.array([tv._wp(x_center - 2.0, y, 0.7)]))
    if z[0] < 2.0:
      return
    m = self._cam.focal / z[0] * scale
    for i in range(7):  # soft: many faint ovals
      tv._fan2d(_oval(scr[0, 0], scr[0, 1], m * (1.9 - 0.13 * i), m * (1.35 - 0.1 * i), 32), _rgba(AMBER, 0.12 * glow))

  def _draw_car(self, x_center: float, y: float, paint, alpha: float, brake: bool, scale: float = 1.0, body: str = 'sedan'):
    if body == 'ego':
      self._draw_comet(y)
      return
    tris, normals, shade, paints, lamps, fixed = self._cars[body]
    pts = tris * scale + tv._wp(x_center, y)
    visible = np.einsum('ij,ij->i', normals, self._cam.eye - pts[:, 0]) > 0
    pts = pts[visible]
    scr, z = self._cam.project(pts.reshape(-1, 3))
    if z.size == 0 or z.min() < 1.0:
      return
    night = self._night.x
    lamp = np.float32((255, 84, 70) if brake else _mix((168, 30, 38), (214, 44, 52), night))
    rgb = np.where(paints, np.float32(paint), fixed) * shade * (1.0 - 0.42 * night)
    up = (normals[:, 1:2] > 0.7) & paints  # what faces up catches the sky
    rgb = np.where(up, rgb * 0.8 + np.float32(self._c(HAZE)) * 0.2, rgb)
    rgb = np.where(lamps, lamp, rgb)
    a = np.uint32(int(255 * min(1.0, alpha / tv.SHELL_ALPHA)) << 24)
    _draw_list(scr, np.repeat((_packed(rgb[visible]) & np.uint32(0xFFFFFF)) | a, 3))

  def _shadow(self, x_center: float, y: float, alpha: float, scale: float = 1.0, length: float = tv.CAR_LEN):
    """One soft patch under the car, reaching back toward us: the sun is ahead. The Comet brings its own."""
    if x_center == tv.EGO_CENTER_X:
      return
    ang = np.radians(np.arange(0, 360, 24))
    ring = np.column_stack((1.12 * scale * np.cos(ang), np.zeros(ang.size), (length / 2 + 0.7) * scale * np.sin(ang) + 0.5))
    scr, z = self._cam.project(tv._wp(x_center, y) + ring)
    if z.min() >= 1.0:
      tv._fan2d(scr, rl.Color(0, 0, 0, int(105 * alpha)))

  def _draw_comet(self, y: float):
    scr, z = self._cam.project(np.array([tv._wp(REAR + 0.4, y - CAR_WIDTH / 2), tv._wp(REAR + 0.4, y + CAR_WIDTH / 2)]))
    if z.min() < tv.NEAR:
      return
    w = float(scr[1, 0] - scr[0, 0])
    pts, rgb, a = _comet(round(self._roll.x * 400), round(self._lift.x * 500), round(self._brake.x * 10))
    _draw_list(pts * np.float32((w, -w)) + scr.mean(axis=0).astype(np.float32), rgb | (a * 255).astype(np.uint32) << 24)
