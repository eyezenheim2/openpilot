import math

from openpilot.selfdrive.locationd.shake_calibd import COOLDOWN_S, G, RATE_HZ, ShakeDetector


def _run(det, seconds, accel, t0=0.0):
  hits = []
  for i in range(int(seconds * RATE_HZ)):
    t = t0 + i / RATE_HZ
    if det.update(t, *accel(t)):
      hits.append(t)
  return hits


def test_a_few_firm_shakes_by_hand_reset_calibration_once():
  det = ShakeDetector()
  hits = _run(det, 4.0, lambda t: (1.2 * G * math.sin(2 * math.pi * 3 * t), 0.0, G))  # 3 shakes a second
  assert len(hits) == 1 and hits[0] < 2.5  # within about two seconds, and once (cooldown)


def test_sitting_still_a_door_slam_or_someone_getting_in_dont():
  det = ShakeDetector()
  assert _run(det, 5.0, lambda t: (0.02 * G, 0.0, G)) == []  # still
  slam = lambda t: (1.5 * G * math.exp(-t / 0.05) * math.sin(2 * math.pi * 12 * t), 0.0, G)  # noqa: E731
  assert _run(det, 2.0, slam) == []  # a door slam rings briefly
  rock = lambda t: (0.3 * G * math.sin(2 * math.pi * 1.5 * t), 0.0, G)  # noqa: E731
  assert _run(det, 5.0, rock) == []  # the car rocking as someone gets in


def test_after_a_reset_another_shake_waits_for_the_cooldown():
  det = ShakeDetector()
  shake = lambda t: (1.2 * G * math.sin(2 * math.pi * 3 * t), 0.0, G)  # noqa: E731
  assert len(_run(det, 3.0, shake)) == 1
  assert _run(det, 3.0, shake, t0=5.0) == []  # too soon
  assert len(_run(det, 3.0, shake, t0=5.0 + COOLDOWN_S)) == 1


def test_out_of_the_car_the_slightest_movement_shows_the_hint_until_it_rests():
  from openpilot.selfdrive.locationd.shake_calibd import HINT, HINT_S, MOVE_G, Hint
  shown = []
  h = Hint(show=lambda key, on: shown.append((key, on)))
  det = ShakeDetector()
  _run(det, 1.0, lambda t: (0.0, 0.0, G))
  h.update(1.0, det.dev >= MOVE_G, True, False)
  assert shown == []  # resting on the table
  det.update(1.02, 0.08 * G, 0.0, G)  # picked up
  h.update(1.02, det.dev >= MOVE_G, True, False)
  assert shown == [(HINT, True)]
  h.update(1.02 + HINT_S + 1, False, True, False)
  assert shown[-1] == (HINT, False)  # still a while: gone
  h.update(200.0, True, False, False)
  assert shown[-1] == (HINT, False) and len(shown) == 2  # in the car: never
