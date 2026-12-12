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
           freeway_map=False, lead_d=None, late_from=None, stop_plan=False, red_from=40.0, log_a=None,
           wants_from=None):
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
    if late_from is not None and d > late_from:  # the model holds its speed until late_from m out (night)
      plan_v = np.full_like(grid, v0)
    if stop_plan:  # the model plans a full stop 2 m past the line (where it stopped at night)
      stop_x = max(d + 2.0, 0.5)
      plan_v = np.sqrt(np.maximum(v * v * (1.0 - grid / stop_x), 0.0))
      if late_from is not None and d > late_from:
        plan_v = np.full_like(grid, v0)
    a_model = float(np.clip((np.interp(v + 1.0, grid, plan_v) - v) / 0.5, -2.0, 1.5))
    gas = gas_at is not None and gas_at <= t < gas_at + 2.0
    mono += 1
    lmd = ns(speedLimitValid=True, speedLimit=29.0, roadName='')  # 65 mph
    if stop_plan:  # the model brakes just enough to stop at its point (2 m past the line), its planner only from late_from
      need = -v * v / (2.0 * max(d + 2.0, 0.5))
      a_model = need if late_from is None or d <= late_from else 0.0
    wants = (-v * v / (2.0 * max(d + 2.0, 0.5)) if wants_from is not None and d < wants_from else a_model)
    sm = _SM({'modelV2': ns(velocity=ns(x=plan_v), position=ns(x=grid), big=False,
                            action=ns(desiredAcceleration=wants)),
              'radarState': ns(leadOne=ns(present=lead_d is not None, dRel=lead_d or 0.0)),
              'selfdriveState': ns(experimentalMode=True, enabled=True), 'carState': ns(gasPressed=gas),
              'liveMapDataSP': lmd, sla.TSR_SERVICE: b'',
              sla.YOLO_SERVICE: RED if yolo_red and 0 < d < red_from else NONE,
              'logMonoTime': {sla.TSR_SERVICE: 0, sla.YOLO_SERVICE: mono}},
             alive={'liveMapDataSP': freeway_map})
    out = assist.update(sm, v, a_model)
    if log_a is not None:
      log_a.append(a_car)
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


def test_never_stops_by_itself_when_the_model_isnt_slowing(monkeypatch):
  ts, xs, vs = _drive(monkeypatch, 30, slow_to=8.0)  # the model hardly slows: the red alone only eases the speed
  assert vs.min() > 4.0  # it follows the model's own small slowdown: never a stop


def test_night_coast_then_the_model_then_a_firm_stop_before_the_line(monkeypatch):
  # like Dec 11 evening: the model holds 15 mph (6.7 m/s) until ~25 m out, then stops 2 m past the line
  # the model wants to slow from ~45 m (its desired acceleration), its plan only follows from 25 m
  kw = dict(v0=6.7, light_at=60.0, late_from=25.0, stop_plan=True, red_from=55.0, wants_from=45.0)
  a_off, a_on = [], []
  _, xs0, vs0 = _drive(monkeypatch, 40, red=False, log_a=a_off, **kw)
  _, xs1, vs1 = _drive(monkeypatch, 40, log_a=a_on, **kw)
  assert xs0[-1] > 60.0  # without it: creeps over the line, as on the drive
  stop1 = np.nonzero(vs1 < 0.05)[0][0]
  assert 52.0 < xs1[stop1] < 60.0  # with it: stops before the line (a few metres, not far back)
  a_on, a_off = np.array(a_on), np.array(a_off)
  assert a_on[vs1 > 3.0].min() > -0.8  # coast, then the model's gentle slowdown, while above ~7 mph
  assert a_on.min() < -1.2  # and a firm settle at the end
  first = lambda a: int(np.nonzero(a < -0.25)[0][0])
  assert first(a_on) * DT < first(a_off) * DT - 3.0  # and starts slowing seconds earlier


def test_never_on_a_freeway(monkeypatch):
  ts, xs, vs = _drive(monkeypatch, 30, freeway_map=True)  # the map says 65 mph: a freeway
  assert vs.min() > 1.0


def test_never_starts_with_a_lead_car_even_far_past_the_light(monkeypatch):
  ts, xs, vs = _drive(monkeypatch, 30, lead_d=90.0)  # a lead well past the light's line
  assert vs.min() > 1.0


def test_coast_lets_go_when_the_model_never_slows(monkeypatch):
  # a red the model ignores (another lane's, or the next intersection's): ease a little, then back to the model
  ts, xs, vs = _drive(monkeypatch, 30, slow_to=9.0, light_at=200.0, red_from=1000.0)
  assert vs.min() > 7.5 and vs[-1] > 8.5  # a 4 s coast at most, then the model's speed
  assert vs[-1] > 8.5  # and back at the model's speed


def test_coast_waits_for_the_model_to_want_it(monkeypatch):
  # the red is seen far out; the model doesn't want to slow for 6 s: the early slowdown lets go before that
  ts, xs, vs = _drive(monkeypatch, 12, v0=6.7, light_at=90.0, late_from=0.0, red_from=85.0)
  assert vs.min() > 5.0 and vs[-1] > 6.0  # coasted ~4 s at most, then back to the model
