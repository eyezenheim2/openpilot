"""Hold the gas to set the speed (GasHoldSetSpeed): on the freeway, keep the gas down for HOLD_S seconds and let go,
and openpilot keeps the speed you let go at, even where the driving model would rather go slower.

card's side (GasHold, from selfdrive/car/cruise.py, openpilot's own cruise only): while engaged at MIN_MPH or more,
the gas held HOLD_S seconds or longer and then let go sets the set speed to the speed at that moment (to the nearest
mph, or km/h), and starts a hold. The hold ends (the set speed stays; the model drives as before) on:
- the brake, disengaging, or any cruise button (or a set speed by voice)
- the speed falling DROP_MPH below the held speed, or under MIN_MPH: a real slowdown (traffic, an exit, a curve).
  It never pulls the car back up to freeway speed after one
- the set speed changed by anything else (speed limit assist)
Holding the gas again for HOLD_S while a hold is on sets a new speed when you let go.

card writes the hold to HOLD_PATH (in memory) on each change and every REFRESH_S while it's on; the planner
(HoldReader) only believes a fresh one, so a hold can't outlive card.

The planner's side (lift): in Experimental Mode the driving model is one of the limits on the speed, and on the
freeway it often holds back below the traffic. While a hold is on, the model's mild holding back is lifted to the
cruise accel toward the held speed. Everything else still slows the car: a lead car (radar, the MPC), the model
braking firmly (MODEL_FIRM_A) or planning a real slowdown in the next PLAN_S seconds (PLAN_SLACK below the held
speed: traffic, a curve, an exit), curve speed and stop-line assist. It blends in over a band (no step) and never adds
more than the cruise accel toward the held speed.

Following a faster lead (LeadFollow): while a hold is on and the car ahead (radar) is close (within FOLLOW_GAP_S of
following distance) and going faster than the held speed, the cruise target rises with it, to at most FOLLOW_MAX_MPH
over the held speed. The MPC still keeps the following distance. Once the lead pulls away (past KEEP_GAP_S), goes
slower, or is gone, the target eases back down to the held speed (COAST_A), and openpilot drives the held speed again.
No chasing: behind the lead the planner speeds up at no more than FOLLOW_A_MAX. The following distance stays the
driver's own (the follow distance setting).

Kept free of openpilot imports: card runs it at 100 Hz.
"""
import json
import os
import time
from pathlib import Path

PARAM = "GasHoldSetSpeed"
HOLD_PATH = Path('/dev/shm/gas_hold.json')
HOLD_S = 3.0  # s the gas has to stay down
MIN_MPH = 40.0  # a hold only starts, and only stays, at this speed or more (the freeway, not town)
DROP_MPH = 10.0  # the hold ends once the speed falls this far below the held speed
REFRESH_S = 0.5  # s between card's writes while a hold is on
FRESH_S = 1.5  # s a written hold stays good for the planner
POLL_S = 0.25  # s between the planner's looks at the file
PARAM_S = 2.0  # s between card's looks at the switch

MODEL_FIRM_A = -1.0  # m/s2: the model braking this firmly is braking for something: not lifted. Its holding back
                     # (drifting down to its own, slower speed) is gentler; a real slowdown also shows in its plan
MODEL_FIRM_BAND = 0.4  # m/s2: ... fully lifted from this much above it, -0.6 (blended in between)
PLAN_S = 6.0  # s of the model's plan looked at ...
PLAN_SLACK = 4.5  # m/s (~10 mph): ... a planned speed this far below the held one is a real slowdown: not lifted
PLAN_BAND = 1.5  # m/s: ... fully lifted from this much above it

FOLLOW_MAX_MPH = 10.0  # a faster lead is followed to at most this much over the held speed (65 -> 75)
FOLLOW_GAP_S = 3.0  # s: a lead this close (time gap at our speed, plus FOLLOW_GAP_M) starts the following ...
KEEP_GAP_S = 4.0  # s: ... and it keeps on until the lead is this far ahead
FOLLOW_GAP_M = 5.0
FOLLOW_A_MAX = 0.5  # m/s2: the most speeding up while following a lead in hold (no chasing)
COAST_A = 0.3  # m/s2: the raised target eases back down to the held speed this fast (no braking to get there)

MS_TO_MPH = 2.23694
MPH_TO_KPH = 1.609344


