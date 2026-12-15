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
  assert not b.update(0.0, True, True, 8 * MPH)  # parking lots, turns at lights
  assert b.update(1.0, True, True, 13 * MPH)  # Dec 15 2026: the 10:45 merge right was at 13-16 mph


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
  det = FakeDet([('car', 0.8, (0, 0, 50, 50))])
  seen, kind, score, _, boxes = sided.look(det, FakeLights(0), sided.OwnCar(), win, 0.25, True)
  assert seen and kind == 'car' and score == 0.8 and boxes == [('car', 0.8, (0, 0, 50, 50))]
  assert not sided.look(FakeDet([]), FakeLights(0), sided.OwnCar(), win, 0.25, True)[0]
  assert not sided.look(FakeDet([('car', 0.8, (0, 0, 50, 50))]), FakeLights(0), sided.OwnCar(), win, 0.25, False)[0]  # chestnut on


def test_look_night_uses_headlights():
  win = np.zeros((90, 160, 3), np.uint8)
  night = sided.look(None, FakeLights(50), sided.OwnCar(), win, 0.25, True)
  assert night[0] and night[4] is None  # no boxes at night: any light counts as staying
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


def test_the_door_and_far_cars_dont_count():
  # Dec 15 2026 drive: YOLO boxed the door (reaching the right edge); parked cars across the street were 0.1-0.2 tall
  w = 640
  door = ('car', 0.6, (230, 0, 635, 358))
  beside = ('car', 0.8, (0, 100, 300, 300))
  assert sided.close_cars([door, beside], w) == [beside]
  assert 0.2 < sided.MIN_BOX_H <= 0.27  # the cars really beside were 0.27-0.55 of the picture tall


def test_camping_needs_the_same_car():
  st, w, h = sided.Steady(), 640, 360
  assert not st.update(0.0, [(0, 100, 200, 300)], w, h)  # first sight
  assert st.update(0.5, [(30, 110, 230, 310)], w, h)  # the same car, keeping pace
  # a row of parked cars: a new one in another place every check
  assert not st.update(1.0, [(400, 120, 560, 220)], w, h)
  assert not st.update(1.5, [(0, 80, 260, 340)], w, h)
  assert not st.update(3.0, [(0, 80, 260, 340)], w, h)  # a long gap: nothing carries over
  assert not st.update(3.5, [], w, h)


def test_a_car_right_beside_counts_at_once():
  # Dec 15 2026, 10:45:26: merging right, a Prius right beside in the one check before the blinker went off
  p = sided.Presence()
  prius = [('car', 0.91, (0, 130, 370, 360))]
  assert sided.sure(prius, 360) and p.update(0.0, True, sided.sure(prius, 360))
  b, p2 = sided.BlinkerWarn(), sided.Presence()
  assert b.update(0.0, p2.update(0.0, True, True), True, 15 * 0.44704)  # 15 mph, blinker on: warned
  far = [('car', 0.91, (300, 100, 380, 160))]  # sure, but small (far)
  unsure = [('car', 0.5, (0, 130, 370, 360))]  # big, but not sure (glare, a tail)
  assert not sided.sure(far, 360) and not sided.sure(unsure, 360) and not sided.sure(None, 360)
  assert not sided.Presence().update(0.0, True, False)  # one ordinary sighting still waits for a second


def test_a_car_catching_up_from_behind():
  # Dec 15 2026, 10:39:55: a white SUV further back in the right lane catching up (0.18 -> 0.51 tall, moving forward)
  a, w, h = sided.Approach(), 640, 360
  boxes = [(300, 150, 400, 215), (260, 140, 390, 222), (200, 130, 370, 232), (120, 110, 340, 250)]
  got = [a.update(i * 0.5, [b], w, h) for i, b in enumerate(boxes)]
  assert got == [False, False, True, True]  # growing 3 checks in a row
  # a parked car passed: it shrinks and slides back (right)
  p = sided.Approach()
  assert not any(p.update(i * 0.5, [b], w, h) for i, b in enumerate(reversed(boxes)))
  # far cars count only catching up, not standing beside
  assert sided.near([('car', 0.9, (300, 150, 400, 215))], h) == []
