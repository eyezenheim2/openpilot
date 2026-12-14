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
