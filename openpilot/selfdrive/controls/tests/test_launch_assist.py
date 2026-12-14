from types import SimpleNamespace as NS

import numpy as np

from openpilot.selfdrive.car import speed_lock
from openpilot.selfdrive.controls.lib import launch_assist as la
from openpilot.selfdrive.modeld.constants import ModelConstants

MPH = 1 / 2.23694
DT = 0.05
T = np.asarray(ModelConstants.T_IDXS)


def _sm(plan_v, steer=0.0, lead_d=None):
  v = np.broadcast_to(np.asarray(plan_v, dtype=float), T.shape) if np.ndim(plan_v) == 0 else np.asarray(plan_v, dtype=float)
  return {'modelV2': NS(velocity=NS(x=list(v))), 'carState': NS(steeringAngleDeg=steer),
          'radarState': NS(leadOne=NS(present=lead_d is not None, dRel=lead_d or 0.0))}


def _launch(a_model=0.3, plan_mph=40.0, steps=40, **kw):
  """Stopped, then pulling away at v (rising): what launch assist gives each step."""
  L = la.LaunchAssist(DT)
  L.update(_sm(0.0), 0.0, 0.0, 0.0)  # standing at the light
  a, v, out = 0.0, 1.0, []
  for _ in range(steps):
    a = L.update(_sm(plan_mph * MPH, **kw), v, a_model, a)
    out.append((v, a, L.active))
    v += max(a, 0.0) * DT
  return L, out


def test_pulls_away_like_chronos():
  # Dec 14: DTRv6 asked ~0.3 pulling away, the driver pressed the gas every time
  L, out = _launch()
  assert all(b - a <= la.JERK * DT + 1e-9 for (_, a, _), (_, b, _) in zip(out, out[1:]))  # rises smoothly
  v, a, active = out[-1]
  assert active and abs(a - speed_lock.pickup_a(v)) < 1e-6  # then Chronos's push for the speed
  assert a > 1.0


def test_never_starts_the_car_or_brakes():
  L = la.LaunchAssist(DT)
  assert L.update(_sm(10.0), 0.0, 0.0, 0.0) == 0.0  # stopped: the model (or the gas) starts it
  assert L.update(_sm(10.0), 1.0, -0.5, 0.0) == -0.5  # the model slowing: left alone
  assert L.update(_sm(10.0), 1.0, 0.05, 0.0) == 0.05  # the model not really going yet: left alone
  assert L.update(_sm(10.0), 1.0, 1.9, 1.9) == 1.9  # the model already pushing more: left alone


def test_not_past_where_the_model_is_headed():
  _, out = _launch(plan_mph=1.0 / MPH)  # the model only wants to roll at about this speed
  assert not any(active for _, _, active in out[5:])
  L = la.LaunchAssist(DT)
  L.update(_sm(0.0), 0.0, 0.0, 0.0)
  v = 10 * MPH
  a = L.update(_sm(v + la.HEADROOM / 2), v, 0.2, 2.0)  # half the headroom left: half the push
  assert abs(a - speed_lock.pickup_a(v) / 2) < 1e-6


def test_none_for_a_planned_stop_turning_or_without_a_stop_first():
  plan = np.linspace(8.0, 0.0, T.size)  # another light just ahead
  L = la.LaunchAssist(DT)
  L.update(_sm(0.0), 0.0, 0.0, 0.0)
  assert L.update(_sm(plan), 3.0, 0.3, 0.3) == 0.3 and not L.armed  # this launch is over
  _, out = _launch(steer=60.0)  # turning at the corner: the model's own pace
  assert not any(active for _, _, active in out)
  L = la.LaunchAssist(DT)  # cruising, never stopped
  assert L.update(_sm(30.0), 10.0, 0.3, 0.3) == 0.3


def test_ends_at_speed_or_after_a_while():
  L = la.LaunchAssist(DT)
  L.update(_sm(0.0), 0.0, 0.0, 0.0)
  assert L.update(_sm(30.0), la.END_MPH * MPH, 0.3, 1.0) == 0.3 and not L.armed
  L.update(_sm(0.0), 0.0, 0.0, 0.0)
  for _ in range(int(la.WINDOW_S / DT) + 2):
    a = L.update(_sm(30.0), 5.0, 0.3, 1.0)
  assert a == 0.3 and not L.armed


def test_gentler_behind_a_close_car():
  _, out = _launch(lead_d=8.0)
  v, a, _ = out[-1]
  assert abs(a - speed_lock.pickup_a(v, close=True)) < 1e-6


def test_an_error_turns_it_off():
  L = la.LaunchAssist(DT)
  L.update(_sm(0.0), 0.0, 0.0, 0.0)
  assert L.update({}, 3.0, 0.3, 0.3) == 0.3 and L.disabled
  assert L.update(_sm(30.0), 3.0, 0.3, 0.3) == 0.3
