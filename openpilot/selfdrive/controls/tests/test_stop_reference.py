import json
import types
from pathlib import Path

import numpy as np

from openpilot.selfdrive.controls.lib import stop_line_assist as sla
from openpilot.selfdrive.controls.lib import stop_reference as R

SEED = Path(__file__).parent / 'stop_ref_fairy_tale.jsonl'  # 4 Fairy Tale + assist stops (1 light, 3 stop signs)
FT = 'Fairy Tale Model v1.1 (November 20, 2026)'
DT = 0.05
ns = types.SimpleNamespace


def test_the_reference_curves_come_from_the_reference_models_stops():
  ref = R.load_reference(SEED, Path('/nonexistent'))
  assert ref.model == FT and set(ref.curves) == {'light', 'sign'}
  light = ref.curves['light']
  d, a = light.at(6.0)  # 13 mph: Fairy Tale braked ~2.4 m/s2 about 8 m out
  assert 6 < d < 10 and -2.7 < a < -2.1
  assert all(np.diff(light.d) >= 0)  # one curve: further out the faster
  assert light.at(20.0)[0] > light.at(11.0)[0]  # past the fastest reference stop: extrapolated, still rising


def test_match_coasts_with_room_brakes_on_the_curve_and_firmer_when_late():
  c = R.load_reference(SEED, Path('/nonexistent')).curves['light']
  d, a = c.at(8.0)
  assert abs(R.match_accel(c, 8.0, d) - a) < 0.05
  assert R.match_accel(c, 8.0, 2 * d) == c.a_coast  # lots of room: coast like Fairy Tale
  assert R.match_accel(c, 8.0, 0.7 * d) < a  # behind it: firmer


def _sim(tmp_path, monkeypatch, model_name, model_brake, v0=11.0, stop_at=90.0):
  """A light `stop_at` m ahead; the model brakes by `model_brake(v, d)` and plans its stop at the light. The car
  follows the planner's accel with a 0.3 s lag. Returns (positions, speeds, accels sent, the model's accels)."""
  ref_dir = tmp_path / 'ref'
  ref_dir.mkdir()
  (ref_dir / 'stops.jsonl').write_text(SEED.read_text())
  monkeypatch.setattr(sla, 'ReferenceWatch', lambda: R.ReferenceWatch(ref_dir / 'stops.jsonl', ref_dir / 'cfg.json'))
  monkeypatch.setattr(sla, 'active_model_name', lambda params, big: model_name)
  monkeypatch.setattr(sla, 'Params', lambda: ns(get_bool=lambda k: k == 'StopLineAssist'))
  assist = sla.StopLineAssist(DT)
  x, v, a_car = 0.0, v0, 0.0
  xs, vs, sent, asked = [], [], [], []
  for _ in range(int(40 / DT)):
    d = stop_at - x
    grid = np.linspace(0, 150, 301)  # dense near, as the model's time-spaced points are when slowing
    plan_v = np.sqrt(np.maximum(0.0, v * v * (1 - grid / max(d, 0.1)))) if d > 0.2 else np.zeros(301)
    sm = {'modelV2': ns(velocity=ns(x=plan_v), position=ns(x=grid), big=False),
          'radarState': ns(leadOne=ns(present=False, dRel=0.0)),
          'selfdriveState': ns(experimentalMode=True, enabled=True), 'carState': ns(gasPressed=False),
          'customReservedRawData1': b''}
    sm = ns(**sm, logMonoTime={'customReservedRawData1': 0})
    sm.__getitem__ = None
    smd = _SM(sm)
    a_model = model_brake(v, d) if d > 0 else -1.0
    out = assist.update(smd, v, a_model)
    asked.append(a_model)
    a_car += (out - a_car) * DT / 0.3
    v = max(0.0, v + a_car * DT)
    x += v * DT
    xs.append(x)
    vs.append(v)
    sent.append(out)
    if v == 0.0:
      break
  return np.array(xs), np.array(vs), np.array(sent), np.array(asked)


class _SM:
  def __init__(self, n):
    self.n = n
    self.logMonoTime = n.logMonoTime

  def __getitem__(self, k):
    return getattr(self.n, k)


def _early_hard(v, d):  # a model that starts braking far out, firmer than it needs to
  return -min(2.8, 1.3 * v * v / (2 * max(d, 0.5))) if d < 70 else 0.0


