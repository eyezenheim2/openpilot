import math

from openpilot.selfdrive.locationd.shake_calibd import COOLDOWN_S, G, RATE_HZ, ShakeDetector


def _settled():
  det = ShakeDetector()
  for i in range(int(4.5 * RATE_HZ)):  # at rest first: the sensor and the slow average settle
    det.update(i / RATE_HZ, 0.0, 0.0, G)
  return det


def _run(det, seconds, accel, t0=5.0):
  hits = []
  for i in range(int(seconds * RATE_HZ)):
    t = t0 + i / RATE_HZ
    if det.update(t, *accel(t)):
      hits.append(t)
  return hits


def test_a_few_firm_shakes_by_hand_reset_calibration_once():
  det = _settled()
  hits = _run(det, 4.0, lambda t: (1.2 * G * math.sin(2 * math.pi * 3 * t), 0.0, G))  # 3 shakes a second
  assert len(hits) == 1 and hits[0] < 5.0 + 2.5  # within about two seconds, and once (cooldown)


def test_a_gentle_shake_does_it_too():
  det = _settled()
  hits = _run(det, 4.0, lambda t: (0.5 * G * math.sin(2 * math.pi * 3 * t), 0.0, G))  # half as hard as before
  assert len(hits) == 1


def test_carrying_it_around_doesnt():
  det = _settled()
  walk = lambda t: (0.5 * G * math.sin(2 * math.pi * 2 * t), 0.15 * G * math.sin(2 * math.pi * 4 * t), G)  # noqa: E731
  assert _run(det, 10.0, walk) == []


def test_sitting_still_a_door_slam_or_someone_getting_in_dont():
  det = _settled()
  assert _run(det, 5.0, lambda t: (0.02 * G, 0.0, G)) == []  # still
  slam = lambda t: (1.5 * G * math.exp(-t / 0.05) * math.sin(2 * math.pi * 12 * t), 0.0, G)  # noqa: E731
  assert _run(det, 2.0, slam) == []  # a door slam rings briefly
  rock = lambda t: (0.3 * G * math.sin(2 * math.pi * 1.5 * t), 0.0, G)  # noqa: E731
  assert _run(det, 5.0, rock) == []  # the car rocking as someone gets in


def test_after_a_reset_another_shake_waits_for_the_cooldown():
  det = _settled()
  shake = lambda t: (1.2 * G * math.sin(2 * math.pi * 3 * t), 0.0, G)  # noqa: E731
  assert len(_run(det, 3.0, shake)) == 1
  assert _run(det, 3.0, shake, t0=10.0) == []  # too soon
  assert len(_run(det, 3.0, shake, t0=10.0 + COOLDOWN_S)) == 1


def test_out_of_the_car_picking_it_up_shows_the_hint_but_resting_noise_doesnt():
  import random
  from openpilot.selfdrive.locationd.shake_calibd import HINT, Hint
  shown = []
  h = Hint(show=lambda key, on: shown.append((key, on)))
  det = ShakeDetector()
  rnd = random.Random(1)
  det.update(0.0, 0.0, 0.0, 0.0)  # the sensor not ready yet: ignored
  for i in range(int(20 * RATE_HZ)):  # resting, with noise and a fan's buzz
    t = i / RATE_HZ
    det.update(t, rnd.gauss(0, 0.01 * G) + 0.03 * G * math.sin(2 * math.pi * 23 * t), rnd.gauss(0, 0.01 * G), G)
    h.update(t, det.moved, True, False)
  det.update(20.0, 0.6 * G, 0.0, G)  # one bump of the table
  h.update(20.0, det.moved, True, False)
  assert shown == []
  for i in range(int(1.0 * RATE_HZ)):  # picked up
    t = 21.0 + i / RATE_HZ
    det.update(t, 0.3 * G * math.sin(2 * math.pi * 1.5 * (t - 21.0)), 0.2 * G, G)
    h.update(t, det.moved, True, False)
  assert shown == [(HINT, True)]
  for i in range(int(20.0 * RATE_HZ)):  # carried around, set down, no shake: it stays
    h.update(22.0 + i / RATE_HZ, i % 7 == 0, True, False)
  assert shown == [(HINT, True)]
  h.update(60.0, True, True, True)  # shaken: the reset message replaces it
  assert shown[-1] == (HINT, False)
  h.update(100.0, True, True, False)  # out of the cooldown, moved again: not back (until it's been in the car)
  assert len(shown) == 2
  h.update(300.0, True, False, False)  # in the car: never
  assert len(shown) == 2
  h.update(400.0, True, True, False)  # out of the car again: it comes up once more ...
  assert shown[-1] == (HINT, True) and len(shown) == 3
  h.update(500.0, False, False, False)  # ... and goes when it's back in the car
  assert shown[-1] == (HINT, False)
