"""Launch assist: pull away from a stop the way Chronos did (Experimental Mode).

Down to Ride v6 picks up from a light slowly, and the driver presses the gas at nearly every pull-away ("people will
honk"). Chronos (Dec 2-12 2026, 24 drives on this Accord) pulled away by itself, pushing by speed as in
speed_lock.PICKUP_MPH / PICKUP_A (the median of what it asked on a clear, straight road; the car followed it within
~0.1 m/s2). PICKUP_A_CLOSE is the same with a car close ahead.

After a stop, while the model is already speeding up (GO_A) and its plan goes faster (no planned stop, no slowdown),
the model's accel is lifted to at least that push for the speed, scaled down as the speed nears where the model's plan
is headed in PLAN_S s (HEADROOM): the same destination as the model, at Chronos's pace. It never starts the car from a
stop (the model, or the gas, does that) and never adds braking. It rises at most JERK (no lurch). Not while turning
(TURN_DEG). It ends at END_MPH, WINDOW_S after the stop, at a planned stop or when disengaged. A car ahead is still
followed (the MPC is one of the planner's min() candidates), and the set speed still caps it (the cruise accel).
Any internal error disables it for the drive.
"""
import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.car import speed_lock
from openpilot.selfdrive.modeld.constants import ModelConstants

STOPPED_V = 0.3  # m/s: standing still (arms a launch)
STOP_V = 0.3  # m/s: a planned speed under this is a planned stop: no launch
GO_A = 0.1  # m/s2: the model is speeding up (it decided to go)
PLAN_S = 6.0  # s: where the model's plan is headed (its speed then) ...
HEADROOM = 2.0  # m/s: ... the full push until this close to it, less from there (none at it)
TURN_DEG = 30.0  # deg of steering: turning at the corner, the model's own pace
END_MPH = 35.0  # a launch is over at this speed ...
WINDOW_S = 20.0  # ... or this long after the stop
JERK = 1.5  # m/s3: the most the lift rises (Chronos went 0 to ~1.2 in the first second)
CLOSE_GAP_S, CLOSE_GAP_M = 3.0, 5.0  # a car ahead this close (time gap at our speed, plus m): PICKUP_A_CLOSE
MS_TO_MPH = 2.23694


def launch_floor(v_ego: float, v_plan: float, close: bool) -> float:
  """Chronos's push at this speed, scaled to the headroom left to the model's planned speed."""
  base = speed_lock.pickup_a(v_ego, close)
  return base * float(np.clip((v_plan - v_ego) / HEADROOM, 0.0, 1.0))


class LaunchAssist:
  def __init__(self, dt: float):
    self.dt = dt
    self.armed = False  # stopped since the last launch ended: the next pull-away is a launch
    self.t = 0.0  # s since the stop
    self.disabled = False
    self.active = False  # lifting now (for tests and logs)

  def reset(self) -> None:
    self.armed = self.active = False

  def update(self, sm, v_ego: float, a_e2e: float, a_prev: float) -> float:
    self.active = False
    if self.disabled:
      return a_e2e
    try:
      return self._update(sm, v_ego, a_e2e, a_prev)
    except Exception:
      cloudlog.exception("launch_assist: disabled after error")
      self.disabled, self.armed = True, False
      return a_e2e

  def _update(self, sm, v_ego: float, a_e2e: float, a_prev: float) -> float:
    if v_ego < STOPPED_V:
      self.armed, self.t = True, 0.0
      return a_e2e
    if not self.armed:
      return a_e2e
    self.t += self.dt
    if self.t > WINDOW_S or v_ego * MS_TO_MPH >= END_MPH:
      self.armed = False
      return a_e2e
    v = np.asarray(sm['modelV2'].velocity.x)
    t = np.asarray(ModelConstants.T_IDXS)
    if v.size != t.size or v.size == 0:
      return a_e2e
    if v.min() < STOP_V:  # a light or a stop line ahead: this launch is over
      self.armed = False
      return a_e2e
    if a_e2e < GO_A or abs(sm['carState'].steeringAngleDeg) > TURN_DEG:
      return a_e2e
    lead = sm['radarState'].leadOne
    close = bool(lead.present) and lead.dRel <= CLOSE_GAP_S * v_ego + CLOSE_GAP_M
    v_plan = float(np.interp(PLAN_S, t, v))
    floor = min(launch_floor(v_ego, v_plan, close), max(a_prev, 0.0) + JERK * self.dt)
    if floor > a_e2e:
      self.active = True
      return floor
    return a_e2e
