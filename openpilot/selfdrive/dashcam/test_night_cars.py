"""Headlights in the right blind spot at night: which lights count."""
import numpy as np

from openpilot.selfdrive.dashcam import night_cars


def drive(where, mph=50.0, seconds=3.0, size=8, level=255, gap=64, reflect=0):
  """Whether a car was seen: a lamp `size` px wide with a glow, at where(t) = (x, y), 5 pictures a second. Its other
  headlight is `gap` px to the left (0: not showing), its reflection on a wet road `reflect` px below (0: none)."""
  n, seen = night_cars.NightCars(), False
  for i in range(int(seconds * 5)):
    pic = np.zeros((360, 640, 3), np.uint8)
    x, y = (int(v) for v in where(i / 5))
    at = [(x - g, y + d) for g in ({0, gap}) for d in ({0, reflect})]
    for half, v in ((size // 2 + 6, min(level, 180)), (size // 2, level)):
      for a, b in at:
        pic[b - half:b + half, max(0, a - half):max(0, a + half)] = v
    seen |= n.update(pic, i / 5, mph)
  return seen


def test_a_car_keeping_pace_counts():
  assert drive(lambda t: (350, 238))


def test_a_car_passing_counts():
  assert drive(lambda t: (390 - 40 * t, 238))


def test_a_street_light_sliding_back_doesnt():
  assert not drive(lambda t: (150 + 80 * t, 238))


def test_a_light_above_or_on_the_road_doesnt():
  assert not drive(lambda t: (350, 120))
  assert not drive(lambda t: (350, 300))


def test_a_car_well_behind_doesnt():
  assert not drive(lambda t: (425, 238), gap=20)


def test_a_beam_on_a_wall_doesnt():
  assert not drive(lambda t: (350, 238), level=215)


def test_a_truck_being_passed_counts():
  assert drive(lambda t: (200 + 60 * t, 238), size=28, gap=0)


def test_one_flash_doesnt():
  assert not drive(lambda t: (350, 238), seconds=0.4, size=28, gap=0)


def test_nothing_when_slow():
  assert not drive(lambda t: (350, 238), mph=10.0)


def test_a_car_two_lanes_over_doesnt():
  assert not drive(lambda t: (350, 238), gap=32)


def test_its_reflection_on_a_wet_road_doesnt():
  assert not drive(lambda t: (350, 238), gap=32, reflect=24)


def test_one_headlight_showing_goes_by_its_height():
  assert drive(lambda t: (390, 246), gap=0)
  assert not drive(lambda t: (390, 236), gap=0)


def test_lights_as_high_as_a_buildings_dont():
  assert not drive(lambda t: (300, 224), gap=70)


def test_a_truck_beside_counts_however_high():
  assert drive(lambda t: (350, 226), size=36, gap=0)
