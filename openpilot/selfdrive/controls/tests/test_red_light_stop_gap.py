"""Red lights: stop-line assist stops a little short of the model's stop point (~2.4 m), not ~5 m (Dec 13: stops ended
well behind the line)."""
import types

import numpy as np

from openpilot.selfdrive.controls.lib import stop_line_assist as sla

DT = 0.05
ns = types.SimpleNamespace


class _SM:
  def __init__(self, d):
    self.d = d
    self.logMonoTime = d['logMonoTime']

  def __getitem__(self, k):
    return self.d[k]


def _stop_short(monkeypatch, v0=13.4):
  """A red light far enough ahead for the model to stop on it gently (0.7 m/s2); it plans its stop there and brakes
  just enough to stop on it. The car follows the planner with a 0.3 s lag. Returns how far short of the model's stop
  point the car stopped (m)."""
  light_at = v0 * v0 / (2.0 * 0.7)
  monkeypatch.setattr(sla, 'Params', lambda: ns(get_bool=lambda k: k == 'StopLineAssist', get=lambda k, **kw: None))
  monkeypatch.setattr(sla, 'ReferenceWatch', lambda: ns(get=lambda: ns(enabled=False, model='', curves={})))
  monkeypatch.setattr(sla, 'active_model_name', lambda params, big: '')
  assist = sla.StopLineAssist(DT)
  x, v, a_car = 0.0, v0, 0.0
  for _ in range(int(40 / DT)):
    d = light_at - x
    grid = np.linspace(0.5, 300, 600)
    plan_v = np.sqrt(np.maximum(v * v * (1.0 - grid / max(d, 0.5)), 0.0))  # to a stop at the light
    # brakes just enough to stop at the light; under 1 m/s openpilot's own stopping logic finishes the stop
    a_model = -v * v / (2.0 * max(d, 0.5)) if v > sla.MIN_SPEED else -1.0
    sm = _SM({'modelV2': ns(velocity=ns(x=plan_v), position=ns(x=grid), big=False),
              'radarState': ns(leadOne=ns(present=False, dRel=0.0)),
              'selfdriveState': ns(experimentalMode=True, enabled=True), 'carState': ns(gasPressed=False),
              sla.TSR_SERVICE: b'', sla.YOLO_SERVICE: b'', 'logMonoTime': {sla.TSR_SERVICE: 0, sla.YOLO_SERVICE: 0}})
    out = assist.update(sm, v, a_model)
    a_car += (out - a_car) * DT / 0.3
    v = max(0.0, v + a_car * DT)
    x += v * DT
    if v == 0.0:
      break
  assert v == 0.0, 'never stopped'
  return light_at - x


def test_stops_a_little_short_of_the_models_stop_not_five_metres(monkeypatch):
  for v0 in (8.9, 13.4, 17.9):  # 20, 30, 40 mph
    short = _stop_short(monkeypatch, v0=v0)
    assert 1.0 < short < 3.5, (v0, short)  # before the model's point (the line), but not well behind it


def test_the_old_margin_stopped_well_behind(monkeypatch):
  monkeypatch.setattr(sla, 'STOP_FRACTION', 0.90)
  monkeypatch.setattr(sla, 'STOP_MARGIN', 4.5)
  assert _stop_short(monkeypatch) > 4.0
