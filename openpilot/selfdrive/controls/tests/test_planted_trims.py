"""Planted steering trims: the driver's damping and centering settings scale the tune (100% = unchanged), within
50-200%, and a missing or bad value means 100%."""
import types

import pytest

from openpilot.selfdrive.controls.lib import latcontrol_pid as lp


class _Params:
  def __init__(self, **v):
    self.v = v

  def get_bool(self, k):
    return bool(self.v.get(k, False))

  def get(self, k):
    if self.v.get(k) == 'boom':
      raise ValueError
    return self.v.get(k)


def _ctrl(**params):
  c = lp.LatControlPID.__new__(lp.LatControlPID)
  c._params = _Params(**params)
  c._param_poll_time = 0.0
  c.planted, c.trims = None, (1.0, 1.0)
  c._stock_kp, c._stock_ki, c._stock_kf = ([0., 30.], [0.2, 0.2]), ([0., 30.], [0.05, 0.05]), 1.0
  c.pid = types.SimpleNamespace(_k_p=None, _k_i=None, _k_d=None)
  c._reset_planted_filters = lambda: setattr(c, 'resets', getattr(c, 'resets', 0) + 1)
  return c


def _gains(c):
  return c.pid._k_p[1][0], c.pid._k_i[1][0], c.pid._k_d[1][0]


def test_100_percent_is_the_tune():
  c = _ctrl(PlantedSteering=True)  # trims not set at all
  c._update_planted()
  kp, ki, kd = _gains(c)
  assert kp == pytest.approx(0.2 * lp.PLANTED_KP_SCALE)
  assert ki == pytest.approx(0.05 * lp.PLANTED_KI_SCALE)
  assert kd == pytest.approx(0.2 * lp.PLANTED_KP_SCALE * lp.PLANTED_KD_SECONDS)


def test_trims_scale_damping_and_centering_only():
  base = _ctrl(PlantedSteering=True, PlantedDamping=2, PlantedCentering=2)
  base._update_planted()
  c = _ctrl(PlantedSteering=True, PlantedDamping=4, PlantedCentering=0)  # damping 200%, centering 50%
  c._update_planted()
  assert _gains(c)[0] == pytest.approx(_gains(base)[0])  # strength unchanged
  assert _gains(c)[1] == pytest.approx(_gains(base)[1] * 0.5)
  assert _gains(c)[2] == pytest.approx(_gains(base)[2] * 2.0)


def test_a_change_applies_without_resetting_the_steering():
  c = _ctrl(PlantedSteering=True, PlantedDamping=2)
  c._update_planted()
  resets = c.resets
  c._params.v['PlantedDamping'] = 3
  c._param_poll_time = 0.0
  c._update_planted()
  assert c.trims[0] == 1.5 and c.resets == resets  # new damping, filters kept (no jolt)


def test_bad_values_mean_100_percent_and_off_is_stock():
  for bad in (None, 'boom', 99, -5):
    c = _ctrl(PlantedSteering=True, PlantedDamping=bad)
    t = c._trim('PlantedDamping')
    assert t == (2.0 if bad == 99 else 0.5 if bad == -5 else 1.0)
  c = _ctrl(PlantedSteering=False, PlantedDamping=4, PlantedCentering=4)
  c._update_planted()
  assert c.pid._k_d == ([0.], [0.]) and c.pid._k_i == c._stock_ki  # planted off: the trims do nothing
