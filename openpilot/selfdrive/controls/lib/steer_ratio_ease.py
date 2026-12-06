"""Steer ratio easing: a change (a new fixed value, fixed <-> learned, from the screen, sunnylink or voice) goes in one
value at a time, 0.1 every 0.25 s, never all at once: a jump of up to 25% mid-curve tugged the wheel."""
import math

STEER_RATIO_EASE_STEP = 0.1
STEER_RATIO_EASE_INTERVAL = 0.25  # s


def ease_steer_ratio(applied: float, target: float) -> float:
  """One step toward the target: STEER_RATIO_EASE_STEP at most, the target itself once within a step."""
  if abs(target - applied) <= STEER_RATIO_EASE_STEP + 1e-9:
    return target
  return applied + math.copysign(STEER_RATIO_EASE_STEP, target - applied)


class SteerRatioEase:
  """The steer ratio in use, following its target one value at a time. The learned ratio drifts by far less than a
  step, so it's followed as is."""
  def __init__(self):
    self.applied: float | None = None
    self._next = 0.0
    self._easing = False

  def update(self, target: float, now: float) -> float:
    close = self.applied is not None and abs(target - self.applied) <= STEER_RATIO_EASE_STEP + 1e-9
    if self.applied is None or (close and not self._easing):
      self.applied = target  # first time, or the learned ratio's drift
    elif self.applied != target and now >= self._next:
      self._next = now + STEER_RATIO_EASE_INTERVAL
      self.applied = ease_steer_ratio(self.applied, target)
      self._easing = self.applied != target
    return self.applied
