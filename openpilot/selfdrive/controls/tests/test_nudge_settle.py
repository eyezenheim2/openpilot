"""Settle after a nudge: the target never snaps away from the driver's hand on each press flicker, the model's own turning
passes straight through, and the damping is stronger for a moment after a nudge."""
import pytest
from openpilot.selfdrive.controls.lib.latcontrol_pid import SETTLE_KD_SCALE, SETTLE_RC, SETTLE_S, NudgeSettle

DT = 0.01


def test_untouched_without_the_driver():
  s = NudgeSettle(DT)
  for n in range(300):
    assert s.update(30.0 + n * 0.1, 30.0 + n * 0.1, 25.0, False, False) == (30.0 + n * 0.1, 1.0)


def test_toward_the_hand_at_once_away_gliding():
  s = NudgeSettle(DT)
  # pressing into a bend: the hold follows the wheel (60) past the request (50): taken at once, no pull against the push
  assert s.update(60.0, 50.0, 60.0, True, False) == (60.0, 1.0)
  for _ in range(20):
    assert s.update(60.0, 50.0, 60.0, True, False)[0] == 60.0
  # the hand flickers off: the target would snap back to the request (50); it glides instead
  outs = [s.update(50.0, 50.0, 60.0, False, False)[0] for _ in range(round(SETTLE_RC / DT))]
  assert 50.0 < outs[-1] < 60.0 and outs[0] > 59.0
  assert all(b <= a for a, b in zip(outs, outs[1:]))
  # back on (toward the hand again): at once
  assert s.update(60.0, 50.0, 60.0, True, False)[0] == 60.0


def test_the_model_turning_passes_straight_through():
  s = NudgeSettle(DT)
  for _ in range(20):
    s.update(40.0, 40.0, 45.0, True, False)  # a nudge on a bend, target at the request
  for n in range(100):  # let go; the model turns in further: the target is the request, no lag
    rq = 40.0 + n * 0.5
    assert s.update(rq, rq, 45.0, False, False)[0] == pytest.approx(rq)


def test_a_hold_and_a_bend_the_other_way_are_used_as_is():
  s = NudgeSettle(DT)
  for _ in range(30):
    s.update(60.0, 50.0, 60.0, True, False)
  assert s.update(50.0, 50.0, 60.0, False, True)[0] == 50.0  # the release hold has the wheel: its target as is
  s = NudgeSettle(DT)
  for _ in range(30):
    s.update(30.0, 20.0, 30.0, True, False)
  assert s.update(-25.0, -25.0, 30.0, False, False)[0] == -25.0  # the model wants a real bend the other way: at once


def test_more_damping_after_a_nudge_back_to_normal():
  s = NudgeSettle(DT)
  for _ in range(30):  # a 0.3 s nudge
    s.update(10.0, 10.0, 12.0, True, False)
  damp = [s.update(10.0, 10.0, 12.0, False, False)[1] for _ in range(round(SETTLE_S / DT) + 5)]
  assert damp[0] == pytest.approx(SETTLE_KD_SCALE, abs=0.02)
  assert all(b <= a for a, b in zip(damp, damp[1:])) and damp[-1] == 1.0
  # a brush (under 0.1 s): no extra damping
  s = NudgeSettle(DT)
  for _ in range(3):
    s.update(10.0, 10.0, 12.0, True, False)
  assert s.update(10.0, 10.0, 12.0, False, False)[1] == 1.0


def test_back_to_normal_after_the_window():
  s = NudgeSettle(DT)
  for _ in range(30):
    s.update(60.0, 50.0, 60.0, True, False)
  for _ in range(round(SETTLE_S / DT) + 2):
    s.update(50.0, 50.0, 60.0, False, False)
  assert s.update(47.0, 47.0, 60.0, False, False) == (47.0, 1.0)  # caught up, untouched
