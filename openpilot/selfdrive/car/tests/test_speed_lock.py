"""Hold the gas 3 s to set the speed (speed_lock.py)."""
import json
import math

import pytest

from openpilot.selfdrive.car import speed_lock as gh

MPH = 1 / gh.MS_TO_MPH
DT = 0.01  # card's 100 Hz


class _Clock:
  def __init__(self):
    self.t = 100.0

  def __call__(self):
    return self.t


def _hold(tmp_path, on=True, hold_s=3.0, round5=False, log=None):
  clock = _Clock()
  return gh.SpeedLock(lambda: (on, hold_s, round5), tmp_path / 'hold.json', clock, log or (lambda e: None)), clock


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
  _run(h, clock, 4.0, 23, gas=True)
  assert _run(h, clock, 0.1, 23) == [] and not h.active  # under 25 mph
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
  _run(h, clock, 3.2, 68, gas=True)
  got = _run(h, clock, 0.1, 68)
  assert len(got) == 1 and abs(got[0] - 68 * gh.MPH_TO_KPH) < 1e-6 and h.active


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


def test_a_planned_full_stop_is_never_lifted():
  # a red light far ahead: the model plans a stop and starts with gentle slowing, its plan still near the held speed
  # over the next PLAN_S s. Without a planned stop that's its holding back (lifted); with one it goes through.
  v_hold = 45 * MPH
  assert gh.lift(-0.4, 0.3, v_hold - 2.0, v_hold) == pytest.approx(0.3)
  assert gh.lift(-0.4, 0.3, v_hold - 2.0, v_hold, plan_stops=True) == -0.4
  assert gh.lift(0.2, 0.3, v_hold, v_hold, plan_stops=True) == 0.2  # never below the model either way
  p = gh.PlannerHold(reader=None, dt=0.05, log=lambda e: None, ended_path=None)
  assert p.lift(-0.4, 0.3, v_hold - 2.0, v_hold, True) == -0.4


def test_the_model_slows_for_a_car_the_moment_its_seen():
  """Dec 14 9:29:26: at 70 mph the camera saw a ~50 mph car 117 m ahead (judged at 65-70 mph). DTRv6 eased off -0.14
  to -0.53 and the hold lifted it to ~0 until the driver braked hard 35-46 m behind it."""
  log = []
  p = _ph(70, log=log.append)
  v = 70 * MPH
  assert p.update(v, False, False, 0.0) == 70 * MPH
  assert p.lift(-0.3, 0.0, v, v) == pytest.approx(0.0)  # no car seen: the mild holding back is lifted, as before
  assert p.update(v, False, True, 117.0) == 70 * MPH  # a car far ahead (not close): the hold stays on ...
  assert not p.close and p.lead_seen
  assert p.lift(-0.14, 0.0, v, v) == -0.14  # ... and the model's easing off goes through
  assert p.lift(-0.53, 0.0, v, v) == -0.53
  for mph in range(70, 49, -1):  # it slows to the car's 50 mph: not a "real slowdown", the hold stays on
    assert p.update(mph * MPH, False, True, 60.0) == 70 * MPH
  # the car moves over: still the model's own for LEAD_KEEP_S (no flicker), then lifted again
  for _ in range(int(gh.LEAD_KEEP_S / p.dt) - 1):
    p.update(50 * MPH, False, False, 0.0)
    assert p.lift(-0.2, 0.3, 50 * MPH, 70 * MPH) == -0.2
  p.update(50 * MPH, False, False, 0.0)
  p.update(50 * MPH, False, False, 0.0)
  assert not p.lead_seen and p.lift(-0.2, 0.3, 69 * MPH, 70 * MPH) == pytest.approx(0.3)
  assert p.stats['lead_s'] > 0  # the hold log says how long the model slowed for a car on its own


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
    self.why = ''

  def hold(self):
    return self.h


def _ph(mph=65, since=1.0, log=None):
  return gh.PlannerHold(_Hold(mph, since), log=log or (lambda e: None), ended_path=None)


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


def test_under_25_with_no_car_ahead_ends_it_even_from_a_slow_hold():
  p = _ph(30)
  assert p.update(26 * MPH, False, False, 0.0) == 30 * MPH
  assert p.update(24 * MPH, False, False, 0.0) is None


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
    why = ''

    def hold(self):
      return None
  assert gh.PlannerHold(_NoHold(), log=lambda e: None, ended_path=None).update(65 * MPH, False, False, 0.0) is None


def test_city_streets_from_25_mph(tmp_path):
  h, clock = _hold(tmp_path)
  _run(h, clock, 3.2, 26, gas=True, v_cruise=20 * gh.MPH_TO_KPH)
  got = _run(h, clock, 0.01, 26, v_cruise=20 * gh.MPH_TO_KPH)
  assert len(got) == 1 and abs(got[0] - 26 * gh.MPH_TO_KPH) < 1e-6 and h.active


