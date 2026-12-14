import json
import os
import time

from openpilot.selfdrive.blackbox import blackbox as bb
from openpilot.selfdrive.voice.intents import parse


def _s(t, **kw):
  s = {k: None for k in bb.COLS}
  s.update(t=t, mph=40.0, a=0.0, gas=0, brake=0, eng=1, lat=1, rate=0.0, press=0, alert='', alert_level='normal')
  s.update(kw)
  return s


def _drive(box, n_s, at=0.0, marked_at=None, **changes_at):
  """Samples at 20 Hz for n_s seconds; changes_at: {name: (from_t, value)}."""
  clips = []
  for i in range(int(n_s * bb.HZ)):
    t = at + i / bb.HZ
    kw = {k: v for k, (t0, v) in changes_at.items() if t >= t0}
    c = box.add(_s(t, **kw), marked=marked_at is not None and abs(t - marked_at) < 1e-6)
    if c is not None:
      clips.append(c)
  return clips


def test_a_brake_saves_ten_seconds_either_side(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path, context=lambda: {'model': 'Chronos'})
  clips = _drive(box, 40, brake=(20.0, 1))
  assert len(clips) == 1
  c = clips[0]
  assert [h for _, h in c['triggers']] == ['brake']
  ts = [r[0] for r in c['rows']]
  assert ts[0] <= -9.9 and 9.9 <= ts[-1] <= 10.1
  assert c['ctx'] == {'model': 'Chronos'} and c['cols'] == bb.COLS


def test_nothing_happening_saves_nothing(tmp_path):
  assert _drive(bb.BlackBox(out_dir=tmp_path), 60) == []


def test_a_mark_saves_a_clip(tmp_path):
  clips = _drive(bb.BlackBox(out_dir=tmp_path), 30, marked_at=12.0)
  assert len(clips) == 1 and clips[0]['triggers'] == [[0.0, 'mark']]


def test_triggers_close_together_make_one_longer_clip(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path)
  clips = _drive(box, 50, gas=(10.0, 1), lock_mph=(15.0, 45))
  assert len(clips) == 1
  hits = [h for _, h in clips[0]['triggers']]
  assert hits == ['gas', 'speed lock on']
  assert clips[0]['rows'][-1][0] >= 14.9  # 10 s after the second trigger


def test_a_clip_is_never_longer_than_max(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path)
  clips = []
  for i in range(int(120 * bb.HZ)):
    t = i / bb.HZ
    c = box.add(_s(t), marked=(i % (5 * bb.HZ) == 0 and t >= 10))  # a mark every 5 s
    if c is not None:
      clips.append(c)
  assert clips
  assert all(c['rows'][-1][0] <= bb.MAX_S + 0.1 for c in clips)


def _push(box, t0, secs, drv=2500, turn=5.0, mph=40.0):
  """A push on the wheel from t0 for secs: the triggers it set off."""
  hits, p = [], _s(t0 - 0.05, wheel=0.0, mph=mph)
  for i in range(int(secs * bb.HZ)):
    s = _s(t0 + i / bb.HZ, press=1, drv=drv, wheel=turn * i / max(1, secs * bb.HZ - 1), mph=mph)
    hits += box.triggers(p, s, False)
    p = s
  box.triggers(p, _s(t0 + secs, wheel=turn, mph=mph), False)  # let go
  return hits


def test_hands_resting_on_the_wheel_save_nothing(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path)
  assert _push(box, 0, 0.3, drv=800, turn=0.2) == []  # a brief light touch
  assert _push(box, 30, 3.0, drv=900, turn=0.5) == []  # holding lightly
  assert _push(box, 60, 3.0, drv=2500, turn=0.5) == []  # firm but not turning it


def test_a_firm_push_that_turns_the_wheel_counts_once(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path)
  assert _push(box, 0, 3.0) == ['wheel push']


def test_turning_corners_slowly_is_not_a_takeover(tmp_path):
  assert _push(bb.BlackBox(out_dir=tmp_path), 0, 3.0, turn=90.0, mph=12.0) == []


