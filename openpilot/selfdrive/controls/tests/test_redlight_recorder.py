import json

from openpilot.selfdrive.controls.lib import redlight_recorder as rr

DT = 1.0 / rr.SAMPLE_HZ


def _drive(rec, phases, red=lambda t, v: False, lead=None, engaged=False, t0=0.0):
  """Feed the recorder: phases of (seconds, acceleration, gas, brake). Returns the events saved."""
  t, v, out = t0, 11.0, []
  for secs, a, gas, brake in phases:
    for _ in range(int(secs * rr.SAMPLE_HZ)):
      v = max(0.0, v + a * DT)
      acc = a if v > 0 or a > 0 else 0.0
      s = rr.Sample(t=t, v=v, a=acc, model_a=acc, sent_a=acc, stop_x=None, min_v=None, min_x=None,
                    lead_d=lead, red=red(t, v), engaged=engaged and not gas and not brake, gas=gas, brake=brake)
      ev = rec.add(s)
      if ev is not None:
        out.append(ev)
      t += DT
  return out


# cruise at 25 mph on the gas, lift off, brake to a stop, wait, go on the green
DRIVER_STOP = [(5, 0.0, True, False), (1, -0.3, False, False), (8, -1.4, False, True), (12, 0.0, False, True),
               (10, 1.5, True, False)]
OP_STOP = [(5, 0.0, False, False), (1, -0.3, False, False), (8, -1.4, False, False), (12, 0.0, False, False),
           (10, 1.5, False, False)]


def _rec(tmp_path, ctx=None):
  return rr.RedLightRecorder(tmp_path, context=lambda: ctx or {'model': 'test', 'gps': [37.76, -122.39]})


def test_the_drivers_stop_at_a_red_light_is_saved(tmp_path):
  rec = _rec(tmp_path)
  evs = _drive(rec, DRIVER_STOP, red=lambda t, v: 6 < t < 25)
  assert len(evs) == 1
  e = evs[0]
  assert e['kind'] == 'stop' and e['driver'] == 'driver' and e['red_seen'] and not e['lead_close']
  assert 24 < e['from_mph'] < 25.5 and e['moved_off'] and 11 < e['stopped_s'] < 13
  assert e['gps'] == [37.76, -122.39] and e['model'] == 'test'
  rows = [dict(zip(e['cols'], r, strict=True)) for r in e['rows']]
  assert rows[0]['gas'] == 1 and rows[0]['v'] > 10  # starts in the cruise, on the gas
  stop = next(r for r in rows if r['odo'] >= 0)
  assert stop['v'] < rr.STANDSTILL_V  # distance 0 at the stop, negative before it
  assert rows[-1]['v'] > 5 and rows[-1]['odo'] > 0  # and the move-off after it
  assert e['red_first_m'] < -30  # the red was seen well before the stop
  assert 10 <= sum(r['v'] < rr.STANDSTILL_V for r in rows) <= 15  # ~12 s stopped: one sample a second
  saved = rr.load(tmp_path)
  assert len(saved) == 1 and saved[0]['kind'] == 'stop'


def test_openpilots_own_stop_is_told_apart(tmp_path):
  evs = _drive(_rec(tmp_path), OP_STOP, red=lambda t, v: 6 < t < 25, engaged=True)
  assert len(evs) == 1 and evs[0]['driver'] == 'openpilot'


def test_stop_and_go_behind_a_car_isnt_kept_unless_the_red_was_seen(tmp_path):
  assert _drive(_rec(tmp_path), DRIVER_STOP, lead=8.0) == []
  evs = _drive(_rec(tmp_path), DRIVER_STOP, lead=8.0, red=lambda t, v: 6 < t < 25)
  assert len(evs) == 1 and evs[0]['lead_close']


def test_a_stop_with_no_car_ahead_is_kept_even_without_the_red(tmp_path):
  evs = _drive(_rec(tmp_path), DRIVER_STOP)  # a red the detector missed, or a stop line
  assert len(evs) == 1 and not evs[0]['red_seen']


