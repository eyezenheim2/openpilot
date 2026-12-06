#!/usr/bin/env python3
"""Knock to show or hide the car battery icon: while driving, two gentle knocks on the comma (knock-knock, like on
a door) show the car battery icon on the driving screen, and two more hide it again. It flips the same setting as
the "car battery icon" switch (ShowBatteryBadge), so the settings and sunnylink follow.

Runs only onroad and reads sensord's accelerometer (104 Hz). A knock is a short, sharp jolt: at least KNOCK_G away
from the slow average (gravity), lasting at most KNOCK_MAX_S. The road shakes the comma too, so a double knock only
counts when the comma was steady just before it (QUIET_BEFORE_S under QUIET_G), the two knocks are KNOCK_GAP_S
apart, and it's steady again just after (QUIET_AFTER_S). A bump or pothole jolts longer, or rings on, or comes with
the car shaking around it, so it doesn't count; on a rough road knocks may not count either (it errs that way).
"""
import math
from collections import deque

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

G = 9.81
LP_S = 0.5  # s: the slow average's time constant (gravity, however the comma is tilted)
KNOCK_G = 0.25  # g from the slow average: a knock reaches this
KNOCK_MAX_S = 0.05  # s: a knock is over within this (a bump lasts longer)
QUIET_G = 0.08  # g: under this the comma is steady
QUIET_BEFORE_S = 0.4  # s steady before the first knock
KNOCK_GAP_S = (0.12, 0.7)  # s between the two knocks' starts
QUIET_AFTER_S = 0.4  # s steady after the second knock
SETTLE_GAP_S = 0.03  # s after a knock before the comma must be steady again (it rings briefly)
COOLDOWN_S = 1.5  # s after a double knock before another
SETTLE_S = 2.0  # s after starting before anything counts
SETTING = "ShowBatteryBadge"


class KnockDetector:
  def __init__(self):
    self._lp: list[float] | None = None
    self._t: float | None = None
    self._t0: float | None = None
    self._last_loud = -1e9  # last reading at or above QUIET_G (outside a knock)
    self._knock_start: float | None = None  # the knock being read now
    self._knocks: deque[tuple[float, float]] = deque()  # (start, end) of recent clean knocks
    self._pending: float | None = None  # a double knock's second knock ended here; waiting for the quiet after
    self._last_double = -1e9
    self.dev = 0.0
    self.why, self.why_t = '', -1e9

  def update(self, t: float, ax: float, ay: float, az: float) -> bool:
    """One reading (m/s^2) at time t (s): True when it completes a double knock."""
    if not 0.3 * G < math.sqrt(ax * ax + ay * ay + az * az) < 3.0 * G:
      return False  # not a real reading
    a = (ax, ay, az)
    if self._t0 is None:
      self._t0 = t
    if self._lp is None or self._t is None:
      self._lp = list(a)
    else:
      k = min(1.0, max(0.0, t - self._t) / LP_S)
      self._lp = [lp + (v - lp) * k for lp, v in zip(self._lp, a, strict=True)]
    self._t = t
    dev = self.dev = math.sqrt(sum((v - lp) ** 2 for v, lp in zip(a, self._lp, strict=True))) / G
    if t - self._t0 < SETTLE_S:
      self._last_loud = t
      return False

    if dev >= KNOCK_G:
      if self._knock_start is None:
        self._knock_start = t
      elif t - self._knock_start > KNOCK_MAX_S:
        self._reset(t, 'too long for a knock (a bump)')
      return False

    if self._knock_start is not None:  # a knock just ended
      start, self._knock_start = self._knock_start, None
      self._on_knock(start, t)
      return False

    # between knocks: ringing right after a knock is fine; anything else loud spoils it
    recent_end = self._knocks[-1][1] if self._knocks else -1e9
    if dev >= QUIET_G and t - recent_end > SETTLE_GAP_S:
      self._reset(t, 'shaking between knocks')
      return False

    while self._knocks and t - self._knocks[0][0] > KNOCK_GAP_S[1] + QUIET_AFTER_S:
      self._knocks.popleft()
    if self._pending is not None and t - self._pending >= QUIET_AFTER_S:
      self._pending = None
      self._knocks.clear()
      if t - self._last_double >= COOLDOWN_S:
        self._last_double = t
        return True
    return False

  def _on_knock(self, start: float, end: float) -> None:
    if self._pending is not None:  # a third knock: not a double knock
      self._reset(end, 'a third knock')
      return
    if not self._knocks:
      if start - self._last_loud < QUIET_BEFORE_S:
        self._reset(end, 'not steady before the first knock')
        return
      self._knocks.append((start, end))
      return
    gap = start - self._knocks[-1][0]
    if KNOCK_GAP_S[0] <= gap <= KNOCK_GAP_S[1]:
      self._knocks.append((start, end))
      self._pending = end
    else:
      self._reset(end, f'knocks {gap:.2f} s apart (counts {KNOCK_GAP_S[0]}-{KNOCK_GAP_S[1]} s)')

  def _reset(self, t: float, why: str = '') -> None:
    self.why, self.why_t = why, t  # for the tap recorder (knock_rec.py): why the last double knock didn't count
    self._last_loud = t
    self._knock_start = None
    self._knocks.clear()
    self._pending = None


def main() -> None:
  import openpilot.cereal.messaging as messaging
  params = Params()
  sock = messaging.sub_sock('accelerometer', timeout=1000)  # every reading, not just the newest: a knock is 1-5 of them
  det = KnockDetector()
  while True:
    for msg in messaging.drain_sock(sock, wait_for_one=True):
      try:
        ev = msg.accelerometer
        v = ev.acceleration.v
        if len(v) < 3:
          continue
        if det.update(ev.timestamp * 1e-9, v[0], v[1], v[2]):
          shown = not params.get_bool(SETTING)
          params.put_bool(SETTING, shown)
          cloudlog.event("knockd: double knock", battery_icon=shown)
      except Exception as e:
        cloudlog.warning(f"knockd: {e}")


if __name__ == "__main__":
  main()
