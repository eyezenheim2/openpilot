from types import SimpleNamespace as NS
from unittest.mock import patch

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
  assert np.allclose([ln[0, 1] for ln in road.lines()[1][1:3]], (-sd.LANE_W / 2, sd.LANE_W / 2), atol=0.2)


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
  k = sd.LANE_W / 3.6
  assert road.lines()[0][0][0, 1] <= -9.3 * k + 0.05 and road.lines()[0][1][0, 1] >= 9.3 * k - 0.05


def test_the_other_cars_are_whole_and_the_right_size():
  for body, size in sd.tv.SHELL_SIZE.items():
    tris, normals, keys, shade = sd.car_template(*size, body)
    assert len(tris) == len(normals) == len(keys) == len(shade) and np.allclose(np.linalg.norm(normals, axis=1), 1)
    span = np.ptp(tris.reshape(-1, 3), axis=0)
    assert np.allclose(span, (size[1], size[2], size[0]), atol=0.06)
    assert {'paint', 'brake', sd.GLASS, sd.TIRE} <= set(keys)


def test_our_lane_is_always_drawn_equally_wide():
  for wide in (2.9, 3.6, 4.2):
    road = sd.SteadyRoad(0.05)
    feed(road, offs=(-1.5 * wide, -0.5 * wide, 0.5 * wide, 1.5 * wide), n=80)
    left, right = (ln[0, 1] for ln in road.lines()[1][1:3])
    assert abs(right - left - sd.LANE_W) < 0.2, wide


class Drive:
  """A SunsetDrive fed cars by hand: the clock and the messages are made up."""
  def __init__(self):
    self.view, self.t = sd.SunsetDrive(), 100.0
    self.dt = self.view._dt
    self.sm = NS(valid={'radarState': True}, msgs={'carState': NS(gearShifter='drive'), 'modelV2': NS(leadsV3=[]),
                                                   'radarState': NS(leadOne=NS(present=False))})
    self.offs = (-5.4, -1.8, 1.8, 5.4)

  def step(self, cars, seconds=None):
    """cars: (x, y, is_lead, dict). Returns how far to the side each is drawn, in lanes from ours, or None."""
    for _ in range(max(1, round((seconds or 0) / self.dt))):
      self.t += self.dt
      feed(self.view._road, offs=self.offs)
      self.view._lanes = [np.array([(0, y), (190, y)], np.float32) for y in self.offs]
      self.view._path, self.view._lane_probs = np.array([(0, 0), (190, 0)], np.float32), np.array([0.6, 0.95, 0.95, 0.6])
      self.view._objects = {i: c[3] for i, c in enumerate(cars)}
      with patch.object(sd, 'ui_state', NS(sm=self)), patch.object(sd.rl, 'get_time', lambda: self.t):
        out = self.view._pick_cars([(x, y, None, 1.0, lead, 0.0, car) for x, y, lead, car in cars])
        mid, width = self.view._road.lane()
        ys = {id(c[6]): (self.view._place_car(c[0], c[1], c[6], c[4], lambda x, y: (x, y))[1] - mid) / width for c in out}
    return [ys.get(id(c[3])) for c in cars]

  valid = {'radarState': True}

  def __getitem__(self, name):
    return self.sm.msgs[name]

  def lead(self, prob=0.0, x=40.0, radar=False):
    self.t += self.dt
    self.sm.msgs['modelV2'].leadsV3 = [NS(prob=prob, x=[x], y=[0.3], a=[0.0])]
    self.sm.msgs['radarState'].leadOne = NS(present=radar, dRel=x, yRel=0.0, aLeadK=0.0)
    with patch.object(sd, 'ui_state', NS(sm=self)), patch.object(sd.rl, 'get_time', lambda: self.t):
      return self.view._camera_lead()


def test_a_wobbling_car_stays_in_the_middle_of_its_lane():
  d, car = Drive(), {}
  d.step([(40.0, 3.6, False, car)], 1.0)
  seen = [d.step([(40.0, 3.6 + 1.6 * np.sin(n * 0.35), False, car)])[0] for n in range(200)]
  assert np.ptp(seen) < 1e-6 and abs(seen[0] - 1.0) < 1e-6


def test_a_real_lane_change_slides_over_once():
  d, car = Drive(), {}
  d.step([(40.0, -3.6, False, car)], 1.0)
  seen = [d.step([(40.0, 0.0, False, car)])[0] for _ in range(round(2.5 / d.dt))]
  assert abs(seen[-1]) < 1e-6 and all(0 <= b - a <= d.dt / sd.LANE_SLIDE_S + 1e-6 for a, b in zip(seen, seen[1:]))