def test_a_slowdown_that_never_stopped(tmp_path):
  # red seen, the driver slows from 25 to ~10 mph, the light goes green, back up to speed
  phases = [(5, 0.0, True, False), (6, -1.2, False, True), (8, 1.2, True, False), (10, 0.0, True, False)]
  evs = _drive(_rec(tmp_path), phases, red=lambda t, v: 5 < t < 9)
  assert len(evs) == 1 and evs[0]['kind'] == 'slowdown' and evs[0]['min_mph'] < 12


def test_a_red_the_car_drove_through_is_kept_for_the_detector(tmp_path):
  evs = _drive(_rec(tmp_path), [(25, 0.0, True, False)], red=lambda t, v: 5 < t < 8)
  assert len(evs) == 1 and evs[0]['kind'] == 'no_slowdown'


def test_creeps_are_not_stops(tmp_path):
  rec = _rec(tmp_path)
  _drive(rec, [(20, -2.0, False, True)])  # stop from 25 mph first
  evs = _drive(rec, [(1, 1.0, True, False), (2, -0.5, False, True), (12, 0.0, False, True), (10, 1.0, True, False)],
               t0=100.0)
  assert all(e['from_mph'] > rr.MIN_FROM_V * rr.MPH for e in evs)


def test_parked_is_saved_after_a_while(tmp_path):
  evs = _drive(_rec(tmp_path), [(5, 0.0, True, False), (8, -1.4, False, True), (rr.STOPPED_MAX_S + 5, 0.0, False, True)])
  assert len(evs) == 1 and not evs[0]['moved_off']


