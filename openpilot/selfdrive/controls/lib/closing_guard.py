"""Closing guard: brake for a car ahead whose speed was misjudged, from how fast the gap really shrinks.

openpilot's car-ahead logic (the MPC) brakes from the lead's distance and speed. A lead seen by the camera alone,
far ahead, can have its speed badly misjudged: Dec 14 2026 9:29:26, 70 mph, a ~52 mph car 117 m ahead was judged at
65-70 mph (radar hadn't confirmed it), so the MPC hardly braked while the gap shrank ~8 m every second; the driver
braked hard 35-46 m behind it. The gap itself can't be faked that way.

Every cycle the gap to leadOne is kept for WINDOW_S; its slope (a straight-line fit, robust to the camera's jitter) is
how fast we're really closing. When that is CLOSING_MIN or more, at least MISMATCH faster than the speeds reported
(vLead), and we'd be within SAFE_S (+ SAFE_M) of it in TTC_S or less, the guard asks for the braking that sheds the
closing speed by then: closing^2 / (2 * room), at most A_MIN (and much less far back: CAP_GAP_S / CAP_A), rising at most JERK (let go at RELEASE_JERK).
It only ever adds braking: the planner takes min(its output, the guard). A lead lost, or its gap jumping (another car),
starts the window again. Only at SPEED_MIN or more, and only for a gap shrinking steadily (FIT_M), and only when\nit's at least MARGIN_A firmer than the planner already is. Dec 14 replay of the whole day's clips: 9 times, mostly\n0.1-0.5 m/s2 more; at 9:29:33 (70 mph, 96 m) 4 s before the driver had to brake. Any internal error disables it for the drive.
"""
from collections import deque

import numpy as np

from openpilot.common.swaglog import cloudlog

WINDOW_S = 3.5  # s of gap kept for the slope (was 2.5: a jump in the camera's distance moved the slope too much)
MIN_FILL = 0.8  # ... at least this share of it before the slope is trusted
SPEED_MIN = 17.9  # m/s (40 mph): the guard works from here up (in town it stepped in for nothing: Dec 14 replay)
CLOSING_MIN = 2.5  # m/s (~6 mph) of real closing ...
MISMATCH = 2.0  # m/s ... at least this much faster than the reported speeds say
SAFE_S, SAFE_M = 1.5, 6.0  # the gap to keep: this many seconds at the lead's speed, plus m
TTC_S = 10.0  # s: steps in when that gap would be gone this soon
A_MIN = -2.0  # m/s2: the firmest it asks (the MPC and the model can ask more)
A_START = -0.2  # m/s2: gentler than this is left alone
JERK = 1.0  # m/s3: how fast it firms up
RELEASE_JERK = 2.0  # m/s3: how fast it lets go
JUMP_M, JUMP_FRAC = 12.0, 0.15  # a gap jumping more than this (m, + share of the gap) between cycles: another car
FIT_M, FIT_FRAC = 1.5, 0.02  # the gap must follow a straight line this closely (m, + share of the gap)
MARGIN_A = 0.3  # m/s2: steps in only when it would brake at least this much more than the planner already does
# How firmly it may brake, by how far back we are (the gap in seconds at our speed). Dec 14 2026 night, freeway: far out
# the camera's distance jumps (101 to 91 m in 0.2 s at 22:31:38), the slope read that as fast closing and the guard braked
# up to ~1 m/s2 at 80-90 m behind cars only 2-6 mph slower, 5 times in 5 minutes ("brakes way too far from the car, the
# car behind me will get mad"). Now 3 s or more back it doesn't brake at all, and it firms up as the gap really closes.
# Replay of the whole day: tonight's 11 guard brakes at 30-90 m go to 2 short ones at 40-50 m; 9:29 is still caught.
# Closed-loop sim (70 mph, a 45-55 mph car judged ~3 mph slower than us, guard alone): it keeps more room than before.
CAP_GAP_S = (1.2, 2.2, 3.0)  # s
CAP_A = (A_MIN, -0.6, -0.2)  # m/s2 (-0.2 is A_START: nothing)


class ClosingGuard:
  def __init__(self, dt: float):
    self.dt = dt
    self.n = max(int(round(WINDOW_S / dt)), 2)
    self.gaps: deque = deque(maxlen=self.n)
    self.t = 0.0
    self.cmd = 0.0  # the guard's own accel while active
    self.active = False
    self.disabled = False
    self.closing = 0.0  # m/s, measured (for logs and tests)

  def reset(self) -> None:
    self.gaps.clear()
    self.active, self.cmd = False, 0.0

  def _target(self, v_ego: float, present: bool, d_rel: float, v_lead: float) -> float | None:
    self.t += self.dt
    if not present:
      self.gaps.clear()
      return None
    if self.gaps and abs(d_rel - self.gaps[-1][1]) > JUMP_M + JUMP_FRAC * self.gaps[-1][1]:
      self.gaps.clear()  # another car (a cut-in, a lane change)
    self.gaps.append((self.t, d_rel))
    if v_ego < SPEED_MIN or len(self.gaps) < MIN_FILL * self.n:
      return None
    t = np.array([g[0] for g in self.gaps])
    d = np.array([g[1] for g in self.gaps])
    slope, icpt = np.polyfit(t - t[-1], d, 1)
    self.closing = closing = -float(slope)
    reported = v_ego - v_lead
    if closing < CLOSING_MIN or closing - reported < MISMATCH:
      return None
    resid = float(np.sqrt(np.mean((d - (slope * (t - t[-1]) + icpt)) ** 2)))
    if resid > FIT_M + FIT_FRAC * float(np.mean(d)):
      return None  # not a steady closing (a different car, the camera guessing): left to the MPC
    d_now = float(np.median(d[-max(self.n // 5, 1):]))  # the latest gap, without the jitter
    v_lead_est = max(v_ego - closing, 0.0)
    room = d_now - (SAFE_S * v_lead_est + SAFE_M)
    if room / closing > TTC_S:
      return None
    a = -closing * closing / (2.0 * max(room, 5.0))
    a = max(a, float(np.interp(d_now / max(v_ego, 1.0), CAP_GAP_S, CAP_A)))  # gentle far back (CAP_GAP_S)
    return a if a < A_START else None

  def update(self, v_ego: float, present: bool, d_rel: float, v_lead: float, a_out: float) -> float:
    """The planner's accel (a_out) with the guard applied: never more than a_out."""
    if self.disabled:
      return a_out
    try:
      target = self._target(v_ego, present, d_rel, v_lead)
    except Exception:
      cloudlog.exception("closing_guard: disabled after an error")
      self.disabled, self.active = True, False
      return a_out
    if target is not None and not self.active and target > a_out - MARGIN_A:
      target = None  # the planner is already braking about that much
    if target is not None:
      if not self.active:
        self.active, self.cmd = True, min(a_out, 0.0)
      self.cmd = float(np.clip(max(target, A_MIN), self.cmd - JERK * self.dt, self.cmd + RELEASE_JERK * self.dt))
    elif self.active:
      self.cmd += RELEASE_JERK * self.dt
      if self.cmd >= a_out or self.cmd >= 0.0:
        self.active = False
    return min(a_out, self.cmd) if self.active else a_out


# this model's tuning (model_profiles.py): the constants above are Chronos's, a model with no profile uses them
from openpilot.selfdrive.controls.lib import model_profiles  # noqa: E402
model_profiles.apply(globals(), "closing_guard")