def test_the_same_kind_waits_out_its_cooldown(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path)
  assert _push(box, 0, 2.0) == ['wheel push']
  assert _push(box, 5, 2.0) == []  # too soon
  assert _push(box, 30, 2.0) == ['wheel push']


def test_what_counts(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path)
  assert box.triggers(_s(0), _s(0.05, eng=0), False) == ['disengaged']
  assert box.triggers(_s(30, a=-1.0), _s(30.05, a=-2.8), False) == ['hard brake']
  assert box.triggers(_s(60, rate=10), _s(60.05, rate=200), False) == ['wheel jerk']
  assert box.triggers(_s(90, mph=1.0), _s(90.05, mph=0.2), False) == ['stopped']
  assert box.triggers(_s(120), _s(120.05, alert='Take Control', alert_level='userPrompt'), False) == ['alert: Take Control']
  # not engaged: the driver's own driving isn't a takeover
  assert box.triggers(_s(200, eng=0, lat=0), _s(200.05, eng=0, lat=0, gas=1, brake=1, press=1), False) == []


def test_saved_by_day_and_old_days_deleted(tmp_path):
  now = time.time()
  old = time.strftime('%Y-%m-%d', time.localtime(now - 40 * 86400))
  (tmp_path / f'{old}.jsonl').write_text('{}\n')
  box = bb.BlackBox(out_dir=tmp_path, now_wall=lambda: now)
  clip = _drive(box, 30, brake=(12.0, 1))[0]
  box.save(clip)
  day = time.strftime('%Y-%m-%d', time.localtime(now))
  assert [c['triggers'] for c in bb.load(day, tmp_path)] == [clip['triggers']]
  assert not (tmp_path / f'{old}.jsonl').exists()
  assert 'brake' in bb.report(bb.load(day, tmp_path)) and 'clip 1' in bb.report(bb.load(day, tmp_path), 1)


def test_pack_round_trips_and_is_small(tmp_path):
  clip = _drive(bb.BlackBox(out_dir=tmp_path), 70, brake=(12.0, 1), gas=(19.0, 1))[0]
  data = bb.pack(clip)
  assert bb.unpack(data) == json.loads(json.dumps(clip))
  assert len(data) < 250 * 1024  # fits the message queue easily


def test_mark_and_status_files(tmp_path):
  m = tmp_path / 'mark'
  bb.mark(m)
  assert abs(float(m.read_text()) - time.time()) < 5
  st = tmp_path / 'status.json'
  bb.write_status(True, 123.0, st)
  d = json.loads(st.read_text())
  assert d == {'pid': os.getpid(), 'saving': True, 'marked_until': 123.0}


def _clip(local='2026-12-14 07:15:02'):
  return {'local': local, 'triggers': [[0.0, 'mark']], 'rows': []}


def test_clips_wait_in_the_outbox_until_drive_takes_them(tmp_path):
  calls = []
  online = [False]

  def rclone(cmd, **kw):  # a fake rclone move: with internet, the outbox goes up
    calls.append(cmd)
    if online[0]:
      for f in list(tmp_path.glob('*/*.json')):
        f.unlink()

  sync = bb.DriveSync(outbox=tmp_path, enabled=lambda: True, run=rclone)
  assert sync.add(_clip()) and sync.add(_clip('2026-12-14 07:20:10'))
  assert sorted(p.name for p in tmp_path.glob('2026-12-14/*.json')) == ['07-15-02.json', '07-20-10.json']
  assert not sync.send() and sync.waiting() == 2  # no internet: kept for later
  online[0] = True
  assert sync.send() and sync.waiting() == 0
  cmd = calls[-1]
  assert cmd[1] == 'move' and cmd[3] == 'gdrive:Comma-Blackbox'
  n = len(calls)
  assert sync.send() and len(calls) == n  # nothing waiting: rclone isn't run


def test_nothing_goes_to_drive_with_google_drive_off(tmp_path):
  sync = bb.DriveSync(outbox=tmp_path, enabled=lambda: False, run=lambda *a, **k: None)
  assert not sync.add(_clip()) and sync.waiting() == 0


def test_hey_comma_mark_that():
  assert parse(['mark', 'that']).name == 'mark'
  assert parse(['mark']).name == 'mark'