class GasHold:
  """card's side. update() every card cycle; returns a new set speed (km/h) when a hold starts, else None."""
  def __init__(self, switch=lambda: True, path: Path | None = HOLD_PATH, clock=time.monotonic):
    self.switch, self.path, self.clock = switch, path, clock
    self.on = False
    self.next_param = 0.0
    self.gas_since: float | None = None  # when the gas went down (engaged, fast enough)
    self.active = False
    self.hold_kph = 0.0
    self.next_write = 0.0

  def update(self, engaged: bool, v_ego: float, gas: bool, brake: bool, button: bool, v_cruise_kph: float,
             is_metric: bool) -> float | None:
    now = self.clock()
    if now >= self.next_param:
      self.next_param = now + PARAM_S
      try:
        self.on = bool(self.switch())
      except Exception:
        self.on = False
    mph = v_ego * MS_TO_MPH
    new_kph = None
    if not self.on or not engaged or brake or button:
      self.gas_since = None
      self._end(now)
    else:
      if gas and mph >= MIN_MPH:
        if self.gas_since is None:
          self.gas_since = now
      else:
        if gas is False and self.gas_since is not None and now - self.gas_since >= HOLD_S and mph >= MIN_MPH:
          new_kph = round(v_ego * 3.6) if is_metric else round(mph) * MPH_TO_KPH
          self.active, self.hold_kph = True, float(new_kph)
          self._write(now)
        self.gas_since = None
      if self.active and new_kph is None:
        too_slow = mph < max(MIN_MPH, self.hold_kph / MPH_TO_KPH - DROP_MPH)
        changed = abs(v_cruise_kph - self.hold_kph) > 0.6  # set by something else since
        if (too_slow and not gas) or changed:
          self._end(now)
    if self.active and now >= self.next_write:
      self._write(now)
    return new_kph

  def _end(self, now: float) -> None:
    if self.active:
      self.active = False
      self._write(now)

  def _write(self, now: float) -> None:
    self.next_write = now + REFRESH_S
    if self.path is None:
      return
    try:
      tmp = self.path.with_name(self.path.name + '.tmp')
      tmp.write_text(json.dumps({'active': self.active, 'kph': self.hold_kph, 't': now}))
      os.replace(tmp, self.path)
    except OSError:
      pass


class HoldReader:
  """The planner's side: the held speed (m/s) while a fresh hold is on, else None."""
  def __init__(self, path: Path = HOLD_PATH, clock=time.monotonic):
    self.path, self.clock = path, clock
    self.next_look = 0.0
    self.data: dict | None = None

  def speed(self) -> float | None:
    now = self.clock()
    if now >= self.next_look:
      self.next_look = now + POLL_S
      try:
        self.data = json.loads(self.path.read_text())
      except (OSError, ValueError):
        self.data = None
    d = self.data
    try:
      if d and d['active'] and 0.0 <= now - float(d['t']) <= FRESH_S:
        return float(d['kph']) / 3.6
    except (KeyError, TypeError, ValueError):
      pass
    return None


def _clip01(x: float) -> float:
  return min(1.0, max(0.0, x))


def lift(a_model: float, a_cruise: float, plan_min_v: float, v_hold: float) -> float:
  """The model's accel with its mild holding back lifted toward the cruise accel (a_cruise, toward the held speed).
  plan_min_v: the slowest speed in the model's plan over the next PLAN_S s."""
  if a_cruise <= a_model:
    return a_model
  w = _clip01((a_model - MODEL_FIRM_A) / MODEL_FIRM_BAND) * _clip01((plan_min_v - (v_hold - PLAN_SLACK)) / PLAN_BAND)
  return a_model + w * (a_cruise - a_model)


class LeadFollow:
  """The planner's side: the cruise target (m/s) while a hold is on: the held speed, raised to follow a close lead
  that goes faster (to at most FOLLOW_MAX_MPH over it). update() every planner cycle."""
  def __init__(self, dt: float):
    self.dt = dt
    self.following = False
    self.v_target: float | None = None

  def reset(self) -> None:
    self.following, self.v_target = False, None

  def update(self, v_hold: float, v_ego: float, lead_present: bool, d_rel: float, v_lead: float) -> float:
    gap_s = KEEP_GAP_S if self.following else FOLLOW_GAP_S
    close = lead_present and d_rel <= gap_s * max(v_ego, 0.0) + FOLLOW_GAP_M
    self.following = close and v_lead > v_hold
    want = min(v_lead, v_hold + FOLLOW_MAX_MPH / MS_TO_MPH) if self.following else v_hold
    if self.v_target is None or want >= self.v_target:
      self.v_target = want  # up at once: the cruise accel is smoothed and jerk-limited in the planner
    else:
      self.v_target = max(want, self.v_target - COAST_A * self.dt)
    return self.v_target
