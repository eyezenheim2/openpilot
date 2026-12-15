"""Red lights: stop-line assist ends ~1 m short of the model's own stop point, and never brakes harder than a comfortable
stop for a light (Dec 14 2026: it aimed ~5 m short, a car length behind the line, braking up to 2.5 m/s2 more than
Chronos to get there)."""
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


def _stop_short(monkeypatch, v0=13.4, model_decel=0.7, peaks=None):
  """A red light far enough ahead for the model to stop on it gently (0.7 m/s2); it plans its stop there and brakes
  just enough to stop on it. The car follows the planner with a 0.3 s lag. Returns how far short of the model's stop
  point the car stopped (m)."""
  light_at = v0 * v0 / (2.0 * model_decel)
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
    if peaks is not None:
      peaks.append((a_model, out))
    a_car += (out - a_car) * DT / 0.3
    v = max(0.0, v + a_car * DT)
    x += v * DT
    if v == 0.0:
      break
  assert v == 0.0, 'never stopped'
  return light_at - x


def test_stops_about_a_metre_short_of_the_models_stop_point(monkeypatch):
  for v0 in (8.9, 13.4, 17.9):  # 20, 30, 40 mph
    short = _stop_short(monkeypatch, v0=v0)
    assert 0.3 < short < 2.0, (v0, short)  # just short of the model's point, never past it


def test_never_brakes_harder_than_a_comfortable_stop_for_a_light(monkeypatch):
  """A model that leaves its stop late (stops at 2.4 m/s2 by itself): the assist adds braking only up to
  LIGHT_COMFORT_DECEL; anything firmer is the model's own."""
  for v0, decel in ((13.4, 0.7), (13.4, 1.2), (17.9, 2.4)):
    peaks = []
    _stop_short(monkeypatch, v0=v0, model_decel=decel, peaks=peaks)
    assert all(out >= min(a_model, -sla.LIGHT_COMFORT_DECEL) - 1e-6 for a_model, out in peaks), (v0, decel)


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

def _hard_brake_stop(monkeypatch, v0=12.3, stop_at=32.0, model_decel=3.0, lead_d=None, creep=0.0):
  """Dec 14 2026 night, 22:25: Chronos plans its stop ~stop_at m ahead but brakes ~3 m/s2 (1.5-1.9 would do). With creep,
  its stop point moves ahead that many metres per metre travelled. Returns (how far short of the first planned point the
  car stopped, the outputs)."""
  monkeypatch.setattr(sla, 'Params', lambda: ns(get_bool=lambda k: k == 'StopLineAssist', get=lambda k, **kw: None))
  assist = sla.StopLineAssist(DT)
  x, v, a_car, outs = 0.0, v0, 0.0, []
  for _ in range(int(40 / DT)):
    d = max(stop_at + creep * x - x, 0.5)
    grid = np.linspace(0.5, 300, 600)
    plan_v = np.where(grid < d, v * np.sqrt(np.clip(1.0 - grid / d, 0.0, 1.0)), 0.0)
    a_model = -min(model_decel, v / 0.5) if v > 0.05 else -0.5
    lead = ns(present=lead_d is not None, dRel=(lead_d - x) if lead_d is not None else 0.0)
    sm = _SM({'modelV2': ns(velocity=ns(x=plan_v), position=ns(x=grid), big=False), 'radarState': ns(leadOne=lead),
              'selfdriveState': ns(experimentalMode=True, enabled=True), 'carState': ns(gasPressed=False),
              sla.TSR_SERVICE: b'', sla.YOLO_SERVICE: b'', 'logMonoTime': {sla.TSR_SERVICE: 0, sla.YOLO_SERVICE: 0}})
    out = assist.update(sm, v, a_model)
    outs.append((a_model, out))
    a_car += (out - a_car) * DT / 0.3
    v = max(0.0, v + a_car * DT)
    x += v * DT
    if v == 0.0:
      break
  assert v == 0.0, 'never stopped'
  return stop_at - x, outs


def test_chronos_braking_harder_than_its_stop_needs_is_eased(monkeypatch):
  """22:25: it planned to stop ~32 m ahead from 27 mph and braked 3.1 m/s2, ending 5-6 m short. Now ~1 m short."""
  for v0, stop_at in ((12.3, 32.0), (13.4, 45.0), (8.9, 20.0)):
    short, outs = _hard_brake_stop(monkeypatch, v0=v0, stop_at=stop_at)
    assert 0.2 < short < 2.0, (v0, stop_at, short)
    assert all(out <= 0.0 and out <= a_model + sla.LIGHT_LIFT_MAX + 1e-6 for a_model, out in outs)


def test_a_stop_point_that_creeps_ahead_isnt_followed_further(monkeypatch):
  short, _ = _hard_brake_stop(monkeypatch, creep=0.15)
  assert short > 0.2, short  # never past the first (closest) point it planned


def test_with_a_car_ahead_the_models_braking_is_its_own(monkeypatch):
  _, outs = _hard_brake_stop(monkeypatch, lead_d=34.0)
  assert all(out <= a_model + 1e-9 for a_model, out in outs)


def _loop_stop(monkeypatch, line=60.0, v0=12.0):
  """Dec 15 2026, 40 mph light: the model kept its stop point at the line, with dips a few metres short now and then,
  and once the car was slower than its own plan the point slid in to just ahead of the car. The model itself brakes for
  the line all along. Returns where the car stopped."""
  monkeypatch.setattr(sla, 'Params', lambda: ns(get_bool=lambda k: k == 'StopLineAssist', get=lambda k, **kw: None))
  assist = sla.StopLineAssist(DT)
  x, v, a_car = 0.0, v0, 0.0
  plan_decel = v0 * v0 / (2.0 * line)
  for n in range(int(40 / DT)):
    d = line - x
    point = d - 6.0 if n % 50 < 8 else d  # a dip 6 m short for 0.4 s every 2.5 s
    if v < (2.0 * plan_decel * max(d, 0.0)) ** 0.5 - 1.0:
      point = min(point, 4.0)  # slower than its plan: the point slides in to just ahead of the car
    grid = np.linspace(0.5, 300, 600)
    plan_v = np.sqrt(np.maximum(v * v * (1.0 - grid / max(point, 0.5)), 0.0))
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
  return x


def test_its_own_braking_doesnt_pull_the_stop_point_in(monkeypatch):
  x = _loop_stop(monkeypatch)
  assert 57.0 < x <= 60.0, x  # near the line (was ~12 m short on the road), never past it
