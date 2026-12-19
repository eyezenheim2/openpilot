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
  assert sd.night_amount(5) == 1 and sd.night_amount(60) == 0


def test_a_car_packs_into_one_list_of_triangles():
  shapes = sd.comet_shapes(0.02, 0.01, 1.0)
  pts, rgb, a = sd.pack_shapes(shapes)
  assert len(pts) == len(rgb) == len(a) == 3 * sum(len(p) - 2 for p, _, _ in shapes)

  def area(tri):
    (x0, y0), (x1, y1), (x2, y2) = tri[:, 0].T, tri[:, 1].T, tri[:, 2].T
    return float(np.abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)).sum() / 2)
  whole = sum(abs(float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))) / 2 for p, _, _ in shapes)
  assert abs(area(pts.reshape(-1, 3, 2)) - whole) < 1e-4


def test_palms_and_posts_stay_off_the_road():
  v = sd.SunsetDrive.__new__(sd.SunsetDrive)
  xs = np.linspace(0, 100, 33)
  line = lambda y: np.column_stack((xs, 0.001 * xs ** 2 + y)).astype(np.float32)
  v._path, v._lanes = line(0.0), [line(y) for y in (-5.4, -1.8, 1.8, 5.4)]
  at = np.array([0.0, 40.0, 90.0])
  for edge, want in ((7.2, 7.2), (3.0, 5.4)):  # an edge inside the outer lane line: the line counts
    for side in (-1, 1):
      out = v._roadside([line(-edge), line(edge)], at, side) - np.interp(at, xs, v._path[:, 1])
      assert np.allclose(out * side, want, atol=0.05)
  v._lanes = [np.zeros((0, 2), np.float32)] * 4
  assert (np.abs(v._roadside([v._lanes[0]] * 2, np.array([0.0]), 1)) >= 4.5).all()  # nothing seen: still beside our lane


def test_the_other_cars_are_whole_and_the_right_size():
  for body, size in sd.tv.SHELL_SIZE.items():
    tris, normals, keys, shade = sd.car_template(*size, body)
    assert len(tris) == len(normals) == len(keys) == len(shade) and np.allclose(np.linalg.norm(normals, axis=1), 1)
    span = np.ptp(tris.reshape(-1, 3), axis=0)
    assert np.allclose(span, (size[1], size[2], size[0]), atol=0.06)
    assert {'paint', 'brake', sd.GLASS, sd.TIRE} <= set(keys)