# ---------------------------------------------------------------- the five additions (Dec 14)

def _approach(box, stop_short_m, t0=0.0):
  """Drives up to a stop the model plans 40 m ahead, at 25 mph slowing evenly; the car stops stop_short_m before the
  model's point (negative: past it). Returns the clips."""
  clips, x, v = [], 0.0, 11.2
  end = 40.0 - stop_short_m
  dec = v * v / (2.0 * end)
  t = t0
  for _ in range(int(30 * bb.HZ)):
    t += 1.0 / bb.HZ
    v = max(0.0, v - dec / bb.HZ)
    x += v / bb.HZ
    c = box.add(_s(t, mph=v * bb.MPH, stop_x=max(0.0, 40.0 - x) if v > 0.2 else None))
    clips += [c] if c else []
  for _ in range(int(15 * bb.HZ)):
    t += 1.0 / bb.HZ
    c = box.add(_s(t, mph=0.0))
    clips += [c] if c else []
  return clips


def test_stopping_past_the_models_stop_point_saves_a_clip(tmp_path):
  clips = _approach(bb.BlackBox(out_dir=tmp_path), stop_short_m=-5.0)
  hits = [h for c in clips for _, h in c['triggers']]
  assert any(h.startswith('past stop point (') for h in hits), hits


def test_stopping_before_the_models_stop_point_is_fine(tmp_path):
  clips = _approach(bb.BlackBox(out_dir=tmp_path), stop_short_m=2.0)
  assert not any(h.startswith('past stop point') for c in clips for _, h in c['triggers'])


def test_a_stop_that_goes_away_green_light_is_not_a_miss(tmp_path):
  # the planned stop stays 12 m ahead and never comes closer (the light is green, the model unsure)
  clips = _drive(bb.BlackBox(out_dir=tmp_path), 30, stop_x=(5.0, 12.0), mph=(0.0, 25.0))
  # a stop planned 10 m ahead, then the light turns green and the plan goes away: driving on isn't a miss
  box = bb.BlackBox(out_dir=tmp_path)
  for i in range(30 * bb.HZ):
    t = i / bb.HZ
    c = box.add(_s(t, mph=20.0, stop_x=10.0 - 8.9 * (t - 5.0) if 5.0 <= t < 5.5 else None))
    clips += [c] if c else []
  assert not any(h.startswith('past stop point') for c in clips for _, h in c['triggers'])


def test_a_wheel_on_the_lane_line_without_signal_saves_a_clip(tmp_path):
  clips = _drive(bb.BlackBox(out_dir=tmp_path), 40, lane_l=(0.0, 0.4), lane_r=(10.0, -0.05))
  hits = [h for c in clips for _, h in c['triggers']]
  assert hits.count('on lane line (R)') == 1  # once while it stays on the line


def test_on_the_line_with_the_turn_signal_is_a_lane_change(tmp_path):
  clips = _drive(bb.BlackBox(out_dir=tmp_path), 40, lane_r=(10.0, -0.05), blink=(9.0, 'R'))
  assert clips == []


def test_steering_at_its_limit_for_a_second_saves_a_clip(tmp_path):
  short = _drive(bb.BlackBox(out_dir=tmp_path), 40, sat=(10.0, 1), **{'mph': (0.0, 40.0)})
  assert [h for c in short for _, h in c['triggers']] == ['steering at limit']
  flicker = bb.BlackBox(out_dir=tmp_path)
  clips = []
  for i in range(40 * bb.HZ):
    c = flicker.add(_s(i / bb.HZ, sat=int(i % 10 < 5)))  # half a second on, half off
    clips += [c] if c else []
  assert clips == []


def test_photos_at_the_first_trigger_and_each_takeover(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path, now_wall=lambda: 1765700000.0)
  taken = []
  box.photo = taken.append
  clips = _drive(box, 50, lock_mph=(10.0, 45), gas=(14.0, 1), brake=(17.0, 1))
  assert len(clips) == 1
  names = [n for _, n in clips[0]['photos']]
  assert len(names) == 3 and names[0].endswith('_1.jpg') and names[2].endswith('_3.jpg')
  assert taken == [time.strftime('%Y-%m-%d', time.localtime(1765700000.0)) + '/' + n for n in names]


