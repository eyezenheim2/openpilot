"""Closing guard: brake for a car ahead whose speed was misjudged, from how fast the gap really shrinks.

openpilot's car-ahead logic (the MPC) brakes from the lead's distance and speed. A lead seen by the camera alone,
far ahead, can have its speed badly misjudged: Dec 14 2026 9:29:26, 70 mph, a ~52 mph car 117 m ahead was judged at
65-70 mph (radar hadn't confirmed it), so the MPC hardly braked while the gap shrank ~8 m every second; the driver
braked hard 35-46 m behind it. The gap itself can't be faked that way.

Every cycle the gap to leadOne is kept for WINDOW_S; its slope (a straight-line fit, robust to the camera's jitter) is
how fast we're really closing. When that is CLOSING_MIN or more, at least MISMATCH faster than the speeds reported
(vLead), and we'd be within SAFE_S (+ SAFE_M) of it in TTC_S or less, the guard asks for the braking that sheds the
closing speed by then: closing^2 / (2 * room), at most A_MIN, rising at most JERK (let go at RELEASE_JERK).
It only ever adds braking: the planner takes min(its output, the guard). A lead lost, or its gap jumping (another car),
starts the window again. Only at SPEED_MIN or more, and only for a gap shrinking steadily (FIT_M), and only when\nit's at least MARGIN_A firmer than the planner already is. Dec 14 replay of the whole day's clips: 9 times, mostly\n0.1-0.5 m/s2 more; at 9:29:33 (70 mph, 96 m) 4 s before the driver had to brake. Any internal error disables it for the drive.
"""
from collections import deque

import numpy as np

from openpilot.common.swaglog import cloudlog

WINDOW_S = 2.5  # s of gap kept for the slope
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
