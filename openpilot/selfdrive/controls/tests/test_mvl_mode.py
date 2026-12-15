"""Speed Lock and Stop Line Assist both off ("mvl mode"): speed behaves like mvl-boston sp-honda-dev-202608. Here: the
cruise speed-up cap mvl keeps without Experimental Mode."""
import pytest
from opendbc.car.interfaces import ACCEL_MAX
from openpilot.selfdrive.controls.lib.longitudinal_planner import get_cruise_accel, get_max_accel

DT = 0.05


def climb(capped, v_ego, seconds=5.0):
  a = 0.0
  for _ in range(round(seconds / DT)):
    a = get_cruise_accel(30.0, v_ego, a, a, DT, capped=capped)
  return a


@pytest.mark.parametrize('v_ego, cap', [(0.0, 1.6), (10.0, 1.2), (25.0, 0.8), (40.0, 0.6)])
def test_capped_like_mvl(v_ego, cap):
  assert get_max_accel(v_ego) == pytest.approx(cap)
  if v_ego < 30.0:
    assert climb(True, v_ego) <= cap + 1e-6


def test_uncapped_otherwise():
  assert climb(False, 0.0) > 1.6
  assert climb(False, 0.0) <= ACCEL_MAX
