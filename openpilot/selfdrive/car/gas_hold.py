"""Hold the gas to set the speed (GasHoldSetSpeed): on the freeway, keep the gas down for HOLD_S seconds and let go,
and openpilot keeps the speed you let go at, even where the driving model would rather go slower.

card's side (GasHold, from selfdrive/car/cruise.py, openpilot's own cruise only): while engaged at MIN_MPH or more,
the gas held HOLD_S seconds or longer and then let go raises the set speed to the speed at that moment (to the
nearest mph, or km/h), and starts a hold. It only ever raises it: let go under the set speed (the gas used to get up
to it) and the set speed stays, with the hold at it. The hold ends (the set speed stays; the model drives as before) on:
- the brake, disengaging, or any cruise button (or a set speed by voice)
- the set speed changed by anything else (speed limit assist)
Holding the gas again for HOLD_S while a hold is on sets a new speed when you let go.
A real slowdown (the planner's side, PlannerHold) also ends it.

card writes the hold to HOLD_PATH (in memory) on each change and every REFRESH_S while it's on, with when it
started; the planner (HoldReader) only believes a fresh one, so a hold can't outlive card.

The planner's side (lift): in Experimental Mode the driving model is one of the limits on the speed, and on the
freeway it often holds back below the traffic. While a hold is on, the model's mild holding back is lifted to the
cruise accel toward the held speed. Everything else still slows the car: a lead car (radar, the MPC), the model
braking firmly (MODEL_FIRM_A) or planning a real slowdown in the next PLAN_S seconds (PLAN_SLACK below the held
speed: traffic, a curve, an exit), curve speed and stop-line assist. It blends in over a band (no step) and never adds
more than the cruise accel toward the held speed.

The planner's side of the hold (PlannerHold): the held speed is never passed: a faster car ahead is let go.
- A car ahead that slows you down keeps the hold: when it speeds up again you follow it back up to the held speed,
  gently (no more than FOLLOW_A_MAX while a car is close ahead: no chasing). The following distance stays the
  driver's own (the follow distance setting).
- Falling DROP_MPH below the held speed, or under MIN_MPH, with no car close ahead (within FOLLOW_GAP_S of following
  distance), is a real slowdown (an exit, a curve, traffic the radar hasn't got): the hold ends there, and it never
  pulls the car back up to freeway speed after one. Decided when the speed falls past that line; under it, the hold
  stays as it was until the speed is back over it.

Kept free of openpilot imports: card runs it at 100 Hz.
"""
import json
import os
import time
from pathlib import Path

PARAM = "GasHoldSetSpeed"
HOLD_PATH = Path('/dev/shm/gas_hold.json')
HOLD_S = 3.0  # s the gas has to stay down
MIN_MPH = 40.0  # a hold only starts at this speed or more (the freeway, not town), and a real slowdown under it ends it
DROP_MPH = 10.0  # ... as does a real slowdown this far below the held speed (not one a car ahead made)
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

FOLLOW_GAP_S = 3.0  # s: a car ahead this close (time gap at our speed, plus FOLLOW_GAP_M) counts as close ...
KEEP_GAP_S = 4.0  # s: ... and stays close until it's this far ahead
FOLLOW_GAP_M = 5.0
FOLLOW_A_MAX = 0.5  # m/s2: the most speeding up in hold while a car is close ahead (no chasing)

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
    self.since = 0.0  # when the hold started: tells the planner one hold from the next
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
          let_go_kph = float(round(v_ego * 3.6) if is_metric else round(mph) * MPH_TO_KPH)
          if let_go_kph > v_cruise_kph + 0.6:
            new_kph = let_go_kph  # raised
          self.active, self.hold_kph, self.since = True, new_kph if new_kph is not None else v_cruise_kph, now  # never lowered
          self._write(now)
        self.gas_since = None
      if self.active and new_kph is None and abs(v_cruise_kph - self.hold_kph) > 0.6:  # set by something else since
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
      tmp.write_text(json.dumps({'active': self.active, 'kph': self.hold_kph, 'since': self.since, 't': now}))
      os.replace(tmp, self.path)
    except OSError:
      pass


class HoldReader:
  """The planner's side: the held speed (m/s) while a fresh hold is on, else None (hold(): with when it started)."""
  def __init__(self, path: Path = HOLD_PATH, clock=time.monotonic):
    self.path, self.clock = path, clock
    self.next_look = 0.0
    self.data: dict | None = None

  def speed(self) -> float | None:
    h = self.hold()
    return None if h is None else h[0]

  def hold(self) -> tuple[float, float] | None:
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
        return float(d['kph']) / 3.6, float(d.get('since', 0.0))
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


class PlannerHold:
  """The planner's side of a hold. update() every planner cycle: the held speed (m/s) while it's on, else None.
  close: a car is close ahead (the speeding up is capped at FOLLOW_A_MAX then)."""
  def __init__(self, reader: HoldReader | None = None):
    self.reader = reader if reader is not None else HoldReader()
    self.close = False
    self.ended: float | None = None  # the hold (its start) a real slowdown ended
    self.below = False  # under the slowdown line, kept through it (a car ahead made it)

  def reset(self) -> None:
    self.close = self.below = False

  def update(self, v_ego: float, gas: bool, lead_present: bool, d_rel: float) -> float | None:
    gap_s = KEEP_GAP_S if self.close else FOLLOW_GAP_S
    self.close = bool(lead_present) and d_rel <= gap_s * max(v_ego, 0.0) + FOLLOW_GAP_M
    h = self.reader.hold()
    if h is None or h[1] == self.ended:
      self.below = False
      return None
    v_hold, since = h
    mph = v_ego * MS_TO_MPH
    below = mph < max(MIN_MPH, v_hold * MS_TO_MPH - DROP_MPH)
    if below and not self.below and not gas and not self.close:
      self.ended, self.below = since, False  # a real slowdown: an exit, a curve, traffic the radar hasn't got
      return None
    self.below = below and (self.below or not gas)  # crossed with a car close ahead (or the gas down): kept
    return v_hold
