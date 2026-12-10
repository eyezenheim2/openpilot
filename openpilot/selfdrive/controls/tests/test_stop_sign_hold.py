"""A stop-sign stop stays stopped until the driver presses the gas: never a timer, a lead car or the model."""
import types

import numpy as np

from openpilot.selfdrive.controls.lib import stop_line_assist as sla

DT = 0.05
ns = types.SimpleNamespace
YOLO_STOP = bytes((sla.YOLO_VERSION, 1, 85, 20))


class _SM:
  def __init__(self, d):
    self.d = d
    self.logMonoTime = d['logMonoTime']

  def __getitem__(self, k):
    return self.d[k]


def _assist(monkeypatch):
  on = {'StopLineAssist', 'YoloStopSign'}
  monkeypatch.setattr(sla, 'Params', lambda: ns(get_bool=lambda k: k in on, get=lambda k, **kw: None))
  monkeypatch.setattr(sla, 'ReferenceWatch', lambda: ns(get=lambda: ns(enabled=False, model='', curves={})))
  monkeypatch.setattr(sla, 'active_model_name', lambda params, big: '')
  return sla.StopLineAssist(DT)


def _drive(monkeypatch, seconds, gas_at=None, lead_at=None, sign_at=45.0, v0=9.0, gas_for=2.0):
  """A stop sign `sign_at` m ahead. The model plans a rolling stop (slows to ~2 m/s at the sign, then speeds up) and
  asks to accelerate whenever it's slower than that plan. YOLO confirms the sign. The car follows the planner's accel
  with a 0.3 s lag. Returns (times, positions, speeds, accels sent, the model's accels)."""
  assist = _assist(monkeypatch)
  x, v, a_car, mono = 0.0, v0, 0.0, 0
  ts, xs, vs, sent, asked = [], [], [], [], []
  for n in range(int(seconds / DT)):
    t = n * DT
    d = sign_at - x
    grid = np.linspace(0.5, 120, 240)
    slow = max(d, 0.5)
    plan_v = np.where(grid < slow, np.sqrt(np.maximum(4.0, v * v - (v * v - 4.0) * grid / slow)),
                      np.minimum(12.0, np.sqrt(4.0 + 2 * 1.2 * np.maximum(grid - slow, 0.0))))
    a_model = float(np.clip((np.interp(v + 1.0, grid, plan_v) - v) / 0.5, -2.0, 1.5))  # brake toward the plan, or go when below it
    gas = gas_at is not None and gas_at <= t < gas_at + gas_for  # a short press, then the foot comes off
    lead = lead_at is not None and t >= lead_at
    mono += 1
    sm = _SM({'modelV2': ns(velocity=ns(x=plan_v), position=ns(x=grid), big=False),
              'radarState': ns(leadOne=ns(present=lead, dRel=6.0)),
              'selfdriveState': ns(experimentalMode=True, enabled=True), 'carState': ns(gasPressed=gas),
              sla.TSR_SERVICE: b'', sla.YOLO_SERVICE: YOLO_STOP if 10 < d < 40 else bytes((1, 0, 0, 0)),
              'logMonoTime': {sla.TSR_SERVICE: 0, sla.YOLO_SERVICE: mono}})
    out = assist.update(sm, v, a_model)
    if gas:
      out = max(out, 1.0)  # the driver's foot
    a_car += (out - a_car) * DT / 0.3
    v = max(0.0, v + a_car * DT)
    x += v * DT
    ts.append(t)
    xs.append(x)
    vs.append(v)
    sent.append(out)
    asked.append(a_model)
  return np.array(ts), np.array(xs), np.array(vs), np.array(sent), np.array(asked)


def test_stops_before_the_sign_and_waits_a_full_minute(monkeypatch):
  ts, xs, vs, sent, asked = _drive(monkeypatch, 75)
  stopped = np.nonzero(vs < 0.05)[0]
  assert stopped.size, 'never stopped'
  first = stopped[0]
  assert xs[first] < 45.0  # before the sign
  assert ts[first] < 15
  after = slice(first, None)
  assert vs[after].max() < 0.05  # never moves again, though the model asks to go the whole time
  assert ts[-1] - ts[first] > 60
  assert xs[-1] - xs[first] < 0.05


def test_a_car_pulling_up_ahead_does_not_let_it_go(monkeypatch):
  ts, xs, vs, sent, asked = _drive(monkeypatch, 40, lead_at=20)
  first = np.nonzero(vs < 0.05)[0][0]
  assert ts[first] < 20 and vs[first:].max() < 0.05


def test_the_gas_lets_it_go_and_the_same_sign_doesnt_catch_it_again(monkeypatch):
  ts, xs, vs, sent, asked = _drive(monkeypatch, 40, gas_at=25)
  first = np.nonzero(vs < 0.05)[0][0]
  assert ts[first] < 25
  assert vs[ts < 25][first:].max() < 0.05  # waiting until the gas
  assert xs[-1] > 60.0 and vs[-1] > 3.0  # then gone, past the sign
  past = ts > 27.5  # foot off the gas: the model drives, and the same sign doesn't stop it again
  assert np.abs(sent[past] - asked[past]).max() < 1e-6