def test_the_drivers_curve_from_their_stops(tmp_path):
  rec = _rec(tmp_path)
  for k in range(4):
    _drive(rec, DRIVER_STOP, red=lambda t, v: True, t0=k * 100.0)
  evs = rr.load(tmp_path)
  assert len(rr.driver_stops(evs)) == 4
  c = rr.curve_from(evs)
  assert c is not None and c.stops == 4
  assert abs(float(c.a[len(c.a) // 2]) + 1.4) < 0.2  # the driver's braking (-1.4 m/s2)
  assert c.d[-1] > c.d[1]  # further out the faster
  text = rr.curve_report(evs)
  assert '_RED_V = [' in text and 'a_coast=' in text


def test_the_report_reads_the_files(tmp_path):
  rec = _rec(tmp_path)
  _drive(rec, DRIVER_STOP, red=lambda t, v: 6 < t < 25)
  evs = rr.load(tmp_path)
  assert 'stop' in rr.report(evs) and 'driver' in rr.report(evs)
  assert 'mph' in rr.report(evs, 1)
  json.dumps(evs)  # plain JSON all the way


def test_the_detectors_message():
  assert rr.parse_red(bytes((rr.YOLO_VERSION, 0, 0, 0, 1, 70)))
  assert not rr.parse_red(bytes((rr.YOLO_VERSION, 0, 0, 0, 0, 0)))
  assert not rr.parse_red(bytes((rr.YOLO_VERSION, 1, 50, 10)))  # an old 4-byte message


def _stops(rec, n, phases=None, t0=0.0):
  for k in range(n):
    _drive(rec, phases or DRIVER_STOP, red=lambda t, v: True, t0=t0 + k * 100.0)


def test_the_comma_learns_the_drivers_curve_after_enough_stops(tmp_path):
  rec = _rec(tmp_path)
  _stops(rec, rr.TRAIN_MIN - 1)
  assert not (tmp_path / rr.CURVE_FILE).exists()  # not yet
  _stops(rec, 1, t0=1000.0)
  data = json.loads((tmp_path / rr.CURVE_FILE).read_text())
  assert data['stops'] == rr.TRAIN_MIN and rr.curve_problem(data) is None
  c = rr.load_driver_curve(tmp_path / rr.CURVE_FILE)
  assert c is not None and abs(float(c.a[len(c.a) // 2]) + 1.4) < 0.2  # the driver's -1.4 m/s2
  assert not list(tmp_path.glob('*.tmp'))


def test_openpilots_stops_and_slow_stops_dont_teach_it(tmp_path):
  rec = _rec(tmp_path)
  for k in range(rr.TRAIN_MIN + 2):
    _drive(rec, OP_STOP, red=lambda t, v: True, engaged=True, t0=k * 100.0)
  assert not (tmp_path / rr.CURVE_FILE).exists()  # openpilot's own stops: nothing of the driver's
  slow = [(5, 0.0, True, False), (1, -0.3, False, False), (8, -1.4, False, True), (12, 0.0, False, True),
          (10, 1.5, True, False)]
  rec2 = _rec(tmp_path / 'slow')
  for k in range(rr.TRAIN_MIN + 2):  # from ~15 mph only
    _drive(rec2, [(2, -1.0, False, True)] + slow, red=lambda t, v: True, t0=k * 100.0)
  assert rr.train(tmp_path / 'slow') is None and not (tmp_path / 'slow' / rr.CURVE_FILE).exists()


def test_a_bad_curve_is_never_used(tmp_path):
  good = {'v': [0, 2, 4, 6, 8, 10], 'd': [0, 1, 4, 9, 16, 25], 'a': [-1, -1.5, -1.5, -1.2, -1, -0.8], 'a_coast': -0.3,
          'stops': 8}
  assert rr.curve_problem(good) is None
  for bad in ({**good, 'a': [-1, -3.5, -1.5, -1.2, -1, -0.8]},  # firmer than TRAIN_MAX_BRAKE
              {**good, 'a': [-1, -1.5, -1.5, -0.1, -1, -0.8]},  # hardly braking
              {**good, 'stops': 3},
              {**good, 'v': [0, 1, 2, 3, 4, 5]},  # never fast
              {**good, 'd': [0, 1, 4, 3, 16, 25]},  # not one curve
              {**good, 'a_coast': 0.5},
              {**good, 'v': 'x'}, {}):
    assert rr.curve_problem(bad) is not None, bad
    (tmp_path / 'c.json').write_text(json.dumps(bad))
    assert rr.load_driver_curve(tmp_path / 'c.json') is None
  assert rr.load_driver_curve(tmp_path / 'missing.json') is None


def test_the_watch_reads_the_file_again_when_it_changes(tmp_path):
  import os
  now = [0.0]
  path = tmp_path / rr.CURVE_FILE
  watch = rr.DriverCurveWatch(path, clock=lambda: now[0])
  assert watch.get() is None
  good = {'v': [0, 2, 4, 6, 8, 10], 'd': [0, 1, 4, 9, 16, 25], 'a': [-1, -1.5, -1.5, -1.2, -1, -0.8], 'a_coast': -0.3,
          'stops': 8}
  path.write_text(json.dumps(good))
  assert watch.get() is None  # not looked at again yet
  now[0] += rr.CURVE_RELOAD_S
  assert watch.get().stops == 8
  path.write_text(json.dumps({**good, 'stops': 9}))
  os.utime(path, ns=(1, 2 * 10**18))
  now[0] += rr.CURVE_RELOAD_S
  assert watch.get().stops == 9
  path.unlink()
  now[0] += rr.CURVE_RELOAD_S
  assert watch.get() is None  # deleted: back to the built-in curve


def test_the_learner_switch_off_learns_nothing_but_records(tmp_path):
  rec = rr.RedLightRecorder(tmp_path, context=lambda: {'model': 'test'}, learn=lambda: False)
  _stops(rec, rr.TRAIN_MIN + 1)
  assert len(rr.driver_stops(rr.load(tmp_path))) == rr.TRAIN_MIN + 1  # still recorded
  assert not (tmp_path / rr.CURVE_FILE).exists()
  assert rr.train(tmp_path) is not None  # switched on: learns from what was recorded