def test_never_over_70(tmp_path):
  assert gh.CEILING_MPH == 70 and gh.CEILING_KPH / gh.MPH_TO_KPH <= 70.0
  h, clock = _hold(tmp_path)
  _run(h, clock, 3.2, 78, gas=True, v_cruise=65 * gh.MPH_TO_KPH)
  got = _run(h, clock, 0.05, 78, v_cruise=65 * gh.MPH_TO_KPH)
  assert len(got) == 1 and abs(got[0] - 70 * gh.MPH_TO_KPH) < 1e-6  # let go at 78: 70
  # let go at 70 exactly: 70
  h, clock = _hold(tmp_path)
  _run(h, clock, 3.2, 70, gas=True, v_cruise=60 * gh.MPH_TO_KPH)
  got = _run(h, clock, 0.05, 70, v_cruise=60 * gh.MPH_TO_KPH)
  assert len(got) == 1 and abs(got[0] - 70 * gh.MPH_TO_KPH) < 1e-6
  # the set speed already over 70 (the buttons): no hold
  h, clock = _hold(tmp_path)
  _run(h, clock, 3.2, 65, gas=True, v_cruise=75 * gh.MPH_TO_KPH)
  assert _run(h, clock, 0.1, 65, v_cruise=75 * gh.MPH_TO_KPH) == [] and not h.active
  # km/h: 112 at most
  h, clock = _hold(tmp_path)
  for _ in range(310):
    h.update(True, 140 / 3.6, True, False, False, 100.0, True)
    clock.t += DT
  assert h.update(True, 140 / 3.6, False, False, False, 100.0, True) == gh.CEILING_KPH


def test_a_foot_resting_on_the_pedal_doesnt_hold(tmp_path):
  events = []
  h, clock = _hold(tmp_path, log=events.append)
  for i in range(400):  # 4 s with the gas "down" while the car slows from 55 to 51 (a resting foot)
    h.update(True, (55 - i / 100) * MPH, True, False, False, 40 * gh.MPH_TO_KPH, False)
    clock.t += DT
  assert h.update(True, 51 * MPH, False, False, False, 40 * gh.MPH_TO_KPH, False) is None and not h.active
  assert 'coasted' in events[-1]['result']
  # holding a steady speed with the gas (no gain) still holds
  h, clock = _hold(tmp_path)
  _run(h, clock, 3.2, 55, gas=True, v_cruise=40 * gh.MPH_TO_KPH)
  assert len(_run(h, clock, 0.1, 55, v_cruise=40 * gh.MPH_TO_KPH)) == 1


def test_round_to_5_and_the_hold_time_setting(tmp_path):
  h, clock = _hold(tmp_path, round5=True)
  _run(h, clock, 3.2, 63, gas=True)
  got = _run(h, clock, 0.1, 63)
  assert len(got) == 1 and abs(got[0] - 65 * gh.MPH_TO_KPH) < 1e-6
  h, clock = _hold(tmp_path, hold_s=5.0)
  _run(h, clock, 4.0, 65, gas=True)
  assert _run(h, clock, 0.1, 65) == []  # 4 s isn't enough with 5 s set
  assert [gh.hold_time(i) for i in (0, 1, 2, 3, None, 9)] == [2.0, 3.0, 4.0, 5.0, 3.0, 3.0]


def test_the_hold_log_has_why(tmp_path):
  events = []
  h, clock = _hold(tmp_path, log=events.append)
  _run(h, clock, 3.2, 65, gas=True)
  _run(h, clock, 1.0, 65)
  _run(h, clock, 0.05, 64, brake=True)
  assert events[0]['result'] == 'raised' and events[0]['hold'] == 65
  assert events[-1]['ev'] == 'end' and events[-1]['why'] == 'brake'
  assert json.loads((tmp_path / 'hold.json').read_text())['why'] == 'brake'
  # the planner's numbers, when a real slowdown ends it
  logged = []
  p = _ph(log=logged.append)
  p.update(65 * MPH, False, False, 0.0)
  p.lift(-0.1, 0.4, 64 * MPH, 65 * MPH)  # lifted
  p.lift(-1.3, 0.4, 64 * MPH, 65 * MPH)  # the model braking firmly: not lifted
  assert p.update(50 * MPH, False, False, 0.0) is None
  done = logged[-1]
  assert done['ev'] == 'hold done' and 'real slowdown' in done['why'] and done['held_mph'] == 65
  assert done['lifted_s'] > 0 and done['firm_s'] > 0 and done['firm_model_a'] == {'-1.3': 0.05}
  # append_log writes JSON lines, and moves a full file aside
  log_path = tmp_path / 'g' / 'locks.jsonl'
  gh.append_log({'ev': 'x'}, log_path)
  assert json.loads(log_path.read_text().splitlines()[-1])['ev'] == 'x'