def test_the_others_stay_put_when_we_change_lanes():
  d, car = Drive(), {}
  d.step([(40.0, 3.6, False, car)], 2.0)
  last = d.step([(40.0, 3.6, False, car)])[0]
  worst, was = 0.0, None
  for t in np.linspace(0, 1, 80):  # one lane to the right, into the lane it's in
    shift = -3.6 * t
    d.offs = tuple(np.array((-5.4, -1.8, 1.8, 5.4)) + shift + (3.6 if t > 0.5 else 0.0))
    d.step([(40.0, 3.6 + shift, False, car)])
    mid, width = d.view._road.lane()
    y = mid + car['at'] * width
    worst, was = max(worst, 0.0 if was is None else abs(y - was)), y
  assert worst < 0.2 and abs(last - 1.0) < 1e-6 and abs(car['at']) < 1e-6, (worst, car)


def test_one_car_seen_twice_is_drawn_once_and_a_car_off_the_road_not_at_all():
  d, lead, same, other, far = Drive(), {}, {}, {}, {}
  got = d.step([(60.0, 0.4, True, lead), (72.0, 0.9, False, same), (60.0, 3.5, False, other), (50.0, -14.0, False, far)], 1.5)
  assert got[0] == 0.0 and got[1] is None and abs(got[2] - 1.0) < 1e-6 and got[3] is None


def test_the_lead_shows_when_the_model_is_unsure_and_for_a_moment_after():
  d = Drive()
  assert d.lead(0.05) is None and d.lead(0.3)[0] == 40.0 and d.lead(0.15)[0] == 40.0
  assert d.lead(0.0, radar=True, x=50.0)[0] == 50.0  # what openpilot follows
  assert d.lead(0.0)[0] == 50.0  # lost: a moment longer
  for _ in range(round(sd.LEAD_HOLD_S / d.dt) + 2):
    gone = d.lead(0.0)
  assert gone is None and d.lead(0.9, x=170.0)[0] == sd.LEAD_FAR


def test_the_road_makes_room_for_a_car_beyond_its_edge():
  d, car = Drive(), {}
  narrow = lambda: d.view._road.lines()[0]
  d.step([], 1.0)
  d.view._road._edges[0].x, d.view._road._probs[0].x = -2.4, 0.0  # the model sees no road left of our lane, but a car is there
  with patch.object(sd.SteadyRoad, 'update', lambda *a: None):
    d.step([], 5.0)
    before = narrow()[0][0, 1]
    d.step([(30.0, -3.6, False, car)], 3.0)
    mid, width = d.view._road.lane()
    assert before > -2.8 and narrow()[0][0, 1] < mid - 1.45 * width
    d.step([], 1.0)
    assert narrow()[0][0, 1] < mid - 1.4 * width  # it doesn't jump back at once
    d.step([], 8.0)
    assert abs(narrow()[0][0, 1] - before) < 0.1


def test_without_lane_lines_our_lane_is_around_us():
  road = sd.SteadyRoad(0.05)
  feed(road, offs=(-3.4, 0.2, 3.8, 7.4), n=40)
  assert road.lane()[0] > 1.5 and road.lane_sure() == 1.0
  for p in road._probs:
    p.x = 0.05
  assert road.lane() == (0.0, sd.LANE_W) and road.lane_sure() == 0.0


def test_the_roadside_goes_by_as_we_drive_and_stands_when_we_stop():
  for every, spread in ((sd.POST_EVERY, 0.0), (sd.PALM_EVERY, sd.PALM_SPREAD)):
    at = lambda driven: {(int(n), s): (x, o) for n, s, o, x in zip(*sd.roadside(every, spread, driven), strict=True)}
    for driven in (0.0, 1234.5, 80000.0):
      a, b = at(driven), at(driven + 1.5)
      both = a.keys() & b.keys()
      assert at(driven) == a and len(both) >= len(a) - 2
      assert all(abs(a[k][0] - b[k][0] - 1.5) < 1e-6 and a[k][1] == b[k][1] for k in both)  # each comes nearer by just that
      assert all(b[k][0] > sd.SCENERY_FAR - 2 for k in b.keys() - a.keys())  # new ones only at the far end, faded out
      assert all(b_x < -sd.tv.BEHIND + 2 for b_x in (a[k][0] for k in a.keys() - b.keys()))  # gone only once behind us
      assert (np.diff(sd.roadside(every, spread, driven)[0]) <= 0).all()


def test_the_camera_and_hills_hold_still_on_a_straight_road():
  road, rng = sd.SteadyRoad(0.05), np.random.default_rng(1)
  xs = np.linspace(0.0, 100.0, 33)
  bends = []
  for _ in range(200):  # the model's lines shake, each its own way
    line = lambda y: np.column_stack((xs, y + rng.normal(0, 0.05) + rng.normal(0, 2e-5) * xs ** 2)).astype(np.float32)
    road.update(line(0.0), [line(y) for y in (-5.4, -1.8, 1.8, 5.4)], (0.9,) * 4, [line(-8.0), line(8.0)], (0.2, 0.2))
    bends.append(road.bend(22.0) / 22.0 * 0.5)
  assert np.ptp(bends[40:]) < 2e-4  # rad: under a quarter of a pixel