def test_a_photo_that_fails_never_stops_the_clip(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path)
  box.photo = lambda rel: 1 / 0
  assert len(_drive(box, 40, brake=(20.0, 1))) == 1


def _slot(dist_m, lat_m, move, kind=0, status=1):
  d = bytearray(64)
  dr = int(dist_m / 0.053) | status << 12
  d[6], d[7] = dr & 0xFF, dr >> 8
  la = int(round(lat_m / 0.01)) + 0x6000
  d[8], d[9] = la & 0xFF, la >> 8
  d[29], d[35] = move, kind
  return bytes(d)


def test_radar_nearest_object_ahead_and_raw_slots():
  r = bb.Radar()
  r.feed([(0x062, 1, _slot(40.0, 0.3, 2)), (0x064, 1, _slot(12.0, 6.0, 0)), (0x066, 1, _slot(25.0, -0.8, 0, kind=3)),
          (0x068, 1, bytes(64)), (0x066, 0, _slot(5.0, 0.0, 1)), (0x123, 1, _slot(5.0, 0.0, 1))], t=100.0)
  f = r.fields(100.1)
  assert f['obj_n'] == 3 and f['obj_move'] == 0 and f['obj_kind'] == 3  # the one 25 m ahead in our lane, stopped
  assert abs(f['obj_d'] - 25.0) < 0.1 and abs(f['obj_lat'] + 0.8) < 0.02
  assert [a for a, _ in r.raw(100.1)] == [0x062, 0x064, 0x066] and len(r.raw(100.1)[0][1]) == 128
  assert r.fields(101.0)['obj_n'] == 0 and r.raw(101.0) == []  # old: gone


def test_radar_slots_go_into_the_clip(tmp_path):
  box = bb.BlackBox(out_dir=tmp_path)
  box.radar_raw = lambda: [[0x062, '00' * 64]]
  c = _drive(box, 40, brake=(20.0, 1))[0]
  assert len(c['radar']) >= 4 * bb.RADAR_RAW_HZ and c['radar'][0][1] == [[0x062, '00' * 64]]


def test_yolo_fields():
  y = bb.Yolo()
  assert y.fields(0.0) == {'yolo_stop': None, 'people': None}  # stopsignd isn't running
  y.feed(bytes((1, 1, 87, 30, 1)), 10.0)
  assert y.fields(10.5) == {'yolo_stop': 87, 'people': 1}
  y.feed(bytes((1, 0, 0, 0, 2)), 11.0)
  assert y.fields(11.2) == {'yolo_stop': 0, 'people': 2}
  assert y.fields(13.0) == {'yolo_stop': None, 'people': None}


def test_lane_gaps_from_the_model():
  import types
  ln = lambda y: types.SimpleNamespace(y=[y])
  md = types.SimpleNamespace(laneLines=[ln(-5.5), ln(-1.7), ln(1.0), ln(5.0)], laneLineProbs=[0.2, 0.9, 0.8, 0.1])
  g = bb.lane_gaps(md)
  assert g == {'lane_l': round(1.7 - bb.HALF_WIDTH, 2), 'lane_r': round(1.0 - bb.HALF_WIDTH, 2)}
  md.laneLineProbs = [0.2, 0.3, 0.8, 0.1]
  assert bb.lane_gaps(md)['lane_l'] is None


def test_photos_go_to_the_comma_and_drive(tmp_path):
  class _D:
    outbox = tmp_path / 'outbox'
    wake = __import__('threading').Event()
    enabled = staticmethod(lambda: True)
  p = bb.Photos(_D(), photo_dir=tmp_path / 'photos')
  p.save('2026-12-14/10-00-00_1.jpg', b'jpg')
  assert (tmp_path / 'photos/2026-12-14/10-00-00_1.jpg').read_bytes() == b'jpg'
  assert (tmp_path / 'outbox/2026-12-14/10-00-00_1.jpg').exists() and _D.wake.is_set()
  assert bb.DriveSync(outbox=tmp_path / 'outbox', enabled=lambda: True).waiting() == 1