def test_relaxed_all_through_the_hold():
  p = _ph()
  p.update(65 * MPH, False, False, 0.0)
  assert p.a_max() == gh.HOLD_A_MAX
  p.update(65 * MPH, False, True, 30.0)  # a car appears 30 m ahead: a cut-in, no speeding up at first ...
  assert p.a_max() == 0.0
  for _ in range(int(gh.CUTIN_S / p.dt) + 2):
    p.update(65 * MPH, False, True, 30.0)
  assert p.a_max() == gh.FOLLOW_A_MAX < gh.HOLD_A_MAX  # ... then the gentle cap behind a close car


def test_back_up_to_the_locked_speed_gently_and_gradually():
  # Dec 13, 6:38:04: a car ahead moved over, the old cap (0.8) was asked for at once and the car overshot to 1.58 m/s2
  p = _ph()
  p.update(48 * MPH, False, False, 0.0)
  assert gh.FOLLOW_A_MAX <= gh.HOLD_A_MAX <= gh.OPEN_A_MAX <= 0.7  # Dec 22: faster (was 0.4), still under the 0.8 that overshot
  assert (65 - 50) * MPH / gh.HOLD_A_MAX >= 11.0  # 50 to 65 mph: 11 s or more
  # the planner caps a_cruise with a_max(its last output); a_cruise is one of its min() candidates, so it caps all
  a, steps = -0.15, []
  for _ in range(100):
    a = min(2.0, p.a_max(a))  # nothing else holding back: the cap alone
    steps.append(a)
  assert steps[0] == gh.HOLD_JERK * p.dt  # from a light brake: from 0, a step of one jerk tick, not straight to the cap
  assert all(b - a <= gh.HOLD_JERK * p.dt + 1e-9 for a, b in zip(steps, steps[1:]))
  assert steps[-1] == gh.HOLD_A_MAX and max(steps) == gh.HOLD_A_MAX
  assert 1.5 <= steps.index(gh.HOLD_A_MAX) * p.dt <= 3.0  # up to the cap in about 2 s: as smooth as the drive's best
  assert p.a_max(gh.HOLD_A_MAX) == gh.HOLD_A_MAX  # at the cap: stays there
  for _ in range(int(gh.CUTIN_S / p.dt) + 2):
    p.update(48 * MPH, False, True, 30.0)  # a car close ahead (past the cut-in pause)
  assert p.a_max(gh.HOLD_A_MAX) == gh.FOLLOW_A_MAX


def test_the_screen_hears_of_start_and_end(tmp_path):
  r = _Hold(65, 1.0)
  ended = tmp_path / 'ended.json'
  w = gh.HoldWatch(r, ended)
  kph, ev = w.update()
  assert ev == [('start', 65 * MPH * 3.6)] and abs(kph - 65 * gh.MPH_TO_KPH) < 0.01
  assert w.update()[1] == []
  r.h, r.why = None, 'brake'  # card ended it
  assert w.update() == (None, [('end', 'brake')])
  r.h, r.why = (70 * MPH, 2.0), ''
  assert w.update()[1][0][0] == 'start'
  ended.write_text(json.dumps({'since': 2.0}))  # the planner ended it: a real slowdown
  assert w.update() == (None, [('end', 'slowdown')])
  assert w.update() == (None, [])


def test_the_border_purple_dim_or_off():
  held = 65 * gh.MPH_TO_KPH
  assert gh.border_level(None, 65 * MPH, False, 0.0) == 0.0  # no lock
  assert gh.border_level(held, 64 * MPH, False, 0.0) == 1.0  # locked, keeping your speed
  assert gh.border_level(held, 64 * MPH, True, 200.0) == 1.0  # a car ahead, but far
  assert gh.border_level(held, 50 * MPH, True, 30.0) == gh.BORDER_DIM  # a close car holding you under it: dimmer
  assert gh.border_level(held, 65 * MPH, True, 30.0) == 1.0  # close, but at the locked speed: you're keeping it


# Back on after a red light, and off for people ahead

def _red_light(p, held=45, stop_s=30.0, steer=0.0, blinker=False, lead=False, people=False, limit=None, go_mph=25,
               slowing_plan=False, dt=0.05):
  """A hold at held mph, openpilot stops for a light by itself (it ends there), stands stop_s, then the light turns
  green and it pulls away to go_mph. Returns what update() gave each step pulling away: (mph, held m/s or None)."""
  v = held * MPH
  while v > 0:  # slowing for the light: a planned stop
    p.observe(v, steer, False, people)
    p.update(v, False, False, 0.0, plan_min_v=0.0, plan_stops=True, speed_limit=limit)
    v = max(0.0, v - 1.5 * dt)
  for _ in range(int(stop_s / dt)):  # standing at the light
    p.observe(0.0, steer, blinker, people)
    p.update(0.0, False, lead, 6.0, plan_min_v=0.0, plan_stops=False, speed_limit=limit)
  out = []
  while v < go_mph * MPH:  # green: openpilot pulls away
    v += 1.5 * dt
    p.observe(v, steer, blinker, people)
    plan = v - 3.0 if slowing_plan else v
    out.append((v / MPH, p.update(v, False, lead, 6.0 + v, plan_min_v=plan, plan_stops=False, speed_limit=limit)))
  return out