def _early_long(v, d):  # a model that starts a long gentle brake far out, where Fairy Tale still coasts
  return -min(2.8, 1.05 * v * v / (2 * max(d, 0.5))) if d < 75 else 0.0


def test_another_model_stops_like_the_reference_at_its_stop_point(tmp_path, monkeypatch):
  xs, vs, sent, model = _sim(tmp_path, monkeypatch, 'Other Model', _early_long)
  assert vs[-1] == 0.0 and 88.5 < xs[-1] <= 90.5  # stopped at the light (within the car's lag)
  ref = R.load_reference(SEED, Path('/nonexistent')).curves['light']
  d_at = 90.0 - xs
  # it coasted where the model already braked: 45-70 m out, Fairy Tale's coast instead of the model's braking
  far = (d_at > 45) & (d_at < 70)
  assert model[far].max() < -0.4 and sent[far].min() > -0.3
  # and once the brake came in, at the reference's speed for each distance (within ~2 mph) at 8-18 mph
  mid = (vs > 3.6) & (vs < 8.0)
  v_ref = np.array([ref.v_at(d) for d in d_at[mid]])
  assert np.median(np.abs(vs[mid] - v_ref)) < 0.9


def test_a_model_braking_much_too_early_is_eased_by_the_full_cap_and_still_stops_in_time(tmp_path, monkeypatch):
  xs, vs, sent, model = _sim(tmp_path, monkeypatch, 'Other Model', _early_hard)
  far = ((90.0 - xs) > 40) & ((90.0 - xs) < 60)
  assert np.all(sent[far] >= model[far] + sla.SOFTEN_MAX - 0.05) and vs[-1] == 0.0 and xs[-1] <= 90.5


def test_the_reference_model_itself_keeps_the_assist_as_it_was(tmp_path, monkeypatch):
  xs, vs, sent, model = _sim(tmp_path, monkeypatch, FT, _early_hard)
  far = (90.0 - xs > 40) & (90.0 - xs < 60)
  assert sent[far].min() < -0.8 and np.all(sent <= model + 0.15)  # its own early braking stands: the assist only adds


def test_easing_a_model_off_is_capped(tmp_path, monkeypatch):
  very_early = lambda v, d: -min(2.8, 2.5 * v * v / (2 * max(d, 0.5))) if d < 70 else 0.0  # noqa: E731
  xs, vs, sent, model = _sim(tmp_path, monkeypatch, 'Other Model', very_early)
  assert np.all(sent <= model + sla.SOFTEN_MAX + 1e-6) and xs[-1] <= 90.5


def test_stops_from_another_model_never_become_the_reference(tmp_path):
  stops = tmp_path / 'stops.jsonl'
  chronos = [json.loads(line) for line in SEED.read_text().splitlines()]
  for s in chronos:
    s['model'] = 'Chronos (December 02, 2026)'  # a drive on another model, even with more stops than Fairy Tale
  stops.write_text(''.join(json.dumps(s) + '\n' for s in chronos))
  ref = R.load_reference(stops, tmp_path / 'none.json')
  assert ref.model == R.DEFAULT_MODEL and not ref.curves  # Fairy Tale, no stops yet: every model stops its own way
  stops.write_text(stops.read_text() + SEED.read_text().splitlines()[0] + '\n{"cut off mid-wr')
  ref = R.load_reference(stops, tmp_path / 'none.json')
  assert ref.model == R.DEFAULT_MODEL and ref.curves  # one Fairy Tale stop collected: it's the reference, Chronos isn't


def test_the_fairy_tale_with_the_most_stops_and_a_config_still_wins(tmp_path):
  stops = tmp_path / 'stops.jsonl'
  own = [json.loads(line) for line in SEED.read_text().splitlines()]
  for s in own:
    s['model'] = 'Fairy tale model (November 18, 2026)'
  stops.write_text(''.join(json.dumps(s) + '\n' for s in own))
  assert R.load_reference(stops, tmp_path / 'none.json').model == 'Fairy tale model (November 18, 2026)'
  cfg = tmp_path / 'reference.json'
  cfg.write_text(json.dumps({'model': 'Other', 'enabled': True}))
  ref = R.load_reference(stops, cfg)
  assert ref.model == 'Other' and not ref.curves
