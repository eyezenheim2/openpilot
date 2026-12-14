"""Red lights: with a steady stop point, stop-line assist ends ~5 m short of the model's stop (never past it). On the road
the model's point moves ahead as the car nears it, so real stops end closer (Fairy Tale, Dec 8-13: ~1.9 m)."""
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


def test_stops_about_five_metres_short_of_a_steady_stop_point(monkeypatch):
  for v0 in (8.9, 13.4, 17.9):  # 20, 30, 40 mph
    short = _stop_short(monkeypatch, v0=v0)
    assert 4.0 < short < 6.0, (v0, short)  # well before the model's point: it can be past the line at night


def test_the_models_braking_for_a_light_is_never_eased(monkeypatch):
  """Dec 14 2026, DTRv6: braking -1.1 m/s2 for a light ~45 m ahead at 26 mph. The old "match the reference" mode sent
  -0.11 there (Fairy Tale coasted at that distance) and the car coasted toward the light. The assist only adds now."""
  monkeypatch.setattr(sla, 'Params', lambda: ns(get_bool=lambda k: k == 'StopLineAssist', get=lambda k, **kw: None))
  assert not hasattr(sla, 'SOFTEN_MAX') and not hasattr(sla, 'ReferenceWatch')
  assist = sla.StopLineAssist(DT)
  v, x, light_at = 11.6, 0.0, 60.0
  for _ in range(int(3.0 / DT)):
    d = light_at - x
    grid = np.linspace(0.5, 300, 600)
    sm = _SM({'modelV2': ns(velocity=ns(x=np.sqrt(np.maximum(v * v * (1.0 - grid / d), 0.0))), position=ns(x=grid), big=False),
              'radarState': ns(leadOne=ns(present=False, dRel=0.0)),
              'selfdriveState': ns(experimentalMode=True, enabled=True), 'carState': ns(gasPressed=False),
              sla.TSR_SERVICE: b'', sla.YOLO_SERVICE: b'', 'logMonoTime': {sla.TSR_SERVICE: 0, sla.YOLO_SERVICE: 0}})
    a_model = -1.1
    assert assist.update(sm, v, a_model) <= a_model + 1e-9
    v += a_model * DT
    x += v * DT