def test_back_on_after_a_red_light_going_straight_on():
  log = []
  p = _ph(45, log=log.append)
  went = _red_light(p)
  first_on = next(mph for mph, h in went if h is not None)
  assert gh.RESUME_MPH <= first_on < gh.RESUME_MPH + 1  # back on at 15 mph
  assert all(h == 45 * MPH for mph, h in went if mph >= first_on)  # and stays on pulling away
  assert any(e['ev'] == 'back on' and e['held_mph'] == 45 and 30.0 <= e['stop_s'] <= 30.5 for e in log)


@pytest.mark.parametrize('why', ['turn signal', 'wheel turned', 'long stop', 'car close ahead', 'person', 'over the limit',
                                 'switched off', 'model slowing'])
def test_not_back_on(why):
  p = _ph(45)
  if why == 'switched off':
    p.settings = lambda: (False, True)
  went = _red_light(p, blinker=why == 'turn signal', steer=90.0 if why == 'wheel turned' else 0.0,
                    stop_s=150.0 if why == 'long stop' else 30.0, lead=why == 'car close ahead', people=why == 'person',
                    limit=30 * MPH if why == 'over the limit' else None, slowing_plan=why == 'model slowing')
  assert all(h is None for _, h in went)


def test_under_the_speed_limit_it_comes_back():
  assert any(h for _, h in _red_light(_ph(45), limit=45 * MPH))
  # Dec 14: 30 held in a 25 and 50 in a 45 were refused (any amount over): up to 10 over comes back
  assert any(h for _, h in _red_light(_ph(30), held=30, limit=25 * MPH))
  assert any(h for _, h in _red_light(_ph(50), held=50, limit=45 * MPH))
  assert not any(h for _, h in _red_light(_ph(50), held=50, limit=35 * MPH))  # 15 over: no


def test_the_brake_at_the_light_ends_it_for_good():
  p = _ph(45)
  r = p.reader
  v = 45 * MPH
  while v > 0:
    p.observe(v)
    p.update(v, False, False, 0.0, plan_min_v=0.0, plan_stops=True)
    v = max(0.0, v - 1.5 * 0.05)
  assert p.pending is not None
  r.h, r.why = None, 'brake'  # card ended it
  p.observe(0.0)
  assert p.update(0.0, False, False, 0.0) is None and p.pending is None


def test_back_on_and_the_next_light_ends_it_again_and_it_comes_back_again():
  p = _ph(45)
  assert any(h for _, h in _red_light(p, go_mph=20))  # back on, still under the 35 mph line
  assert p.resumed
  went = _red_light(p, held=20)  # the next light, from 20 mph: ends under 10 mph, back on after it
  assert went[-1][1] == 45 * MPH


def test_a_person_ahead_ends_it_for_good():
  log = []
  p = _ph(45, log=log.append)
  p.observe(45 * MPH)
  assert p.update(45 * MPH, False, False, 0.0) == 45 * MPH
  p.observe(45 * MPH, people=True)
  assert p.update(45 * MPH, False, False, 0.0) is None
  assert any(e['ev'] == 'hold done' and e['why'] == 'person or bike ahead' for e in log)
  for _ in range(400):  # 20 s later, nobody there: still off (not a slowdown: it doesn't come back)
    p.observe(45 * MPH)
    assert p.update(45 * MPH, False, False, 0.0, plan_min_v=45 * MPH) is None


def test_people_switched_off_dont_end_it():
  p = _ph(45)
  p.settings = lambda: (True, False)
  p.observe(45 * MPH, people=True)
  assert p.update(45 * MPH, False, False, 0.0) == 45 * MPH


def test_settings_that_cant_be_read_mean_no_coming_back():
  p = _ph(45)
  p.settings = lambda: 1 / 0
  assert all(h is None for _, h in _red_light(p))


