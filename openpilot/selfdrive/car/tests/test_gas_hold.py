"""Hold the gas 3 s to set the speed (gas_hold.py)."""
import json

from openpilot.selfdrive.car import gas_hold as gh

MPH = 1 / gh.MS_TO_MPH
DT = 0.01  # card's 100 Hz


class _Clock:
  def __init__(self):
    self.t = 100.0

  def __call__(self):
    return self.t


def _hold(tmp_path, on=True):
  clock = _Clock()
  return gh.GasHold(lambda: on, tmp_path / 'hold.json', clock), clock


def _run(h, clock, seconds, v_mph, gas=False, brake=False, button=False, engaged=True, v_cruise=None):
  """card cycles for `seconds` at a steady v_mph; returns the set speeds a hold asked for (km/h)."""
  out = []
  for _ in range(int(round(seconds / DT))):
    kph = h.update(engaged, v_mph * MPH, gas, brake, button, h.hold_kph if v_cruise is None else v_cruise, False)
    if kph is not None:
      out.append(kph)
    clock.t += DT
  return out


def test_three_seconds_of_gas_at_65_holds_65(tmp_path):
  h, clock = _hold(tmp_path)
  assert _run(h, clock, 3.1, 65.2, gas=True) == []  # nothing while the foot is down
  got = _run(h, clock, 0.05, 65.2)  # let go
  assert len(got) == 1 and abs(got[0] - 65 * gh.MPH_TO_KPH) < 1e-6 and h.active
  data = json.loads((tmp_path / 'hold.json').read_text())
  assert data['active'] and abs(data['kph'] - 65 * gh.MPH_TO_KPH) < 1e-6


def test_metric_rounds_to_the_km_h(tmp_path):
  h, clock = _hold(tmp_path)
  for _ in range(310):
    h.update(True, 105.4 / 3.6, True, False, False, 100.0, True)
    clock.t += DT
  assert h.update(True, 105.4 / 3.6, False, False, False, 100.0, True) == 105


def test_a_short_press_doesnt_hold(tmp_path):
  h, clock = _hold(tmp_path)
  _run(h, clock, 2.5, 65, gas=True)
  assert _run(h, clock, 1.0, 65) == [] and not h.active


def test_not_in_town_or_disengaged_or_switched_off(tmp_path):
  h, clock = _hold(tmp_path)
  _run(h, clock, 4.0, 35, gas=True)
  assert _run(h, clock, 0.1, 35) == [] and not h.active  # under 40 mph
  _run(h, clock, 4.0, 65, gas=True, engaged=False)
  assert _run(h, clock, 0.1, 65, engaged=False) == []
  off, clock2 = _hold(tmp_path, on=False)
  _run(off, clock2, 4.0, 65, gas=True)
  assert _run(off, clock2, 0.1, 65) == [] and not off.active


def _held(tmp_path, mph=65):
  h, clock = _hold(tmp_path)
  _run(h, clock, 3.2, mph, gas=True)
  _run(h, clock, 0.1, mph)
  assert h.active
  return h, clock


def test_the_brake_or_a_button_ends_it(tmp_path):
  h, clock = _held(tmp_path)
  _run(h, clock, 0.05, 64, brake=True)
  assert not h.active and not json.loads((tmp_path / 'hold.json').read_text())['active']
  h, clock = _held(tmp_path)
  _run(h, clock, 0.05, 65, button=True)
  assert not h.active


def test_a_real_slowdown_ends_it_and_it_never_comes_back_by_itself(tmp_path):
  h, clock = _held(tmp_path)
  _run(h, clock, 5.0, 58)  # 7 mph down (the model's mild hold back, a lead): still on
  assert h.active
  _run(h, clock, 0.1, 54)  # 11 mph down: traffic or an exit
  assert not h.active
  _run(h, clock, 5.0, 65)  # back up by itself: no hold
  assert not h.active


def test_under_40_ends_it_even_from_a_slow_hold(tmp_path):
  h, clock = _held(tmp_path, mph=45)
  _run(h, clock, 0.1, 39)
  assert not h.active


def test_a_set_speed_changed_otherwise_ends_it(tmp_path):
  h, clock = _held(tmp_path)
  _run(h, clock, 0.1, 65, v_cruise=55 * gh.MPH_TO_KPH)  # speed limit assist, say
  assert not h.active


def test_holding_again_sets_a_new_speed(tmp_path):
  h, clock = _held(tmp_path)
  _run(h, clock, 3.2, 72, gas=True)
  got = _run(h, clock, 0.1, 72)
  assert len(got) == 1 and abs(got[0] - 72 * gh.MPH_TO_KPH) < 1e-6 and h.active


def test_the_planner_only_believes_a_fresh_hold(tmp_path):
  h, clock = _held(tmp_path)
  r = gh.HoldReader(tmp_path / 'hold.json', clock)
  assert abs(r.speed() - 65 * gh.MPH_TO_KPH / 3.6) < 1e-6
  _run(h, clock, 3.0, 65)  # card keeps writing while it's on
  r.next_look = 0
  assert r.speed() is not None
  clock.t += gh.FRESH_S + 0.5  # card stopped writing (crashed, offroad)
  r.next_look = 0
  assert r.speed() is None
  assert gh.HoldReader(tmp_path / 'none.json', clock).speed() is None


