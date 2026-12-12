"""The steering recorder: the driver takes the wheel in a bend and lets go; what the wheel did afterwards is saved."""
import json

from openpilot.selfdrive.controls.lib import steer_recorder as sr

DT = 1.0 / sr.SAMPLE_HZ


def _drive(rec, phases, t0=0.0, v=8.0):
  """phases: (seconds, wheel(t_in_phase) or number, model, driver torque, pressed). Returns the events saved."""
  t, out = t0, []
  for secs, wheel, model, drv, pressed in phases:
    for k in range(round(secs * sr.SAMPLE_HZ)):
      w = wheel(k * DT) if callable(wheel) else wheel
      s = sr.Sample(t=t, v=v, wheel=w, rate=0.0, model=model, target=model, out=0.3, drv=drv, pressed=pressed, lat=True)
      ev = rec.add(s)
      if ev is not None:
        out.append(ev)
      t += DT
  return out


def _rec(tmp_path):
  return sr.SteerRecorder(tmp_path, context=lambda: {'model': 'test', 'planted': True, 'gps': [37.7, -122.4]})


def test_a_spring_back_after_helping_round_a_bend_is_saved(tmp_path):
  rec = _rec(tmp_path)
  evs = _drive(rec, [(2.0, 30.0, 30.0, 0.0, False),  # in a right bend, openpilot steering
                     (1.5, 60.0, 40.0, 1800.0, True),  # the driver helps it round to 60 deg
                     (4.0, lambda t: max(60.0 - 60.0 * t, 25.0), 40.0, 0.0, False)])  # lets go: it springs back
  assert len(evs) == 1
  e = evs[0]
  [r] = e['releases']
  assert r['helping'] and r['wheel'] == 60.0 and r['model'] == 40.0 and r['moved'] <= -30.0 and not r['past_center']
  assert e['planted'] and e['gps'] and e['cols'] == sr.COLS and len(e['rows']) > 5.5 * sr.SAMPLE_HZ
  assert e['rows'][0][0] == 0.0  # starts PRE_S before the press
  saved = [json.loads(line) for p in tmp_path.glob('*.jsonl') for line in p.read_text().splitlines()]
  assert saved == [e]


def test_swinging_past_center_is_flagged(tmp_path):
  rec = _rec(tmp_path)
  evs = _drive(rec, [(1.0, 0.0, -8.0, 0.0, False), (1.0, 25.0, -8.0, 2000.0, True),
                     (4.0, lambda t: max(25.0 - 40.0 * t, -10.0), -8.0, 0.0, False)])
  assert evs and evs[0]['releases'][0]['past_center']


def test_re_grabs_are_one_event_and_noted(tmp_path):
  rec = _rec(tmp_path)
  evs = _drive(rec, [(1.0, 30.0, 30.0, 0.0, False), (1.0, 50.0, 30.0, 1500.0, True), (0.5, 45.0, 30.0, 0.0, False),
                     (1.0, 50.0, 30.0, 1500.0, True), (4.0, 50.0, 30.0, 0.0, False)])
  assert len(evs) == 1 and len(evs[0]['releases']) == 2
  assert evs[0]['releases'][0]['regrab_s'] is not None and evs[0]['releases'][1]['regrab_s'] is None


def test_straight_road_nudges_that_change_nothing_are_not_kept(tmp_path):
  rec = _rec(tmp_path)
  assert _drive(rec, [(1.0, 1.0, 1.0, 0.0, False), (1.0, 4.0, 1.0, 900.0, True), (4.0, 3.0, 1.0, 0.0, False)]) == []


def test_brushes_and_manual_driving_are_not_events(tmp_path):
  rec = _rec(tmp_path)
  assert _drive(rec, [(1.0, 30.0, 30.0, 0.0, False), (0.1, 60.0, 30.0, 1500.0, True), (4.0, 30.0, 30.0, 0.0, False)]) == []
  t, out = 0.0, []
  for _ in range(5 * sr.SAMPLE_HZ):  # openpilot not steering
    out.append(rec.add(sr.Sample(t=t, v=8.0, wheel=60.0, rate=0.0, model=0.0, target=0.0, out=0.0, drv=1500.0,
                                 pressed=True, lat=False)))
    t += DT
  assert not any(out)


def test_the_holding_target_shows_up(tmp_path):
  rec = _rec(tmp_path)
  t, evs = 0.0, []
  for secs, wheel, model, target, drv, pressed in [(1.0, 30.0, 30.0, 30.0, 0.0, False), (1.0, 55.0, 40.0, 40.0, 1500.0, True),
                                                    (4.0, 55.0, 40.0, 55.0, 0.0, False)]:  # the release hold at 55
    for _ in range(round(secs * sr.SAMPLE_HZ)):
      ev = rec.add(sr.Sample(t=t, v=8.0, wheel=wheel, rate=0.0, model=model, target=target, out=0.5, drv=drv,
                             pressed=pressed, lat=True))
      evs += [ev] if ev else []
      t += DT
  r = evs[0]['releases'][0]
  assert r['holding'] and r['target'] == 55.0 and r['moved'] == 0.0


def test_report(tmp_path):
  rec = _rec(tmp_path)
  _drive(rec, [(2.0, 30.0, 30.0, 0.0, False), (1.5, 60.0, 40.0, 1800.0, True),
               (4.0, lambda t: max(60.0 - 60.0 * t, 25.0), 40.0, 0.0, False)])
  evs = sr.load(tmp_path)
  assert '1 sprang back' in sr.report(evs) and 'helping' in sr.report(evs, 0) and 'no event 5' in sr.report(evs, 5)