def test_the_screen_hears_of_a_person_and_of_back_on(tmp_path):
  ended = tmp_path / 'ended.json'
  r = _Hold(45, 1.0)
  w = gh.HoldWatch(r, ended)
  p = gh.PlannerHold(r, log=lambda e: None, ended_path=ended)
  assert w.update()[1][0][0] == 'start'
  _red_light(p, go_mph=10)  # ended at the light, not back on yet
  assert w.update() == (None, [('end', 'slowdown')])
  _red_light(p, held=10, stop_s=0.0, go_mph=20)  # ... and now back on
  assert w.update()[1] == [('start', 45 * MPH * 3.6)]
  p.observe(20 * MPH, people=True)
  p.update(20 * MPH, False, False, 0.0)
  assert w.update() == (None, [('end', 'pedestrian')])

def test_firm_braking_counts_earlier_on_the_freeway():
  assert gh.firm_a(None) == gh.MODEL_FIRM_A and gh.firm_a(30 * MPH) == gh.MODEL_FIRM_A
  assert gh.firm_a(65 * MPH) == pytest.approx(gh.MODEL_FIRM_A_FAST)
  assert gh.MODEL_FIRM_A < gh.firm_a(48 * MPH) < gh.MODEL_FIRM_A_FAST
  v = 70 * MPH
  assert gh.lift(-0.75, 0.0, v, v, v_ego=v) == -0.75  # at 70: -0.75 is firm, not lifted
  assert gh.lift(-0.55, 0.0, v, v, v_ego=30 * MPH) == pytest.approx(0.0)  # in town -0.55 is still lifted ...
  assert gh.lift(-0.55, 0.0, v, v, v_ego=v) < -0.3  # ... at 70 it mostly isn't
  assert gh.lift(-0.2, 0.0, v, v, v_ego=v) == pytest.approx(0.0)  # mild holding back still lifted at 70


def test_the_model_slowing_for_a_while_on_the_freeway_goes_through():
  """Stopped traffic too far ahead to be seen as a car: the model keeps slowing; after SUSTAIN_S it's its own."""
  p = _ph(70)
  v = 70 * MPH
  p.update(v, False, False, 0.0)
  n = int(gh.SUSTAIN_S / p.dt)
  for _ in range(n - 1):
    assert p.lift(-0.45, 0.0, v, v) > -0.2  # mostly lifted at first (a dip is a dip)
  outs = [p.lift(-0.45, 0.0, v, v) for _ in range(3)]
  assert outs[-1] == -0.45  # 2 s without a break: the model's own
  assert p.lift(-0.2, 0.0, v, v) == -0.2  # still its own while it eases off ...
  assert p.lift(-0.05, 0.0, v, v) == pytest.approx(0.0)  # ... until it's back to -0.1
  assert p.stats['sustain_s'] > 0
  # in town (under SUSTAIN_MPH) the same slowing stays lifted
  p = _ph(35)
  v = 35 * MPH
  p.update(v, False, False, 0.0)
  for _ in range(n * 2):
    out = p.lift(-0.45, 0.0, v, v)
  assert out == pytest.approx(0.0)


def test_a_cut_in_stops_the_speeding_up():
  p = _ph(65)
  v = 60 * MPH
  p.update(v, False, False, 0.0)
  assert p.a_max() == gh.HOLD_A_MAX
  p.update(v, False, True, 25.0)  # a car appears 25 m ahead at 60 mph (under 2 s)
  assert p.cut_in and p.a_max() == 0.0 and p.a_max(0.3) == 0.0
  for _ in range(int(gh.CUTIN_S / p.dt) + 2):
    p.update(v, False, True, 40.0)
  assert not p.cut_in and p.a_max() == gh.FOLLOW_A_MAX  # 3 s later: the usual gentle cap behind a close car
  # a car followed steadily that gets a bit closer isn't a cut-in
  p = _ph(65)
  p.update(v, False, True, 60.0)
  for d in range(59, 40, -1):
    p.update(v, False, True, float(d))
  assert not p.cut_in
  # far ahead isn't one either
  p = _ph(65)
  p.update(v, False, True, 90.0)
  assert not p.cut_in


def test_over_the_speed_limit_the_model_slows_as_it_likes():
  p = _ph(70)
  v = 70 * MPH
  p.update(v, False, False, 0.0, v, False, 55 * MPH)  # 70 held in a 55: more than 10 over
  assert p.over_limit and p.lift(-0.3, 0.0, v, v) == -0.3
  assert p.update(v, False, False, 0.0, v, False, 65 * MPH) == 70 * MPH  # 70 in a 65: within 10, lifted as before
  assert not p.over_limit and p.lift(-0.3, 0.0, v, v) == pytest.approx(0.0)
  p.update(v, False, False, 0.0, v, False, None)  # no known limit: as before
  assert not p.over_limit