def test_lift_only_lifts_a_mild_hold_back():
  v_hold = 65 * MPH
  # the model holding back a little on a clear freeway: lifted to the cruise accel
  assert gh.lift(-0.1, 0.4, v_hold - 2.0, v_hold) == 0.4
  # drifting down toward the model's own slower speed: lifted
  assert gh.lift(-0.5, 0.4, v_hold - 2.0, v_hold) == 0.4
  # firm braking (a cut-in the radar hasn't got yet): left alone
  assert gh.lift(-1.2, 0.4, v_hold - 2.0, v_hold) == -1.2
  # a real slowdown in the plan (traffic, a curve, an exit): left alone
  assert gh.lift(-0.2, 0.4, v_hold - 6.0, v_hold) == -0.2
  # never more than the cruise accel, never below the model
  assert gh.lift(0.5, 0.2, v_hold, v_hold) == 0.5
  # blended in between: no step
  mid = gh.lift(-0.8, 0.3, v_hold - 2.0, v_hold)
  assert -0.8 < mid < 0.3


def test_a_drive_the_model_would_take_at_60_stays_at_65():
  """The model wants 60 mph (traffic at 65); planner: min(model, cruise toward the set speed). Without a hold the car
  drops to 60; with one it stays at 65. Then the model plans a real slowdown: the car slows with it."""
  dt = 0.05
  def drive(hold, seconds=60.0, slow_at=None):
    v, vs = 65 * MPH, []
    for n in range(int(seconds / dt)):
      t = n * dt
      want = 60 * MPH if slow_at is None or t < slow_at else 40 * MPH  # the model's own speed
      a_model = max(-1.5, min(1.0, 0.2 * (want - v)))  # drifting to its own speed, gently
      plan_min = min(v, want)
      a_cruise = max(-0.5, min(1.0, 0.5 * (65 * MPH - v)))
      a_e2e = gh.lift(a_model, a_cruise, plan_min, 65 * MPH) if hold else a_model
      v += min(a_e2e, a_cruise) * dt
      vs.append(v)
    return vs
  assert abs(drive(False)[-1] - 60 * MPH) < 0.3
  assert abs(drive(True)[-1] - 65 * MPH) < 0.3
  slowed = drive(True, seconds=40.0, slow_at=10.0)
  assert slowed[-1] < 45 * MPH  # the model's real slowdown wins


def test_a_close_lead_going_faster_is_followed_up_to_10_over():
  lf, v_hold = gh.LeadFollow(0.05), 65 * MPH
  # the lead 30 m ahead at 70: followed at 70
  assert abs(lf.update(v_hold, v_hold, True, 30.0, 70 * MPH) - 70 * MPH) < 1e-6
  # the lead at 85: at most 75
  assert abs(lf.update(v_hold, 70 * MPH, True, 30.0, 85 * MPH) - 75 * MPH) < 1e-6


def test_a_slower_far_or_missing_lead_keeps_the_held_speed():
  v_hold = 65 * MPH
  assert gh.LeadFollow(0.05).update(v_hold, v_hold, True, 30.0, 60 * MPH) == v_hold  # slower: the MPC handles it
  assert gh.LeadFollow(0.05).update(v_hold, v_hold, True, 120.0, 75 * MPH) == v_hold  # far ahead: not chased
  assert gh.LeadFollow(0.05).update(v_hold, v_hold, False, 30.0, 75 * MPH) == v_hold  # no lead


def test_once_the_lead_is_gone_it_eases_back_to_the_held_speed():
  dt, v_hold = 0.05, 65 * MPH
  lf = gh.LeadFollow(dt)
  lf.update(v_hold, 72 * MPH, True, 30.0, 72 * MPH)
  # 3.5 s gap at 72: still following (keeps on to 4 s)
  assert abs(lf.update(v_hold, 72 * MPH, True, 3.5 * 72 * MPH, 72 * MPH) - 72 * MPH) < 1e-6
  # the lead changes lanes: eases down, no step
  v1 = lf.update(v_hold, 72 * MPH, False, 0.0, 0.0)
  assert 72 * MPH - gh.COAST_A * dt - 1e-6 <= v1 < 72 * MPH
  for _ in range(400):  # 20 s
    v = lf.update(v_hold, 70 * MPH, False, 0.0, 0.0)
  assert v == v_hold


def test_following_is_flagged_only_behind_a_close_faster_lead():
  # the planner caps the speeding up (FOLLOW_A_MAX) only while this is set
  lf, v_hold = gh.LeadFollow(0.05), 65 * MPH
  lf.update(v_hold, v_hold, True, 30.0, 70 * MPH)
  assert lf.following
  lf.update(v_hold, v_hold, True, 30.0, 60 * MPH)
  assert not lf.following
  lf.update(v_hold, v_hold, True, 30.0, 70 * MPH)
  lf.reset()
  assert not lf.following
  assert 0.0 < gh.FOLLOW_A_MAX <= 1.0
