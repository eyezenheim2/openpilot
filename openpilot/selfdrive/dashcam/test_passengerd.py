import numpy as np

from openpilot.selfdrive.dashcam import passengerd as p
from openpilot.selfdrive.dashcam import pedestrians

MPH40 = 40 / p.MS_TO_MPH
MPH15 = 15 / p.MS_TO_MPH


def _run(seen_at, v=MPH40, seconds=20.0, hz=p.CHECK_HZ):
  """Checks at hz for `seconds`; seen_at(t) says whether a car is seen. Returns the times it warned."""
  c, warned = p.Camper(), []
  for i in range(int(seconds * hz)):
    t = i / hz
    if c.update(t, seen_at(t), v):
      warned.append(t)
  return warned


def test_a_passing_car_is_not_camping():
  assert _run(lambda t: 2.0 <= t < 3.5) == []


def test_a_car_camping_warns_once_after_5_s():
  warned = _run(lambda t: 2.0 <= t < 15.0)
  assert len(warned) == 1 and abs(warned[0] - (2.0 + p.CAMP_S)) <= 0.5


def test_slow_traffic_never_warns():
  assert _run(lambda t: True, v=MPH15) == []


def test_a_missed_check_still_counts_as_the_same_car():
  warned = _run(lambda t: 1.0 <= t < 12.0 and not (4.0 <= t < 5.0))
  assert len(warned) == 1


def test_a_new_car_after_a_clear_gap_warns_again_but_not_too_often():
  # car 1: 1-9 s, gone 9-13, car 2: 13-25 (would warn at 18, too soon after 6); car 3 after REPEAT_S
  first = _run(lambda t: (1 <= t < 9) or (13 <= t < 25), seconds=30)
  assert len(first) == 1
  later = _run(lambda t: (1 <= t < 9) or (40 <= t < 50), seconds=55)
  assert len(later) == 2


def test_slowing_down_starts_over():
  c = p.Camper()
  for i in range(8):  # 4 s beside us
    assert not c.update(i / 2, True, MPH40)
  c.update(4.0, True, MPH15)  # a light
  assert not any(c.update(4.5 + i / 2, True, MPH40) for i in range(8))  # 4 s more: not 5 since slowing


def _yolo_out(boxes):
  """A fake YOLOX output (3549 x 85) holding these (cid, score, cx, cy, w, h) boxes, in the 416 input's pixels."""
  out = np.full((len(pedestrians.GRID), 85), -50.0, np.float32)
  out[:, 4] = 0.0
  out[:, 5:] = 0.0
  for k, (cid, score, cx, cy, w, h) in enumerate(boxes):
    i = 3000 + k  # a stride-16 cell
    s = pedestrians.STRIDE[i, 0]
    out[i, 0:2] = (cx / s - pedestrians.GRID[i, 0], cy / s - pedestrians.GRID[i, 1])
    out[i, 2:4] = (np.log(w / s), np.log(h / s))
    out[i, 4] = 1.0
    out[i, 5 + cid] = score
  return out


def test_only_close_vehicles_count():
  w = h = 416  # ratio 1
  out = _yolo_out([(2, 0.9, 100, 200, 120, 70),   # a car close beside us
                   (7, 0.8, 250, 250, 260, 220),  # a truck right beside us, filling much of the window
                   (2, 0.9, 300, 100, 40, 20),    # far away across the road: too small
                   (2, 0.4, 200, 300, 120, 70),   # unsure: below MIN_SCORE
                   (2, 0.8, 208, 208, 400, 400),  # our own window frame: too big
                   (0, 0.9, 300, 300, 60, 120)])  # a person: not a vehicle
  found = p.find_vehicles(out, 1.0, w, h)
  assert sorted(f[0] for f in found) == ['car', 'truck']


def test_warning_file_round_trip(tmp_path):
  path = str(tmp_path / 'w.json')
  p.write_warning(100.0, 'truck', path)
  assert p.read_warning(101.0, path) == {'id': '100.0', 'kind': 'truck'}
  assert p.read_warning(100.0 + p.WARN_FRESH_S + 1, path) is None
  assert p.read_warning(1.0, str(tmp_path / 'none.json')) is None


def _night(h=200, w=200):
  """A dark window with the camera's pink infrared tint."""
  img = np.zeros((h, w, 3), np.uint8)
  img[...] = (40, 18, 40)
  return img


def test_headlights_are_seen_at_night():
  img = _night()
  img[100:106, 60:68] = (255, 250, 245)  # a headlight
  assert p.Lights().find(img, 0.5) >= p.LIGHT_MIN_PX


def test_pink_infrared_glare_and_specks_are_not_headlights():
  img = _night()
  img[100:110, 60:70] = (255, 150, 255)  # the comma's own infrared, pink
  img[20, 20] = (255, 255, 255)  # a speck
  assert p.Lights().find(img, 0.5) < p.LIGHT_MIN_PX


def test_nothing_is_a_light_in_daylight():
  img = np.full((200, 200, 3), 160, np.uint8)
  img[100:110, 60:70] = 255  # a bright patch, but not 3x the window around it
  assert p.Lights().find(img, 0.5) == 0


def test_a_spot_that_never_moves_is_learned_and_left_out():
  lights, img = p.Lights(), _night()
  img[100:106, 60:68] = (255, 255, 255)  # a reflection in the glass, always there
  assert lights.find(img, 0.5) >= p.LIGHT_MIN_PX  # at first it looks like a light
  for _ in range(int(2 * p.FIXED_TAU / 0.5)):  # two minutes of driving
    lights.find(img, 0.5)
  assert lights.find(img, 0.5) == 0
  img2 = img.copy()
  img2[40:46, 140:148] = (255, 255, 255)  # a real headlight elsewhere is still seen
  assert lights.find(img2, 0.5) >= p.LIGHT_MIN_PX


def test_headlights_camping_warns_but_passing_lights_dont():
  # a car's headlights in the window for 8 s: warns once; streetlights flicking through (0.5 s each): never
  assert len(_run(lambda t: 3 <= t < 11)) == 1
  assert _run(lambda t: (t % 3) < 0.5) == []