@pytest.mark.parametrize('limit', [25, 30, 35, 45, 55])
def test_exactly_ten_over_the_limit_is_held(limit):
  """Dec 17 2026: 40 held in a 30 counted as more than 10 over, by rounding, and the model slowed it to 28."""
  for held_kph in ((limit + 10) * gh.MPH_TO_KPH, math.ceil((limit + 10) * gh.MPH_TO_KPH)):  # as card has it, or whole km/h
    p, v = _ph(), limit * MPH
    p.reader.h = (held_kph / 3.6, 1.0)
    p.update(v, False, False, 0.0, v, False, limit * 0.44704)
    assert not p.over_limit and p.lift(-0.3, 0.0, v, held_kph / 3.6) == pytest.approx(0.0)
  p = _ph(limit + 11)
  p.update(v, False, False, 0.0, v, False, limit * 0.44704)
  assert p.over_limit and p.lift(-0.3, 0.0, v, (limit + 11) * MPH) == -0.3  # 11 over: the model slows as it likes


# The driver's pickup after a red light (a hand-tuned table)

def _back_on(p, held=30):
  """A hold at held mph ends at a light openpilot stops for; pulling away, it comes back on (15 mph)."""
  went = _red_light(p, held=held, go_mph=gh.RESUME_MPH + 0.5)
  assert went[-1][1] == held * MPH and p.pickup
  return went[-1][0] * MPH


def test_back_on_after_a_light_it_picks_up_like_the_driver():
  p = _ph(30)
  v = _back_on(p, 30)
  assert p.a_max() == pytest.approx(gh.pickup_a(v, 30 * MPH)) and p.a_max() > 1.0 > gh.HOLD_A_MAX
  a, steps = 0.3, []
  for _ in range(40):  # the cap rises to the driver's curve at PICKUP_JERK, not in one step
    a = p.a_max(a)
    steps.append(a)
  assert all(b - a <= gh.PICKUP_JERK * p.dt + 1e-9 for a, b in zip(steps, steps[1:]))
  # the model holding back while picking up is lifted to it (the model's plan isn't slowing below the speed now)
  assert p.lift(0.3, 1.2, v, 30 * MPH) == pytest.approx(1.2)
  # ... but not when the model plans to slow under the speed now (another light) or brakes firmly
  assert p.lift(0.3, 1.2, v - 5.0, 30 * MPH) == 0.3
  assert p.lift(-1.5, 1.2, v, 30 * MPH) == -1.5
  # a car further up the road doesn't stop the pickup; one near ahead does (the model slows for it)
  p.update(v, False, True, 120.0)
  assert p.lift(0.3, 1.2, v, 30 * MPH) == pytest.approx(1.2)
  for _ in range(5):
    p.update(v, False, True, 30.0)
  assert p.lift(0.3, 1.2, v, 30 * MPH) == 0.3
  for _ in range(int(gh.CUTIN_S / p.dt) + 2):
    p.update(v, False, True, 20.0)
  # a close car ahead: under LAUNCH_FREE_MPH still the driver's pickup (Dec 15: the gentle cap made pulling away
  # behind a car slow; the planner still follows the car), the usual gentle follow from there up
  assert v * gh.MS_TO_MPH < gh.LAUNCH_FREE_MPH and p.a_max(1.0) > 1.0
  for _ in range(int(gh.CUTIN_S / p.dt) + 2):
    p.update(25 * MPH, False, True, 25.0)
  a = 1.0
  for _ in range(100):
    a = p.a_max(a)
  assert a == gh.FOLLOW_A_MAX
  # up to the locked speed: the usual gentle hold from there
  p = _ph(30)
  _back_on(p, 30)
  p.update(29.2 * MPH, False, False, 0.0, plan_min_v=29 * MPH)
  assert not p.pickup and p.a_max() == gh.HOLD_A_MAX


def test_the_pickup_table_is_like_the_driver():
  """Dec 14 2026: the driver's own pickups took ~5 s from 15 to 30 mph."""
  assert list(gh.PICKUP_MPH) == sorted(gh.PICKUP_MPH) and len(gh.PICKUP_MPH) == len(gh.PICKUP_A)
  assert gh.pickup_a(15 * MPH, 50 * MPH) == gh.PICKUP_A[0] and gh.pickup_a(80 * MPH, 90 * MPH) == gh.PICKUP_A[-1]
  assert gh.pickup_a(29.9 * MPH, 30 * MPH) < gh.pickup_a(25 * MPH, 30 * MPH)  # eases off near the locked speed
  assert gh.pickup_a(30 * MPH, 30 * MPH) == pytest.approx(gh.PICKUP_EASE_A)
  v, a, t = 15 * MPH, 1.3, 0.0
  while v < 29 * MPH:
    a = min(gh.pickup_a(v, 30 * MPH), a + gh.PICKUP_JERK * 0.05)
    v += a * 0.05
    t += 0.05
  assert 4.0 <= t <= 6.0, t


