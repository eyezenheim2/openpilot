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


def test_card_keeps_the_hold_through_a_slowdown(tmp_path):
  # the planner decides whether a slowdown ends it (it knows about the car ahead); card only ends it for the driver
  h, clock = _held(tmp_path)
  _run(h, clock, 5.0, 45)
  assert h.active and json.loads((tmp_path / 'hold.json').read_text())['active']


def test_it_only_raises_the_set_speed(tmp_path):
  # set 65, the car only at 30 (the model holding back): the gas up to 51 and let go: the set speed stays 65
  h, clock = _hold(tmp_path)
  set65 = 65 * gh.MPH_TO_KPH
  assert _run(h, clock, 4.0, 51, gas=True, v_cruise=set65) == []
  assert _run(h, clock, 0.5, 51, v_cruise=set65) == []
  assert h.active and abs(h.hold_kph - set65) < 1e-6  # held at 65: openpilot keeps going up to it
  assert abs(json.loads((tmp_path / 'hold.json').read_text())['kph'] - set65) < 1e-6
  # let go over it (70): raised
  got = _run(h, clock, 3.2, 70, gas=True, v_cruise=set65) + _run(h, clock, 0.1, 70, v_cruise=set65)
  assert len(got) == 1 and abs(got[0] - 70 * gh.MPH_TO_KPH) < 1e-6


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


class _Hold:
  """A stand-in HoldReader."""
  def __init__(self, mph=65, since=1.0):
    self.h = (mph * MPH, since)

  def hold(self):
    return self.h


def _ph(mph=65, since=1.0):
  return gh.PlannerHold(_Hold(mph, since))


def test_a_car_ahead_that_slows_you_down_keeps_the_hold():
  p = _ph()
  for mph in range(65, 39, -1):  # a car ahead, 30 m, takes us down to 40
    assert p.update(mph * MPH, False, True, 30.0) == 65 * MPH
  assert p.close
  for mph in range(40, 66):  # it speeds up and pulls away (we follow gently): still held, back up to 65
    assert p.update(mph * MPH, False, True, 200.0) == 65 * MPH
  assert not p.close


def test_a_real_slowdown_ends_it_and_it_never_comes_back_by_itself():
  p = _ph()
  assert p.update(58 * MPH, False, False, 0.0) == 65 * MPH  # 7 mph down with no car: the model's mild hold back
  assert p.update(54 * MPH, False, False, 0.0) is None  # 11 mph down with no car ahead: an exit, a curve
  assert p.update(65 * MPH, False, False, 0.0) is None  # back up by itself: no hold
  assert _ph(since=2.0).update(65 * MPH, False, False, 0.0) == 65 * MPH  # a new hold is a new hold


def test_under_40_with_no_car_ahead_ends_it_even_from_a_slow_hold():
  p = _ph(45)
  assert p.update(41 * MPH, False, False, 0.0) == 45 * MPH
  assert p.update(39 * MPH, False, False, 0.0) is None


def test_the_gas_down_while_slow_doesnt_end_it_until_you_let_go():
  p = _ph()
  assert p.update(50 * MPH, True, False, 0.0) == 65 * MPH  # the gas is down: not yet
  assert p.update(50 * MPH, False, False, 0.0) is None  # let go there, no car ahead: a real slowdown


def test_the_held_speed_is_never_passed_and_close_only_behind_a_close_car():
  # nothing raises the target over the held speed any more: a faster car ahead is let go
  assert not hasattr(gh, 'LeadFollow') and not hasattr(gh, 'FOLLOW_MAX_MPH')
  p = _ph()
  assert p.update(65 * MPH, False, True, 30.0) == 65 * MPH and p.close  # close: the speeding up is capped
  assert p.update(65 * MPH, False, True, 150.0) == 65 * MPH and not p.close  # past the 4 s gap
  assert p.update(65 * MPH, False, False, 0.0) == 65 * MPH and not p.close
  assert 0.0 < gh.FOLLOW_A_MAX <= 1.0


def test_the_planner_hold_needs_the_cards_hold():
  class _NoHold:
    def hold(self):
      return None
  assert gh.PlannerHold(_NoHold()).update(65 * MPH, False, False, 0.0) is None
