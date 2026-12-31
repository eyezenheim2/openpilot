"""Headlights in the right blind spot at night: which lights count."""
import numpy as np

from openpilot.selfdrive.dashcam import night_cars


def drive(where, mph=50.0, seconds=3.0, size=8, level=255):
  """Whether a car was seen: a lamp `size` px wide with a glow, at where(t) = (x, y), 5 pictures a second."""
  n, seen = night_cars.NightCars(), False
  for i in range(int(seconds * 5)):
    pic = np.zeros((360, 640, 3), np.uint8)
    x, y = (int(v) for v in where(i / 5))
    for half, v in ((size // 2 + 6, min(level, 180)), (size // 2, level)):
      pic[y - half:y + half, max(0, x - half):max(0, x + half)] = v
    seen |= n.update(pic, i / 5, mph)
  return seen


def test_a_car_keeping_pace_counts():
  assert drive(lambda t: (350, 232))


def test_a_car_passing_counts():
  assert drive(lambda t: (390 - 40 * t, 232))


def test_a_street_light_sliding_back_doesnt():
  assert not drive(lambda t: (150 + 80 * t, 232))


def test_a_light_above_or_on_the_road_doesnt():
  assert not drive(lambda t: (350, 120))
  assert not drive(lambda t: (350, 300))


def test_a_car_well_behind_doesnt():
  assert not drive(lambda t: (425, 232))


def test_a_beam_on_a_wall_doesnt():
  assert not drive(lambda t: (350, 232), level=215)


def test_a_truck_being_passed_counts():
  assert drive(lambda t: (200 + 60 * t, 232), size=28)


def test_one_flash_doesnt():
  assert not drive(lambda t: (350, 232), seconds=0.4, size=28)


def test_nothing_when_slow():
  assert not drive(lambda t: (350, 232), mph=10.0)