def test_on_the_freeway_the_models_cruising_under_the_lock_is_lifted():
  """Dec 14 2026 night, lock 65: Chronos cruised at 53-56 mph planning ~54-55 (10 under 65). That counted as a "real
  slowdown" (PLAN_SLACK under the held speed), so it was never lifted and the driver had to set the lock again. A real
  slowdown is now one under the speed now."""
  p = _ph(65)
  v = 56 * MPH
  assert p.update(v, False, False, 0.0, plan_min_v=54 * MPH) == 65 * MPH
  assert p.lift(0.0, 0.4, 54 * MPH, 65 * MPH) == pytest.approx(0.4)  # picks back up toward 65
  assert p.lift(0.0, 0.4, 45 * MPH, 65 * MPH) == 0.0  # the model planning ~10 under the speed now: a real slowdown


def _gap_run(p, v, d0, rate, seconds):
  d = d0
  for _ in range(int(seconds / p.dt)):
    p.update(v, False, True, d)
    d += rate * p.dt
  return d


def test_a_car_well_ahead_pulling_away_doesnt_hold_you_back():
  """Dec 14 2026 night, lock 60: a car 90-112 m ahead at 56-58 mph, Chronos held 55 behind it the whole time."""
  p = _ph(60)
  v = 55 * MPH
  _gap_run(p, v, 95.0, 0.9, 1.0)
  assert p.lead_seen and not p.pulling_away  # not long enough yet
  assert p.lift(0.0, 0.4, v, 60 * MPH) == 0.0
  _gap_run(p, v, 96.0, 0.9, 3.5)
  assert p.pulling_away and p.lift(0.0, 0.4, v, 60 * MPH) == pytest.approx(0.4)


def test_a_car_well_ahead_that_isnt_pulling_away_still_counts():
  """The misjudged slower car (9:29:26): the gap shrinks, so the model's slowing for it goes through. A car keeping
  pace, or a close one pulling away, counts too."""
  for d0, rate in ((117.0, -9.0), (100.0, 0.0), (35.0, 2.0)):
    p = _ph(70)
    _gap_run(p, 60 * MPH, d0, rate, 4.0)
    assert not p.pulling_away, (d0, rate)
    assert p.lift(-0.3, 0.4, 60 * MPH, 70 * MPH) == -0.3, (d0, rate)


def test_a_new_car_ahead_starts_the_gap_over():
  p = _ph(60)
  v = 55 * MPH
  _gap_run(p, v, 95.0, 1.0, 4.0)
  assert p.pulling_away
  p.update(v, False, True, 60.0)  # a different car, 40 m closer
  assert not p.pulling_away


def test_pulling_away_from_a_stop_isnt_held_back():
  # Dec 15 2026, 7:06 / 7:14 / 7:16: a lock kept through a stop behind a car held the pickup to FOLLOW_A_MAX
  p = _ph()
  p.update(40 * MPH, False, False, 0.0)
  for _ in range(int(gh.CUTIN_S / p.dt) + 2):
    p.update(0.0, False, True, 5.0)  # stopped 5 m behind a car, the hold still on
  assert p.close
  assert p.a_max() >= 1.5  # the driver's own pickup, not 0.3
  a, t = 0.0, 0.0
  while a < 1.5:  # rising from a stop at PICKUP_JERK: about 1.5 s to 1.5 m/s2
    a = p.a_max(a)
    t += p.dt
  assert t <= 2.0
  p.update(12 * MPH, False, True, 9.0)
  assert p.a_max(1.5) >= 1.5


def test_past_20_mph_it_eases_down_to_the_hold_cap():
  p = _ph()
  p.update(40 * MPH, False, False, 0.0)
  for _ in range(int(gh.CUTIN_S / p.dt) + 2):
    p.update(10 * MPH, False, True, 12.0)
  assert p.a_max(1.5) >= 1.5
  for _ in range(int(gh.CUTIN_S / p.dt) + 2):
    p.update(22 * MPH, False, True, 15.0)  # past LAUNCH_FREE_MPH behind the car
  a, steps = 1.5, []
  for _ in range(100):
    a = p.a_max(a)
    steps.append(a)
  assert all(x - y <= gh.LAUNCH_EASE_JERK * p.dt + 1e-9 for x, y in zip([1.5] + steps, steps))  # no step down
  assert steps[-1] == gh.FOLLOW_A_MAX  # then the usual gentle cap
  assert 2.0 <= steps.index(gh.FOLLOW_A_MAX) * p.dt <= 3.0
  assert p.a_max(gh.FOLLOW_A_MAX) == gh.FOLLOW_A_MAX and not p.launch_ease


def test_a_cut_in_still_stops_the_pickup_from_a_stop():
  p = _ph()
  p.update(40 * MPH, False, False, 0.0)
  p.update(5 * MPH, False, True, 3.0)  # a car appears 3 m ahead while creeping
  assert p.cut_in and p.a_max(0.5) == 0.0


