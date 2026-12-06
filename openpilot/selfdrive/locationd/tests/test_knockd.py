import math
import random

from openpilot.selfdrive.locationd.knockd import G, KnockDetector

RATE_HZ = 104.0  # sensord's accelerometer


def _settled():
  det = KnockDetector()
  for i in range(int(3.0 * RATE_HZ)):
    det.update(i / RATE_HZ, 0.0, 0.0, G)
  return det


def _run(det, seconds, accel, t0=5.0):
  hits = []
  for i in range(int(seconds * RATE_HZ)):
    t = t0 + i / RATE_HZ
    if det.update(t, *accel(t - t0)):
      hits.append(t)
  return hits


def _knocks(times, size=0.5, noise=0.0, seed=1):
  """Knocks at these times (s): a sharp jolt one or two readings long, plus road noise of this size (g)."""
  rng = random.Random(seed)

  def accel(t):
    x = 0.0
    for k in times:
      dt = t - k
      if 0 <= dt < 0.02:
        x += size * G * (1.0 - dt / 0.02)
    return (x + rng.gauss(0, noise) * G, rng.gauss(0, noise) * G, G)
  return accel


def test_a_double_knock_toggles_once():
  det = _settled()
  hits = _run(det, 2.0, _knocks([0.5, 0.8]))
  assert len(hits) == 1 and 5.8 < hits[0] < 6.5


def test_a_double_knock_with_light_road_noise_still_counts():
  det = _settled()
  assert len(_run(det, 2.0, _knocks([0.5, 0.8], noise=0.015))) == 1


def test_two_double_knocks_toggle_twice():
  det = _settled()
  assert len(_run(det, 5.0, _knocks([0.5, 0.8, 3.0, 3.3]))) == 2


def test_a_single_knock_or_three_knocks_dont():
  det = _settled()
  assert _run(det, 2.0, _knocks([0.5])) == []
  assert _run(det, 3.0, _knocks([0.5, 0.8, 1.1]), t0=10.0) == []


def test_knocks_too_far_apart_dont():
  det = _settled()
  assert _run(det, 3.0, _knocks([0.5, 1.6])) == []


def test_bumps_potholes_and_a_rough_road_dont():
  det = _settled()
  bump = lambda t: (0.0, 0.0, G + (0.6 * G * math.sin(2 * math.pi * 4 * t) if 0.5 < t < 0.75 else 0.0))  # noqa: E731
  assert _run(det, 2.0, bump) == []  # a speed bump: a longer jolt
  pothole = lambda t: (0.0, 0.0, G + 0.8 * G * math.exp(-(t - 0.5) / 0.08) * math.sin(2 * math.pi * 15 * (t - 0.5))  # noqa: E731
                       if t > 0.5 else G)
  assert _run(det, 2.0, pothole, t0=10.0) == []  # a pothole: rings on
  assert _run(det, 10.0, _knocks([], noise=0.06, seed=3), t0=20.0) == []  # a rough road
  assert _run(det, 3.0, _knocks([0.5, 0.8], noise=0.06, seed=4), t0=40.0) == []  # knocks on a rough road: erring off


def test_double_jolt_on_a_rough_road_doesnt():
  det = _settled()
  assert _run(det, 3.0, _knocks([1.0, 1.3], size=0.6, noise=0.05, seed=5)) == []
