import numpy as np
import pytest

from openpilot.selfdrive.controls.lib import closing_guard as cg

DT = 0.05
MPH = 1 / 2.23694


def _drive(g, v, d0, v_lead_true, v_lead_said, seconds, a_out=0.0, jitter=0.0, seed=0):
  rng = np.random.default_rng(seed)
  d, outs = d0, []
  for _ in range(int(seconds / DT)):
    d -= (v - v_lead_true) * DT
    outs.append(g.update(v, True, d + rng.normal(0, jitter), v_lead_said, a_out))
  return outs, d


def test_brakes_for_a_misjudged_car_ahead():
  """Dec 14 9:29: 70 mph, a ~52 mph car 117 m ahead judged at ~67 mph; the MPC barely braked."""
  g = cg.ClosingGuard(DT)
  outs, d = _drive(g, 70 * MPH, 117.0, 52 * MPH, 67 * MPH, 5.0, jitter=0.8)
  assert g.active and min(outs) < -0.15 and d > 70  # easing off well before the last 40 m ...
  assert g.closing == pytest.approx(18 * MPH, abs=1.0)
  more, d = _drive(g, 70 * MPH, d, 52 * MPH, 67 * MPH, 1.5, jitter=0.8)
  assert min(more) < -0.5 and d > 50  # ... and firmer as the gap closes (Dec 14 night: not hard far back)
  outs += more
  assert all(o >= cg.A_MIN - 1e-6 for o in outs)
  assert all(b - a <= cg.JERK * DT + 1e-6 for a, b in zip(outs, outs[1:]) if b < a)  # firms up gradually


def test_leaves_a_correctly_judged_car_alone():
  g = cg.ClosingGuard(DT)
  outs, _ = _drive(g, 70 * MPH, 117.0, 52 * MPH, 52 * MPH, 4.0, a_out=-0.6, jitter=0.8)
  assert not g.active and outs[-1] == -0.6  # the MPC has it right: nothing added


def test_leaves_steady_following_and_slow_speeds_alone():
  g = cg.ClosingGuard(DT)
  outs, _ = _drive(g, 65 * MPH, 50.0, 65 * MPH, 65 * MPH, 5.0, jitter=1.0)
  assert not g.active and set(outs) == {0.0}
  g = cg.ClosingGuard(DT)  # in town (under SPEED_MIN): never
  outs, _ = _drive(g, 30 * MPH, 60.0, 10 * MPH, 30 * MPH, 4.0)
  assert not g.active and set(outs) == {0.0}


def test_never_adds_speed_and_lets_go_gently():
  g = cg.ClosingGuard(DT)
  _drive(g, 70 * MPH, 117.0, 52 * MPH, 67 * MPH, 4.0)
  assert g.active
  assert g.update(70 * MPH, True, 60.0, 67 * MPH, -3.0) == -3.0  # the planner braking harder wins
  outs = [g.update(70 * MPH, False, 0.0, 0.0, 0.5) for _ in range(40)]  # the car's gone
  assert all(o <= 0.5 for o in outs) and outs[-1] == 0.5 and not g.active
  assert all(b - a <= cg.RELEASE_JERK * DT + 1e-6 for a, b in zip(outs, outs[1:]))


def test_a_different_car_starts_over():
  g = cg.ClosingGuard(DT)
  _drive(g, 70 * MPH, 117.0, 70 * MPH, 70 * MPH, 3.0)
  g.update(70 * MPH, True, 40.0, 70 * MPH, 0.0)  # a cut-in: the gap jumps from 117 to 40
  assert len(g.gaps) == 1


def test_an_error_turns_it_off_not_the_car():
  g = cg.ClosingGuard(DT)
  assert g.update(70 * MPH, True, float('nan'), None, 0.2) == 0.2
  assert g.update(70 * MPH, True, 50.0, 60 * MPH, 0.2) == 0.2

def test_a_jump_in_the_cameras_distance_isnt_closing():
  """Dec 14 2026 night, 22:31:38: 63 mph, a car ~90-100 m ahead only ~3 mph slower; the camera's distance dropped 101 to
  91 m in 0.2 s and the guard braked ~1 m/s2 at 80-90 m. A one-off jump is in one half of the window only."""
  g = cg.ClosingGuard(DT)
  outs, d = [], 100.0
  for i in range(int(6.0 / DT)):
    d -= 3 * MPH * DT
    jump = -10.0 if i * DT > 3.0 else 0.0
    outs.append(g.update(63 * MPH, True, d + jump, 60 * MPH, 0.0))
  assert min(outs) > -0.2, min(outs)


def test_far_back_it_only_eases_off():
  """Even a real misjudged car: 3.5 s back it brakes at most CAP_A there, firmer only as the gap closes."""
  g = cg.ClosingGuard(DT)
  v, d = 70 * MPH, 140.0
  for _ in range(int(4.0 / DT)):
    d -= (v - 52 * MPH) * DT
    out = g.update(v, True, d, 67 * MPH, 0.0)
    assert out >= np.interp(d / v, cg.CAP_GAP_S, cg.CAP_A) - 1e-6


def test_a_misjudged_car_is_still_handled_in_time():
  """Closed loop, 9:29: 70 mph, a slower car 117 m ahead judged only ~3 mph slower than us (the MPC sees little need to
  brake). The guard alone slows the car to the lead's speed, keeping at least ~1 s."""
  for lead_mph in (45, 52, 55):
    g = cg.ClosingGuard(DT)
    v, d, a = 70 * MPH, 117.0, 0.0
    for _ in range(int(30.0 / DT)):
      out = g.update(v, True, d, 67 * MPH, 0.0)
      a += (out - a) * DT / 0.3
      v = max(0.0, v + a * DT)
      d -= (v - lead_mph * MPH) * DT
      assert d / max(v, 1.0) > 1.0, (lead_mph, d, v)