def _follow(p, v, d0, v_lead, seconds, said=None, a_lead=0.0):
  """Behind a car really going v_lead, that the camera says goes `said`. Returns the gap at the end."""
  d = d0
  for _ in range(int(seconds / p.dt)):
    p.update(v, False, True, d, v_lead=v_lead if said is None else said, a_lead=a_lead)
    d += (v_lead - v) * p.dt
  return d


def test_a_close_car_speeding_up_is_followed_up_to_the_lock():
  """Dec 22 2026 drive: the lead 2+ mph faster, Chronos asked for ~0 (110 s of 154) and the cap was 0.3 (44 s)."""
  p = _ph(60)
  v = 50 * MPH
  d = _follow(p, v, 45.0, v, 5.0)  # behind a car keeping pace: the model's own, the gentle cap
  assert p.close and not p.opening and p.lift(-0.05, 0.3, v, 60 * MPH) == -0.05 and p.a_max() == gh.FOLLOW_A_MAX
  _follow(p, v, d, 54 * MPH, 3.0)  # it speeds up
  assert p.close and p.opening
  assert p.a_max() == gh.OPEN_A_MAX and p.lift(-0.05, 0.7, v, 60 * MPH) == pytest.approx(0.7)
  a, steps = 0.0, []
  for _ in range(60):
    a = p.a_max(a)
    steps.append(a)
  assert all(y - x <= gh.OPEN_JERK * p.dt + 1e-9 for x, y in zip([0.0] + steps, steps)) and steps[-1] == gh.OPEN_A_MAX
  # firm braking, a planned stop and a planned real slowdown are still the model's
  assert p.lift(-1.2, 0.7, v, 60 * MPH) == -1.2
  assert p.lift(-0.2, 0.7, v, 60 * MPH, plan_stops=True) == -0.2
  assert p.lift(-0.2, 0.7, v - 6.0, 60 * MPH) == -0.2


def test_a_far_car_not_slowing_doesnt_hold_you_under_the_lock():
  p = _ph(60)
  v = 55 * MPH
  _follow(p, v, 100.0, v, 4.0)
  assert not p.close and not p.opening and p.lift(-0.05, 0.5, v, 60 * MPH) == pytest.approx(0.5)
  p = _ph(60)
  _follow(p, v, 100.0, 50 * MPH, 4.0)  # a slower one: the model slows for it
  assert p.lift(-0.05, 0.5, v, 60 * MPH) == -0.05


@pytest.mark.parametrize('said_mph', (65, 70, 75))
def test_a_slower_car_the_camera_thinks_is_fast_is_never_room(said_mph):
  """Dec 14 9:29:26: we do 70, a ~50 mph car 117 m ahead, judged at 65-70: the gap shrinks like a 50 mph car's."""
  p = _ph(70)
  v, d = 70 * MPH, 117.0
  while d > 30.0:
    p.update(v, False, True, d, v_lead=said_mph * MPH)
    assert p.room == 0.0 and not p.opening
    assert p.lift(-0.14, 0.4, v, v) == -0.14
    d += (50 - 70) * MPH * p.dt


@pytest.mark.parametrize('what', ('brakes', 'cut-in', 'gone', 'too near', 'no speed'))
def test_room_ends(what):
  p = _ph(60)
  v = 50 * MPH
  d = _follow(p, v, 45.0, 55 * MPH, 6.0)
  assert p.opening and p.room == 1.0
  if what == 'brakes':
    p.update(v, False, True, d, v_lead=55 * MPH, a_lead=-1.0)
  elif what == 'cut-in':
    p.update(v, False, True, 20.0, v_lead=55 * MPH)
    assert p.cut_in
  elif what == 'gone':
    p.update(v, False, False, 0.0)
  elif what == 'no speed':
    p.update(v, False, True, d)
  else:
    p = _ph(60)
    _follow(p, v, 15.0, 53 * MPH, 4.0)
  assert not p.opening and p.room == 0.0 and p.lift(-0.3, 0.5, v, 60 * MPH) == -0.3


def test_it_eases_off_when_the_car_ahead_stops_pulling_away():
  p = _ph(60)
  v = 50 * MPH
  d = _follow(p, v, 45.0, 55 * MPH, 6.0)
  a, out = gh.OPEN_A_MAX, []
  a = p.a_max(a)
  for _ in range(60):  # now it only keeps pace
    p.update(v, False, True, d, v_lead=v)
    a = p.a_max(a)
    out.append((a, p.lift(0.0, a, v, 60 * MPH)))
  assert not p.opening and out[-1] == (gh.FOLLOW_A_MAX, 0.0)
  assert all(x[0] - y[0] <= gh.LAUNCH_EASE_JERK * p.dt + 1e-9 for x, y in zip(out, out[1:]))
  assert all(x[1] - y[1] <= 0.1 for x, y in zip(out, out[1:]))  # no jerk
