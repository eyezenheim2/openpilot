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
