"""The right side camera's blind spot: when a car counts, and when it warns."""
import numpy as np

from openpilot.selfdrive.dashcam import sided

MPH = 1 / sided.MS_TO_MPH


def test_one_sighting_is_not_a_car():
  p = sided.Presence()
  assert not p.update(0.0, True)
  assert not p.update(0.25, False)


def test_two_sightings_make_a_car_that_holds_through_a_miss():
  p = sided.Presence()
  p.update(0.0, True)
  assert p.update(0.5, True)
  assert p.update(1.0, False)  # one missed check
  assert not p.update(1.6, False)  # gone past HOLD_S


def test_sightings_too_far_apart_dont_count():
  p = sided.Presence()
  p.update(0.0, True)
  assert not p.update(2.0, True)


def test_blinker_with_a_car_warns_once_per_signal():
  b = sided.BlinkerWarn()
  assert not b.update(0.0, False, True, 40 * MPH)  # no car
  assert b.update(0.5, True, True, 40 * MPH)
  assert not b.update(1.0, True, True, 40 * MPH)  # same signal
  assert not b.update(1.2, True, False, 40 * MPH)  # the blinker's off phase
  assert not b.update(1.5, True, True, 40 * MPH)  # still the same signal
  b.update(2.0, False, False, 40 * MPH)
  b.update(4.5, False, False, 40 * MPH)  # off long enough
  assert b.update(5.0, True, True, 40 * MPH)  # a new signal


def test_no_blinker_warning_when_slow():
  b = sided.BlinkerWarn()
  assert not b.update(0.0, True, True, 10 * MPH)


def test_no_warning_without_the_blinker():
  b = sided.BlinkerWarn()
  assert not b.update(0.0, True, False, 40 * MPH)


class FakeLights:
  def __init__(self, px):
    self.px = px

  def find(self, win, dt):
    return self.px


class FakeDet:
  def __init__(self, found):
    self.found = found

  def detect(self, win):
    return self.found


def test_look_day_uses_yolo():
  win = np.full((90, 160, 3), 120, np.uint8)
  seen, kind, score, _ = sided.look(FakeDet([('car', 0.8, (0, 0, 50, 50))]), FakeLights(0), sided.OwnCar(), win, 0.25, True)
  assert seen and kind == 'car' and score == 0.8
  assert not sided.look(FakeDet([]), FakeLights(0), sided.OwnCar(), win, 0.25, True)[0]
  assert not sided.look(FakeDet([('car', 0.8, (0, 0, 50, 50))]), FakeLights(0), sided.OwnCar(), win, 0.25, False)[0]  # chestnut on


def test_look_night_uses_headlights():
  win = np.zeros((90, 160, 3), np.uint8)
  assert sided.look(None, FakeLights(50), sided.OwnCar(), win, 0.25, True)[0]
  assert not sided.look(None, FakeLights(0), sided.OwnCar(), win, 0.25, True)[0]


def test_own_car_body_is_learned_and_left_out(tmp_path):
  own = sided.OwnCar(tmp_path / 'own.json')
  body = ('car', 0.6, (0, 150, 636, 355))  # the same box every check (what YOLO did with the dashboard)
  passing = ('car', 0.7, (60, 150, 200, 210))
  assert own.filter([body], 640, 360, 0.5) == [body]  # new: still counts at first
  for _ in range(240):  # 2 minutes of driving
    own.filter([body], 640, 360, 0.5)
  assert own.filter([body, passing], 640, 360, 0.5) == [passing]  # its own body is out; a real car still counts
  own.save()
  assert sided.OwnCar(tmp_path / 'own.json').filter([body], 640, 360, 0.0) == []  # remembered next drive


def test_own_car_not_learned_while_parked():
  own = sided.OwnCar()
  body = ('car', 0.6, (0, 150, 636, 355))
  for _ in range(240):
    own.filter([body], 640, 360, 0.0)
  assert own.filter([body], 640, 360, 0.0) == [body]


def test_a_car_beside_you_for_a_while_still_counts():
  own = sided.OwnCar()
  beside = ('car', 0.8, (100, 100, 500, 340))
  for _ in range(20):  # 10 s beside you
    assert own.filter([beside], 640, 360, 0.5) == [beside]
