"""YOLO red lights: hand in hand with the model. Only when the model is already slowing for the light does it become
a full stop before the line, then the car waits for the gas. City streets only."""
import types

import numpy as np

from openpilot.selfdrive.controls.lib import stop_line_assist as sla

DT = 0.05
ns = types.SimpleNamespace
_NOTES: list = []
RED = bytes((sla.YOLO_VERSION, 0, 0, 0, 1, 70))
NONE = bytes((sla.YOLO_VERSION, 0, 0, 0, 0, 0))


class _SM:
  def __init__(self, d, alive=None):
    self.d = d
    self.logMonoTime = d['logMonoTime']
    self.alive = alive or {'liveMapDataSP': False}
    self.valid = self.alive

  def __getitem__(self, k):
    return self.d[k]


def _assist(monkeypatch, red=True):
  monkeypatch.setattr(sla, 'write_red_note', lambda n: _NOTES.append(n))
  on = {'StopLineAssist'} | ({'YoloRedLight'} if red else set())
  monkeypatch.setattr(sla, 'Params', lambda: ns(get_bool=lambda k: k in on, get=lambda k, **kw: None))
  monkeypatch.setattr(sla, 'ReferenceWatch', lambda: ns(get=lambda: ns(enabled=False, model='', curves={})))
  monkeypatch.setattr(sla, 'active_model_name', lambda params, big: '')
  return sla.StopLineAssist(DT)


def _drive(monkeypatch, seconds, slow_to=2.0, light_at=45.0, v0=9.0, red=True, yolo_red=True, gas_at=None,
           freeway_map=False, lead_d=None):
  """A red light `light_at` m ahead. The model slows to `slow_to` m/s at the light (never plans a full stop) and
  speeds up after it, asking to go whenever it's slower than that plan."""
  assist = _assist(monkeypatch, red)
  x, v, a_car, mono = 0.0, v0, 0.0, 0
  ts, xs, vs = [], [], []
  for n in range(int(seconds / DT)):
    t = n * DT
    d = light_at - x
    grid = np.linspace(0.5, 120, 240)
    slow = max(d, 0.5)
    lo = slow_to * slow_to
    plan_v = np.where(grid < slow, np.sqrt(np.maximum(lo, v * v - (v * v - lo) * grid / slow)),
                      np.minimum(12.0, np.sqrt(lo + 2 * 1.2 * np.maximum(grid - slow, 0.0))))
    a_model = float(np.clip((np.interp(v + 1.0, grid, plan_v) - v) / 0.5, -2.0, 1.5))
    gas = gas_at is not None and gas_at <= t < gas_at + 2.0
    mono += 1
    lmd = ns(speedLimitValid=True, speedLimit=29.0, roadName='')  # 65 mph
    sm = _SM({'modelV2': ns(velocity=ns(x=plan_v), position=ns(x=grid), big=False),
              'radarState': ns(leadOne=ns(present=lead_d is not None, dRel=lead_d or 0.0)),
              'selfdriveState': ns(experimentalMode=True, enabled=True), 'carState': ns(gasPressed=gas),
              'liveMapDataSP': lmd, sla.TSR_SERVICE: b'',
              sla.YOLO_SERVICE: RED if yolo_red and 0 < d < 40 else NONE,
              'logMonoTime': {sla.TSR_SERVICE: 0, sla.YOLO_SERVICE: mono}},
             alive={'liveMapDataSP': freeway_map})
    out = assist.update(sm, v, a_model)
    if gas:
      out = max(out, 1.0)
    a_car += (out - a_car) * DT / 0.3
    v = max(0.0, v + a_car * DT)
    x += v * DT
    ts.append(t)
    xs.append(x)
    vs.append(v)
  return np.array(ts), np.array(xs), np.array(vs)


def test_model_slowing_for_a_red_light_becomes_a_full_stop_before_the_line(monkeypatch):
  ts, xs, vs = _drive(monkeypatch, 40)
  stopped = np.nonzero(vs < 0.05)[0]
  assert stopped.size, 'never stopped'
  assert xs[stopped[0]] < 45.0  # before the light's line
  assert vs[stopped[0]:].max() < 0.05  # waits, though the model asks to go


def test_the_screen_is_told_once_per_stop(monkeypatch):
  _NOTES.clear()
  _drive(monkeypatch, 40)
  assert _NOTES == [1]
  _NOTES.clear()
  _drive(monkeypatch, 30, yolo_red=False)
  assert _NOTES == []


def test_the_gas_lets_it_go(monkeypatch):
  ts, xs, vs = _drive(monkeypatch, 40, gas_at=20)
  assert xs[-1] > 60.0 and vs[-1] > 3.0


def test_no_stop_without_yolo_or_with_the_switch_off(monkeypatch):
  for kw in ({'yolo_red': False}, {'red': False}):
    ts, xs, vs = _drive(monkeypatch, 30, **kw)
    assert vs.min() > 1.0  # the model's own slowdown only


def test_never_starts_a_stop_when_the_model_isnt_slowing(monkeypatch):
  ts, xs, vs = _drive(monkeypatch, 30, slow_to=8.0)  # the model hardly slows: YOLO's red alone does nothing
  assert vs.min() > 5.0


def test_never_on_a_freeway(monkeypatch):
  ts, xs, vs = _drive(monkeypatch, 30, freeway_map=True)  # the map says 65 mph: a freeway
  assert vs.min() > 1.0


def test_never_starts_with_a_lead_car_even_far_past_the_light(monkeypatch):
  ts, xs, vs = _drive(monkeypatch, 30, lead_d=90.0)  # a lead well past the light's line
  assert vs.min() > 1.0
