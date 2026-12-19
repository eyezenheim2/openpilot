import numpy as np

from openpilot.selfdrive.ui.onroad import sunset_drive as sd
from openpilot.selfdrive.ui.ui_state import UIStatus


def convex(p):
  d = np.roll(p, -1, axis=0) - p
  d = d[np.hypot(d[:, 0], d[:, 1]) > 1e-9]
  n = np.roll(d, -1, axis=0)
  cross = d[:, 0] * n[:, 1] - d[:, 1] * n[:, 0]
  return (cross > -1e-9).all() or (cross < 1e-9).all()


def test_every_shape_draws_as_a_fan():
  for shapes in [sd.comet_shapes(r, lift, b) for r in (-0.055, 0, 0.055) for lift in (0, 0.02) for b in (0, 1)]:
    for i, (p, rgb, a) in enumerate(shapes):
      assert np.isfinite(p).all() and convex(p), i
      assert np.abs(p).max() < 1.1 and 0 <= a <= 1 and all(0 <= c <= 255 for c in rgb)


def test_the_wheels_stay_put_when_the_body_leans():
  flat, lean = sd.comet_shapes(), sd.comet_shapes(0.05, 0.02)
  assert all(np.array_equal(flat[i][0], lean[i][0]) for i in range(5)) and not np.array_equal(flat[6][0], lean[6][0])
  assert lean[8][0][:, 0].max() > 0  # leans right for a positive roll
  top = max(range(6, len(flat)), key=lambda i: flat[i][0][:, 1].max())
  assert lean[top][0][:, 0].mean() > flat[top][0][:, 0].mean()


def test_amber_only_when_closing_in():
  assert sd.closing_glow(60, 0, 25) == 0 and sd.closing_glow(60, 3, 25) == 0 and sd.closing_glow(3, 0, 0) == 0
  assert sd.closing_glow(60, -6, 25) == 1 and 0 < sd.closing_glow(60, -3, 25) < 1 and sd.closing_glow(20, 0, 25) > 0.3 and sd.closing_glow(32, 0, 24) == 0


def test_path_color_and_night():
  assert sd.path_colors(UIStatus.ENGAGED) == sd.path_colors(UIStatus.LAT_ONLY) == sd.PATH_ON
  assert len({sd.path_colors(s) for s in (UIStatus.ENGAGED, UIStatus.OVERRIDE, UIStatus.DISENGAGED)}) == 3
  assert sd.night_amount(5) == 1 and sd.night_amount(60, 1.0) == 0
  assert sd.night_amount(20, 0.0) == 0 and sd.night_amount(20, 1.0) == 1  # between the two: stays as it is


def test_a_car_packs_into_one_list_of_triangles():
  shapes = sd.comet_shapes(0.02, 0.01, 1.0)
  pts, rgb, a = sd.pack_shapes(shapes)
  assert len(pts) == len(rgb) == len(a) == 3 * sum(len(p) - 2 for p, _, _ in shapes)

  def area(tri):
    (x0, y0), (x1, y1), (x2, y2) = tri[:, 0].T, tri[:, 1].T, tri[:, 2].T
    return float(np.abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)).sum() / 2)
  whole = sum(abs(float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))) / 2 for p, _, _ in shapes)
  assert abs(area(pts.reshape(-1, 3, 2)) - whole) < 1e-4


def feed(road, curve=0.0, offs=(-5.4, -1.8, 1.8, 5.4), n=1, noise=0.0, shift=0.0, seed=0):
  rng, xs = np.random.default_rng(seed), np.linspace(0, 190, 33)
  out = []
  for _ in range(n):
    line = lambda y: np.column_stack((xs, curve * xs ** 2 + y + noise * rng.normal() * (1 + xs / 30))).astype(np.float32)
    path = line(0.0)
    path[:, 1] += shift * np.clip(xs / 40, 0, 1)
    road.update(path, [line(y) for y in offs], [0.6, 0.95, 0.95, 0.6], [line(-7.2), line(7.2)], [0.2, 0.2])
    out.append([ln.copy() for part in road.lines() for ln in (part if isinstance(part, list) else [part])])
  return out


def test_the_road_stands_still_when_the_model_shakes():
  frames = feed(sd.SteadyRoad(0.05), n=200, noise=0.03)
  moved = np.abs(np.diff(np.array([[ln[:31, 1] for ln in f] for f in frames[40:]]), axis=0))  # out to 60 m
  assert moved.max() < 0.02


def test_the_road_follows_a_real_bend():
  road = sd.SteadyRoad(0.05)
  feed(road, n=10)
  edges, lanes, path = feed(road, curve=0.002, n=80)[-1][:2], road.lines()[1], road.lines()[2]
  at50 = lambda ln: np.interp(50.0, ln[:, 0], ln[:, 1])
  assert abs(at50(path) - 5.0) < 0.7 and abs(at50(lanes[2]) - 6.8) < 0.7 and at50(edges[0]) < at50(lanes[0]) < at50(lanes[1])


def test_lines_do_not_jump_in_a_lane_change():
  road = sd.SteadyRoad(0.05)
  feed(road, n=5)
  last, seen = None, []
  for t in np.linspace(0, 1, 80):  # one lane to the right; halfway the model counts from the new lane
    offs = np.array((-5.4, -1.8, 1.8, 5.4)) - 3.6 * t + (3.6 if t > 0.5 else 0.0)
    feed(road, offs=offs)
    inner = np.array([ln[0, 1] for ln in road.lines()[1]])
    if last is not None:
      seen.append(max(np.abs(inner[i] - last).min() for i in (1, 2)))
    last = inner
  assert max(seen) < 0.12, max(seen)
  feed(road, n=60)
  assert np.allclose([ln[0, 1] for ln in road.lines()[1][1:3]], (-1.8, 1.8), atol=0.2)


def test_the_path_shows_a_lane_change():
  road = sd.SteadyRoad(0.05)
  feed(road, n=60, shift=3.6)
  assert road.lines()[2][-1, 1] > 2.5


def test_the_road_holds_its_lines_and_copes_with_nothing():
  road = sd.SteadyRoad(0.05)
  none = np.zeros((0, 2), np.float32)
  road.update(none, [none] * 4, [], [none] * 2, [])
  edges, lanes, path = road.lines()
  assert all(len(x) == 0 for x in edges + lanes) and np.isfinite(path).all()
  feed(road, offs=(-9.0, -1.8, 1.8, 9.0), n=40)  # an edge inside the outer lane line: the line counts
  assert road.lines()[0][0][0, 1] <= -9.3 and road.lines()[0][1][0, 1] >= 9.3


def test_the_other_cars_are_whole_and_the_right_size():
  for body, size in sd.tv.SHELL_SIZE.items():
    tris, normals, keys, shade = sd.car_template(*size, body)
    assert len(tris) == len(normals) == len(keys) == len(shade) and np.allclose(np.linalg.norm(normals, axis=1), 1)
    span = np.ptp(tris.reshape(-1, 3), axis=0)
    assert np.allclose(span, (size[1], size[2], size[0]), atol=0.06)
    assert {'paint', 'brake', sd.GLASS, sd.TIRE} <= set(keys)
