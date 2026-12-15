from openpilot.selfdrive.controls.lib import stop_recorder as sr

HZ = sr.SAMPLE_HZ


def _drive(rec, v0=11.0, cruise_s=6.0, coast_s=2.0, decel=2.0, gas_until=None, brake=False, lead_d=None, sign=False,
           off=False):
  """Cruise, coast (the model plans to slow), brake to a stop at `decel`, stand still a second."""
  t, v, out = 0.0, v0, []
  while True:
    phase = 'cruise' if t < cruise_s else 'coast' if t < cruise_s + coast_s else 'brake' if v > 0 else 'stop'
    a = {'cruise': 0.0, 'coast': -0.1, 'brake': -decel, 'stop': 0.0}[phase]
    planning = phase != 'cruise'
    gas, braking = gas_until is not None and t < gas_until, brake and phase == 'brake'
    s = sr.Sample(t=t, v=v, a=a, model_a=a * 0.8, sent_a=a, stop_x=None, min_v=0.5 if planning else v, min_x=20.0,
                  clean=not gas and not braking and not (off and phase == 'brake'),
                  lead_d=lead_d, sign=sign and planning, brake=braking, gas=gas)
    out.append(rec.add(s))
    if phase == 'stop' and t > cruise_s + coast_s + v0 / decel + 1.0:
      return [x for x in out if x]
    v = max(0.0, v + a / HZ)
    t += 1 / HZ


def test_a_clean_stop_is_saved_with_its_coast_and_braking(tmp_path):
  rec = sr.StopRecorder(tmp_path / 's.jsonl', lambda: 'Fairy Tale Model v1.1')
  stops = _drive(rec)
  assert len(stops) == 1 and rec.saved == 1
  s = stops[0]
  assert s['model'] == 'Fairy Tale Model v1.1' and s['kind'] == 'light' and abs(s['from_mph'] - 11.0 * sr.MPH) < 1
  assert 1.5 < s['coast_s'] < 2.5 and abs(s['dist_m'] - 11.0 ** 2 / 4.0) < 3  # braking distance
  assert s['rows'][-1][2] == 0.0 and s['rows'][0][2] > s['rows'][-2][2]  # distance left counts down to the stop
  assert sr.load(tmp_path / 's.jsonl')[0]['kind'] == 'light'
  m, a = sr.share(s)
  assert abs(m - 0.8) < 0.05 and abs(a - 0.2) < 0.05
  assert 'Fairy Tale' in sr.report(sr.load(tmp_path / 's.jsonl')) and 'stop 1' in sr.report(sr.load(tmp_path / 's.jsonl'), 1)


def test_stops_the_driver_stepped_in_on_are_saved_and_marked(tmp_path):
  stops = _drive(sr.StopRecorder(tmp_path / 'a.jsonl'), brake=True)
  assert len(stops) == 1 and stops[0]['driver'] == 'brake' and stops[0]['driver_t'] < 0  # when, before the stop
  assert _drive(sr.StopRecorder(tmp_path / 'b.jsonl'))[0]['driver'] is None  # clean
  assert _drive(sr.StopRecorder(tmp_path / 'c.jsonl'), off=True) == []  # openpilot off, no pedal: not its stop


def test_stops_for_a_lead_are_not_saved(tmp_path):
  assert _drive(sr.StopRecorder(tmp_path / 'b.jsonl'), lead_d=15.0) == []
  assert len(_drive(sr.StopRecorder(tmp_path / 'c.jsonl'), lead_d=80.0)) == 1  # far past the stop: not for it


def test_gas_before_the_coast_just_starts_the_coast_later_and_signs_are_told_apart(tmp_path):
  stops = _drive(sr.StopRecorder(tmp_path / 's.jsonl'), gas_until=7.0, sign=True)
  assert len(stops) == 1 and stops[0]['kind'] == 'sign' and stops[0]['coast_s'] < 1.2


def test_slow_creeps_are_not_stops(tmp_path):
  assert _drive(sr.StopRecorder(tmp_path / 's.jsonl'), v0=2.0) == []
