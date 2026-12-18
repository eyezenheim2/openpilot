import json
import time
import types

import pytest

from openpilot.selfdrive.dashcam import dashcam, smalld
from openpilot.selfdrive.dashcam.test_small import _seg

T0 = time.mktime((2026, 12, 4, 8, 39, 39, 0, 0, -1))  # a made-up drive start, local time


@pytest.fixture(autouse=True)
def _same_boot(monkeypatch, tmp_path):
  monkeypatch.setattr(dashcam, 'boot_id', lambda: 'abcd1234')
  monkeypatch.setattr(dashcam, 'LOCK_PATH', str(tmp_path / 'lock'))
  monkeypatch.setattr(dashcam, 'GOPRO', tmp_path / 'gopro.json')


def _record(root, role, minutes, start_mono=1000.0, stale_wall=1791790000.0, real=True):
  """A drive's working files, as the recorder leaves them (2 s each here, standing in for a minute)."""
  out = []
  for i in range(minutes):
    p = dashcam.work_path(root, role, start_mono + 60 * i, stale_wall + 60 * i)
    if real:
      _seg(p)
    else:
      p.write_bytes(b'x')
    out.append(p)
  return out


def test_minutes_are_named_for_when_they_really_started_once_the_time_is_known(tmp_path):
  _record(tmp_path, 'left', 2)
  offset = T0 - 1000.0  # the real time came (GPS or internet): wall = monotonic + offset
  later = time.time() + 100  # noqa: TID251  (file times are wall clock)
  assert dashcam.convert(tmp_path, None, now=later) == []  # time not known yet: they wait
  made = dashcam.convert(tmp_path, offset, now=later, small_copies=True)
  assert [p.name for p in made] == ['2026-12-04_08-39-39_left.mp4', '2026-12-04_08-40-39_left.mp4']
  assert sorted(p.name for p in (tmp_path / 'HD' / 'Left').iterdir()) == ['2026-12-04_08-39-39_left.mp4',
                                                                          '2026-12-04_08-40-39_left.mp4']
  assert (tmp_path / 'LowRes' / 'Left' / '2026-12-04_08-39-39_left.mp4').exists()


def test_hd_is_the_cameras_own_jpegs_in_an_mp4(tmp_path):
  import av
  src = _seg(tmp_path / 'a.avi')
  dashcam.hd_mp4(src, tmp_path / 'a.mp4')
  with av.open(str(tmp_path / 'a.mp4')) as c:
    s = c.streams.video[0]
    assert s.codec_context.name == 'mjpeg' and len(list(c.decode(s))) == 60


def test_the_minute_being_recorded_waits(tmp_path):
  works = _record(tmp_path, 'front', 2, real=False)
  enc = []
  now = time.time() + 1  # noqa: TID251  (file times are wall clock)
  made = dashcam.convert(tmp_path, T0 - 1000.0, now=now, encode=lambda s, o, **k: enc.append(o) or False, small_copies=True)
  assert made == [] and enc == []  # written a moment ago: still being recorded
  assert all(w.exists() for w in works)


def test_without_the_time_minutes_wait_and_a_later_boot_names_them_with_the_time_their_boot_learnt(tmp_path, monkeypatch):
  monkeypatch.setattr(dashcam, 'BOOT_CLOCKS', tmp_path / 'boot_clocks.json')
  p = tmp_path / 'HD' / 'Front' / f".rec_front_ffff0000_5000_{int(T0)}.avi"
  p.parent.mkdir(parents=True)
  assert dashcam.minute_start(p, None, False) == T0  # another boot that never learnt the time: its own clock
  monkeypatch.setattr(dashcam, 'boot_id', lambda: 'abcd1234')
  q = p.with_name(f".rec_front_abcd1234_5000_{int(T0)}.avi")
  assert dashcam.minute_start(q, None, False) is None and dashcam.minute_start(q, None, True) is None  # not even at park
  dashcam.write_clock(T0 + 5000.0, path=str(tmp_path / 'clock'), boots=tmp_path / 'boot_clocks.json')  # learnt it later
  monkeypatch.setattr(dashcam, 'boot_id', lambda: 'ffff9999')  # ... and then a reboot
  assert dashcam.minute_start(q, None, True) == T0 + 5005.0  # named with the time that boot learnt


def test_five_minutes_make_an_upload_video_and_a_gap_or_the_end_closes_one_early(tmp_path):
  names = [f"{dashcam.stamp(T0 + 60 * i)}_front.mp4" for i in range(7)]
  names += [f"{dashcam.stamp(T0 + 3600)}_front.mp4"]  # an hour later
  assert [len(g) for g in dashcam.groups(names, recording=True, now=T0 + 3700)] == [5, 2]  # the last one waits
  assert [len(g) for g in dashcam.groups(names, recording=False, now=T0 + 3700)] == [5, 2, 1]
  # still recording, the newest minute long ago (the LowRes lagging behind): it still waits for its five
  late = [f"{dashcam.stamp(T0 + 60 * i)}_front.mp4" for i in range(6)]
  assert [len(g) for g in dashcam.groups(late, recording=True, now=T0 + 7200)] == [5]


def test_upload_videos_join_lowres_minutes_and_go_up_once(tmp_path):
  import av
  _record(tmp_path, 'right', 6)
  dashcam.convert(tmp_path, T0 - 1000.0, final=True, small_copies=True)
  made = dashcam.join_ready(tmp_path, final=True)
  assert [p.name for p in made] == ['2026-12-04_08-39-39_right_5minute.mp4', '2026-12-04_08-44-39_right_5minute.mp4']
  with av.open(str(made[0])) as c:
    assert len(list(c.decode(c.streams.video[0]))) == 5 * 30  # five minutes (2 s each here) at 15 fps
  assert dashcam.join_ready(tmp_path, final=True) == []  # each minute joined once
  assert dashcam.upload_waiting(tmp_path, run=lambda cmd: 0) is None  # the cameras' videos aren't sent: only qcamera
  assert sorted(p.name for p in (tmp_path / 'Upload' / 'Passenger').glob('*.mp4')) == [p.name for p in made]


def test_no_internet_nothing_marked(tmp_path):
  d = tmp_path / 'qcamera'
  d.mkdir(parents=True)
  (d / '2026-12-04_08-39-39_qcamera_5minute.mp4').write_bytes(b'v')
  assert dashcam.upload_waiting(tmp_path, run=lambda cmd: 1) == 0
  assert len(dashcam.waiting_uploads(tmp_path)) == 1


def test_trim_deletes_the_oldest_minutes_first(tmp_path):
  for top, cam in (('HD', 'Front'), ('LowRes', 'Front'), ('Upload', 'Front')):
    (tmp_path / top / cam).mkdir(parents=True)
  for i in range(3):
    s = dashcam.stamp(T0 + 60 * i)
    (tmp_path / 'HD' / 'Front' / f"{s}_front.mp4").write_bytes(b'x')
    (tmp_path / 'LowRes' / 'Front' / f"{s}_front.mp4").write_bytes(b'x')
  (tmp_path / 'HD' / 'Front' / '.rec_front_abcd1234_1_1.avi').write_bytes(b'x')  # being recorded: never
  left = [4]
  gone = dashcam.trim(tmp_path, True, is_full=lambda: left.__setitem__(0, left[0] - 1) or left[0] >= 0)
  assert [p.parent.parent.name + '/' + p.name for p in gone] == [
    f"HD/{dashcam.stamp(T0)}_front.mp4", f"LowRes/{dashcam.stamp(T0)}_front.mp4",
    f"HD/{dashcam.stamp(T0 + 60)}_front.mp4", f"LowRes/{dashcam.stamp(T0 + 60)}_front.mp4"]


def test_the_old_layout_is_removed(tmp_path, monkeypatch):
  old = tmp_path / 'blindspot'
  (old / 'rec_00000001--20261204_074032').mkdir(parents=True)
  monkeypatch.setattr(dashcam, 'OLD_DIRS', (old,))
  monkeypatch.setattr(dashcam.storage, 'MOUNT_POINT', tmp_path / 'card')
  assert dashcam.remove_old_layout(card_mounted=False) == [old] and not old.exists()


def test_clock_from_smalld_for_this_boot_only(tmp_path):
  p = str(tmp_path / 'clock.json')
  flag = tmp_path / 'synced'
  assert dashcam.clock_offset(p, flag) is None
  dashcam.write_clock(123.0, p)
  assert dashcam.clock_offset(p, flag) == 123.0
  with open(p, 'w') as f:
    json.dump({'boot': 'ffff0000', 'offset': 5.0}, f)
  assert dashcam.clock_offset(p, flag) is None  # from before a reboot
  flag.touch()
  assert dashcam.clock_offset(p, flag) is not None  # systemd synchronized the clock


class _SM(dict):
  def __init__(self, temp=50.0):
    super().__init__(deviceState=types.SimpleNamespace(maxTempC=temp))
    self.seen = {'deviceState': True}


def test_smalld_does_each_place_and_one_failing_doesnt_stop_the_other(tmp_path, monkeypatch):
  monkeypatch.setattr(smalld.small, 'enabled', lambda: True)
  monkeypatch.setattr(smalld, 'online', lambda sm: True)
  monkeypatch.setattr(smalld.upload, 'configured', lambda: True)
  monkeypatch.setattr(dashcam, 'trim', lambda root, on_card: [])
  card, internal = tmp_path / 'card', tmp_path / 'internal'
  card.mkdir()
  internal.mkdir()
  monkeypatch.setattr(dashcam, 'INTERNAL_ROOT', internal)
  calls = []

  def process(root, offset, final, online, hot, configured, driving=False):
    calls.append((root.name, online, hot))
    if root == card:
      raise OSError("the card dropped out")
    return 2, 1
  assert smalld.run_once(_SM(85.0), [card, internal], offset=0.0, process=process) == (2, 1)
  assert calls == [('card', True, True), ('internal', True, True)]


def _frames(path):
  import av
  with av.open(str(path)) as c:
    assert c.format.name.startswith('mov')
    st = c.streams.video[0]
    pts = [p.pts for p in c.demux(st) if p.pts is not None]
    assert min(pts) * st.time_base < 0.2 and len(set(pts)) == len(pts)  # starts at the start, no overlapping minutes
    return len(pts)


def _qseg(realdata, route, n, mtime, data=None):
  d = realdata / f"{route}--{n}"
  d.mkdir(parents=True, exist_ok=True)
  q = d / 'qcamera.ts'
  if data is None:
    from openpilot.selfdrive.dashcam.test_qcam_overlay import _qcam
    _qcam(q, frames=10, w=64, h=48)  # a real MPEG-TS video, like openpilot's
  else:
    q.write_bytes(data)
  import os
  os.utime(q, (mtime, mtime))
  return q


def test_qcamera_five_minutes_joined_uploaded_and_kept(tmp_path):
  realdata, root = tmp_path / 'realdata', tmp_path / 'card'
  (root / 'qcamera').mkdir(parents=True)
  (root / 'qcamera' / '.since').write_text(f"{T0 - 10}\n")
  _qseg(realdata, '00000001--aaaa', 9, T0 - 3600)  # a drive from before it was turned on: not sent
  for n in range(7):
    _qseg(realdata, '0000008f--9a85', n, T0 + 60 * (n + 1))  # minute n written to its end
  now = T0 + 60 * 7 + 5  # minute 6 still being written
  made = dashcam.qcam_join(root, realdata, now=now, overlay=False)
  assert [p.name for p in made] == ["GH014301.MP4"]  # drive 0x8f = 143, part 1
  assert _frames(made[0]) == 50  # the five minutes one after another, in an .mp4 (Google Drive plays it)
  assert dashcam.qcam_join(root, realdata, now=now, overlay=False) == []  # each minute once; 5 waits for its group
  later = dashcam.qcam_join(root, realdata, now=now + 600, overlay=False)  # the drive ended: the shorter last one
  assert [_frames(p) for p in later] == [20] and later[0].name == "GH014302.MP4"
  sent = []
  assert dashcam.upload_waiting(root, run=lambda cmd: sent.append(cmd[3]) or 0) == 2
  assert sent[0] == "gdrive:Comma-Dashcam/qcamera/GH014301.MP4"
  assert len(list((root / 'qcamera').glob('GH*.MP4'))) == 2  # kept on the card
  assert dashcam.upload_waiting(root, run=lambda cmd: 0) is None  # and each sent once
  assert (realdata / '0000008f--9a85--0' / 'qcamera.ts').exists()  # openpilot's own untouched


def test_qcamera_waits_for_the_real_time_after_a_reboot(tmp_path):
  realdata, root = tmp_path / 'realdata', tmp_path / 'card'
  for n in range(5):
    _qseg(realdata, '000000a2--aa6c', n, T0 + 60 * (n + 1))
  assert dashcam.qcam_join(root, realdata, now=T0 + 900, overlay=False, clock_known=False) == []
  assert not (root / 'qcamera' / '.since').exists()  # not marked with a stale clock


def test_old_data_folder_moved_over(tmp_path):
  old, new = tmp_path / 'blindspot', tmp_path / 'dashcam'
  (old / 'pylib' / 'av').mkdir(parents=True)
  (old / 'restart_pending').touch()
  (new / 'pylib').mkdir(parents=True)  # already made by a newer install: kept
  (new / 'pylib' / 'newer').touch()
  assert dashcam.storage.move_old_data(old, new)
  assert not old.exists()
  assert (new / 'restart_pending').exists()
  assert (new / 'pylib' / 'newer').exists() and not (new / 'pylib' / 'av').exists()
  assert not dashcam.storage.move_old_data(old, new)  # nothing left to move


def test_old_mount_folder_removed_only_when_empty(tmp_path, monkeypatch):
  monkeypatch.setattr(dashcam.storage, 'is_mounted', lambda p=None: False)
  empty, full = tmp_path / 'empty', tmp_path / 'full'
  empty.mkdir()
  (full / 'HD').mkdir(parents=True)
  dashcam.storage.drop_old_mount(empty)
  dashcam.storage.drop_old_mount(full)
  assert not empty.exists() and (full / 'HD').exists()


def test_old_qcamera_ts_made_into_mp4_and_sent_again(tmp_path):
  from openpilot.selfdrive.dashcam.test_qcam_overlay import _qcam
  root = tmp_path / 'card'
  (root / 'qcamera').mkdir(parents=True)
  old = _qcam(root / 'qcamera' / '2026-01-02_03-04-05_qcamera_5minute.ts', frames=10, w=64, h=48)
  (root / 'qcamera' / '.uploaded').write_text(old.name + '\n')  # the .ts went up already, but Drive can't play it
  made = dashcam.qcam_ts_to_mp4(root)
  assert [p.name for p in made] == ['2026-01-02_03-04-05_qcamera_5minute.mp4'] and _frames(made[0]) == 10
  assert not old.exists()
  assert dashcam.waiting_uploads(root) == made


def _fake_join(made):
  def join(parts, out):
    out.write_bytes(b'v')
    made.append([q.parent.name for q in parts])
  return join


def test_qcamera_newest_drive_first_one_a_pass(tmp_path, monkeypatch):
  realdata, root = tmp_path / 'realdata', tmp_path / 'card'
  (root / 'qcamera').mkdir(parents=True)
  (root / 'qcamera' / '.since').write_text(f"{T0 - 10}\n")
  for n in range(5):
    _qseg(realdata, '000000a0--old', n, T0 + 60 * (n + 1), data=b'x')  # a backlog drive
    _qseg(realdata, '000000b0--new', n, T0 + 7200 + 60 * (n + 1), data=b'x')  # the drive just made
  joined = []
  monkeypatch.setattr(dashcam, 'join_mp4', _fake_join(joined))
  now = T0 + 7200 + 600
  assert len(dashcam.qcam_join(root, realdata, now=now, overlay=False)) == 1  # one a pass while driving
  assert joined[0][0] == '000000b0--new--0'  # the newest first
  dashcam.qcam_join(root, realdata, now=now, overlay=False)
  assert joined[1][0] == '000000a0--old--0'


def test_qcamera_a_restart_mid_drive_is_joined_across_routes(tmp_path, monkeypatch):
  realdata, root = tmp_path / 'realdata', tmp_path / 'card'
  (root / 'qcamera').mkdir(parents=True)
  (root / 'qcamera' / '.since').write_text(f"{T0 - 10}\n")
  for n in range(3):
    _qseg(realdata, '000000b0--before', n, T0 + 60 * (n + 1), data=b'x')
  for n in range(4):  # openpilot restarted (an update): a new route a minute later
    _qseg(realdata, '000000b1--after', n, T0 + 240 + 60 * (n + 1), data=b'x')
  _qseg(realdata, '000000b2--later', 0, T0 + 7200, data=b'x')  # another drive hours later
  joined = []
  monkeypatch.setattr(dashcam, 'join_mp4', _fake_join(joined))
  dashcam.qcam_join(root, realdata, now=T0 + 9000, overlay=False, final=True)
  assert sorted(joined) == [['000000b0--before--0', '000000b0--before--1', '000000b0--before--2', '000000b1--after--0',
                             '000000b1--after--1'], ['000000b1--after--2', '000000b1--after--3'], ['000000b2--later--0']]


def test_qcamera_half_made_videos_are_cleared_and_made_again(tmp_path, monkeypatch):
  realdata, home = tmp_path / 'realdata', tmp_path / 'comma'
  (home / 'qcamera').mkdir(parents=True)
  (home / 'qcamera' / '.since').write_text(f"{T0 - 10}\n")
  (home / 'qcamera' / '2026-12-05_06-09-17_qcamera_5minute.mp4.part').write_bytes(b'cut off')
  for n in range(5):
    _qseg(realdata, '000000b0--abc', n, T0 + 60 * (n + 1), data=b'x')
  monkeypatch.setattr(dashcam, 'join_mp4', _fake_join([]))
  made = dashcam.qcam_join(home, realdata, now=T0 + 900, overlay=False)
  assert len(made) == 1 and not list(home.rglob('*.part'))


def test_qcamera_a_stale_start_mark_goes_back_a_week_at_most(tmp_path, monkeypatch):
  realdata, home = tmp_path / 'realdata', tmp_path / 'comma'
  (home / 'qcamera').mkdir(parents=True)
  (home / 'qcamera' / '.since').write_text("1760000000\n")  # written with a wrong clock
  _qseg(realdata, '00000001--old', 0, T0 - 8 * 86400, data=b'x')
  _qseg(realdata, '000000b0--yesterday', 0, T0 - 86400, data=b'x')
  joined = []
  monkeypatch.setattr(dashcam, 'join_mp4', _fake_join(joined))
  dashcam.qcam_join(home, realdata, now=T0, overlay=False, final=True)
  assert joined == [['000000b0--yesterday--0']]


def test_qcamera_only_on_the_comma_and_after_the_card_is_put_away(tmp_path, monkeypatch):
  card, home = tmp_path / 'card', tmp_path / 'comma'
  card.mkdir()
  monkeypatch.setattr(dashcam, 'INTERNAL_ROOT', home)
  monkeypatch.setattr(dashcam, 'RUNNING_PATH', str(tmp_path / 'running'))
  monkeypatch.setattr(dashcam, 'write_status', lambda *a, **k: None)
  calls = []
  monkeypatch.setattr(dashcam, 'qcam_join', lambda root, **k: calls.append(('qcam', root, k['final'])) or [])
  monkeypatch.setattr(dashcam.storage, 'unmount_card', lambda: calls.append(('unmount',)), raising=False)
  from openpilot.selfdrive.dashcam import small
  monkeypatch.setattr(small, 'enabled', lambda: False)  # offline: nothing to upload
  dashcam.process(card, 0.0)  # smalld's pass on the card: no qcamera there
  dashcam.process(home, 0.0)
  dashcam.finish(card, unmount=True)
  assert calls == [('qcam', home, False), ('unmount',), ('qcam', home, True)]


def test_qcamera_drives_are_listed_newest_first_and_a_time_range_is_remade(tmp_path, monkeypatch):
  monkeypatch.setattr(dashcam, 'ROUTE_CLOCKS', tmp_path / 'route_clocks.json')  # no qlogs here: the files' times
  realdata, home = tmp_path / 'realdata', tmp_path / 'comma'
  (home / 'qcamera').mkdir(parents=True)
  (home / 'qcamera' / '.since').write_text(f"{T0 + 7000}\n")
  for n in range(10):
    _qseg(realdata, '000000a0--evening', n, T0 + 60 * (n + 1), data=b'x')  # 10 minutes
    _qseg(realdata, '000000b0--morning', n, T0 + 7200 + 60 * (n + 1), data=b'x')
  now = T0 + 9000
  assert dashcam.qcam_drives(realdata, now=now) == [(T0 + 7200, T0 + 7800), (T0, T0 + 600)]
  joined = []
  monkeypatch.setattr(dashcam, 'join_mp4', _fake_join(joined))
  made = dashcam.qcam_join(home, realdata, now=now, overlay=False, final=True)
  assert len(made) == 2 and all('morning' in g[0] for g in joined)  # the evening is before the mark
  (home / 'qcamera' / '.uploaded').write_text(''.join(p.name + '\n' for p in made))
  gone = dashcam.qcam_redo(home, T0, T0 + 7800, realdata)  # both drives
  assert sorted(gone) == sorted(p.name for p in made) and not list((home / 'qcamera').glob('*.mp4'))
  assert (home / 'qcamera' / '.uploaded').read_text() == ''
  joined.clear()
  again = dashcam.qcam_join(home, realdata, now=now, overlay=False, final=True)
  assert len(again) == 4 and sum('evening' in g[0] for g in joined) == 2  # remade, and the evening too now


def test_sunnylinks_day_and_half_hour_picks_become_a_time_range():
  now = time.mktime((2026, 12, 5, 10, 15, 0, 0, 0, -1))  # Sat Dec 5, 10:15 AM
  start, end = dashcam.redo_range(2, 43, 0, 0, now=now)  # yesterday 9:30 PM to now
  assert time.localtime(start)[:5] == (2026, 12, 4, 21, 30) and end == now
  start, end = dashcam.redo_range(1, 12, 1, 15, now=now)  # today 6:00 AM to the end of 7:30 AM
  assert time.localtime(start)[:5] == (2026, 12, 5, 6, 0) and time.localtime(end)[:5] == (2026, 12, 5, 8, 0)
  assert dashcam.redo_range(1, 12, 1, 47, now=now)[1] == now  # not past now


def test_only_hd_minutes_by_default_no_small_copies(tmp_path, monkeypatch):
  _record(tmp_path, 'front', 3, real=False)
  monkeypatch.setattr(dashcam, 'hd_mp4', lambda work, hd, sound: hd.write_bytes(b'hd'))
  enc = []
  made = dashcam.convert(tmp_path, T0 - 1000.0, final=True, encode=lambda s, o, **k: enc.append(o) or True, mic=False)
  assert enc == [] and len(made) == 3 and all(p.parent.name == 'Front' and p.parent.parent.name == 'HD' for p in made)
  assert not (tmp_path / 'LowRes').exists()
  dashcam.process(tmp_path, T0 - 1000.0, final=True, qcam=False)
  assert not (tmp_path / 'Upload').exists()  # no 5-minute videos either


def test_qcamera_a_video_that_keeps_failing_is_given_up_so_the_others_go_on(tmp_path, monkeypatch):
  realdata, home = tmp_path / 'realdata', tmp_path / 'comma'
  (home / 'qcamera').mkdir(parents=True)
  (home / 'qcamera' / '.since').write_text(f"{T0 - 10}\n")
  for n in range(5):
    _qseg(realdata, '000000a0--older', n, T0 + 60 * (n + 1), data=b'x')
    _qseg(realdata, '000000b0--newer', n, T0 + 3600 + 60 * (n + 1), data=b'x')
  made = []

  def join(parts, out):
    if 'newer' in str(parts[0]):
      raise OSError("Invalid data found when processing input")  # a damaged minute
    out.write_bytes(b'v')
    made.append(out.name)
  monkeypatch.setattr(dashcam, 'join_mp4', join)
  now = T0 + 9000
  for _ in range(dashcam.QCAM_TRIES):
    dashcam.qcam_join(home, realdata, now=now, overlay=False)  # the newest first: fails each time
  assert made == []
  dashcam.qcam_join(home, realdata, now=now, overlay=False)
  assert len(made) == 1  # given up on: the older one is made next


def test_qcamera_named_by_the_gps_logged_in_the_drive_when_the_comma_s_clock_was_off(tmp_path):
  import types
  out = tmp_path / f"{dashcam.stamp(T0)}_qcamera_5minute.mp4"
  out.write_bytes(b'v')
  tr = types.SimpleNamespace(gps_offset=T0 + 4 * 3600 - 100.0, frame_times=[int(100e9)])  # 4 h later by GPS
  new = dashcam._qcam_name_by_gps(out, [(None, tr)])
  assert new.name == f"{dashcam.stamp(T0 + 4 * 3600)}_qcamera_5minute.mp4" and new.exists() and not out.exists()
  close = tmp_path / f"{dashcam.stamp(T0 + 3600)}_qcamera_5minute.mp4"
  close.write_bytes(b'v')
  tr.gps_offset = T0 + 3600 + 30 - 100.0  # within a minute and a half: left as it is
  assert dashcam._qcam_name_by_gps(close, [(None, tr)]) == close


def test_the_screen_is_told_while_a_video_goes_up(tmp_path, monkeypatch):
  import json
  status = tmp_path / 'uploading.json'
  monkeypatch.setattr(dashcam, 'UPLOADING_PATH', str(status))
  d = tmp_path / 'qcamera'
  d.mkdir()
  (d / '2026-12-04_08-39-39_qcamera_5minute.mp4').write_bytes(b'v')
  seen = []
  assert dashcam.upload_waiting(tmp_path, run=lambda cmd: seen.append(json.loads(status.read_text())['file']) or 0) == 1
  assert seen == ['2026-12-04_08-39-39_qcamera_5minute.mp4'] and not status.exists()  # up while it ran, gone after


def test_qcamera_redo_picks_by_the_gps_time_logged_in_the_drive_not_the_comma_s_clock(tmp_path, monkeypatch):
  monkeypatch.setattr(dashcam, 'ROUTE_CLOCKS', tmp_path / 'route_clocks.json')
  realdata, home = tmp_path / 'realdata', tmp_path / 'comma'
  (home / 'qcamera').mkdir(parents=True)
  (home / 'qcamera' / '.since').write_text(f"{T0 - 10}\n")
  late = 3600.0  # the comma's clock was an hour behind: the drive was really an hour later
  for n in range(5):
    _qseg(realdata, '000000bf--abc', n, T0 + 60 * (n + 1), data=b'x')
  reads = []

  def first_fix(seg_dir):
    reads.append(seg_dir.name)
    return (1000.0, T0 + late - 1000.0) if seg_dir.name.endswith('--1') else None  # a fix in the 2nd minute
  monkeypatch.setattr(dashcam, '_first_fix', first_fix)
  monkeypatch.setattr(dashcam, 'join_mp4', _fake_join([]))
  made = dashcam.qcam_join(home, realdata, now=T0 + 9000, overlay=False, final=True)  # named by the comma's clock
  assert dashcam.qcam_drives(realdata, now=T0 + 9000) == [(T0 + late - 60, T0 + late + 4 * 60)]  # the real time
  assert dashcam.qcam_redo(home, T0, T0 + 600, realdata) == []  # by the comma's clock: nothing, really then
  gone = dashcam.qcam_redo(home, T0 + late - 60, T0 + late + 600, realdata)  # by the real time
  assert gone == [p.name for p in made] and (home / 'qcamera' / '.joined').read_text() == ''
  assert reads == ['000000bf--abc--0', '000000bf--abc--1']  # read once: kept after


def test_qcamera_dated_when_filmed_not_when_made(tmp_path):
  out = tmp_path / "GH014301.MP4"
  out.write_bytes(b'v')
  dashcam._qcam_date(out, T0)
  assert abs(out.stat().st_mtime - T0) < 1  # newest made first, but sorted by date they're in the order filmed


def test_qcamera_minutes_ordered_by_the_gps_not_the_file_times_so_a_drive_doesnt_jump(tmp_path, monkeypatch):
  monkeypatch.setattr(dashcam, 'ROUTE_CLOCKS', tmp_path / 'route_clocks.json')
  realdata, home = tmp_path / 'realdata', tmp_path / 'comma'
  (home / 'qcamera').mkdir(parents=True)
  (home / 'qcamera' / '.since').write_text(f"{T0 - 10}\n")
  for n in range(10):  # the drive home, clock right
    _qseg(realdata, '000000c1--home', n, T0 + 3600 + 60 * (n + 1), data=b'x')
  for n in range(2):  # parked at work an hour before, the comma's clock not set yet: file times land mid-drive
    _qseg(realdata, '000000c0--park', n, T0 + 3600 + 60 * (n + 3) + 30, data=b'x')
  monkeypatch.setattr(dashcam, '_first_fix', lambda d: (
    (500.0, T0 - 500.0) if d.name.startswith('000000c0') and d.name.endswith('--0') else
    (2000.0, T0 + 3600 - 2000.0) if d.name.startswith('000000c1') and d.name.endswith('--0') else None))
  joined = []
  monkeypatch.setattr(dashcam, 'join_mp4', _fake_join(joined))
  made = dashcam.qcam_join(home, realdata, now=T0 + 9000, overlay=False, final=True)
  assert sorted(joined) == [['000000c0--park--0', '000000c0--park--1'],
                            [f'000000c1--home--{n}' for n in range(5)], [f'000000c1--home--{n}' for n in range(5, 10)]]
  assert sorted(p.name for p in made) == ["GH019201.MP4", "GH019301.MP4", "GH019302.MP4"]  # 0xc0, 0xc1
  assert [abs(p.stat().st_mtime - t) < 1 for p, t in zip(sorted(made), (T0, T0 + 3600, T0 + 3900))] == [True] * 3


def test_gopro_names_sort_in_filming_order_however_late_they_are_made(tmp_path):
  p = tmp_path / 'g.json'
  names = [dashcam.gopro_name(k, t, p) for k, t in [('0000008f--a--0', T0), ('0000008f--a--5', T0 + 300),
                                                      ('0000008f--a--10', T0 + 600), ('00000090--b--0', T0 + 3600)]]
  assert names == ['GH014301.MP4', 'GH014302.MP4', 'GH014303.MP4', 'GH014401.MP4'] == sorted(names)
  assert dashcam.gopro_name('0000008f--a--5', T0 + 300, p) == 'GH014302.MP4'  # remade: the same name
  assert dashcam.gopro_name('0000008f--a--600', T0 + 36000, p) == 'GH014399.MP4'  # 8 h in one go: stays 99
  # the comma reset: its counter starts over, the numbers carry on after the top
  assert dashcam.gopro_name('00000001--c--0', T0 + 86400, p) == 'GH014501.MP4'
  assert dashcam.gopro_name('00000002--d--0', T0 + 90000, p) == 'GH014601.MP4'
  # an older drive made late (a backlog) keeps its own lower number
  assert dashcam.gopro_name('0000008e--z--0', T0 - 3600, p) == 'GH014201.MP4'
  assert dashcam.is_qcam('GH014301.MP4') and dashcam.is_qcam('GH014301_2.MP4')
  assert dashcam.is_qcam('2026-12-04_08-39-39_qcamera_5minute.mp4') and not dashcam.is_qcam('GH014301.mp4.part')


def test_qcamera_redo_deletes_the_gopro_videos_of_its_minutes_and_remakes_them_with_the_same_names(tmp_path, monkeypatch):
  monkeypatch.setattr(dashcam, 'ROUTE_CLOCKS', tmp_path / 'route_clocks.json')
  realdata, home = tmp_path / 'realdata', tmp_path / 'comma'
  (home / 'qcamera').mkdir(parents=True)
  (home / 'qcamera' / '.since').write_text(f"{T0 - 10}\n")
  for n in range(10):
    _qseg(realdata, '0000008f--9a85', n, T0 + 60 * (n + 1), data=b'x')
  monkeypatch.setattr(dashcam, 'join_mp4', _fake_join([]))
  made = dashcam.qcam_join(home, realdata, now=T0 + 9000, overlay=False, final=True)
  assert sorted(p.name for p in made) == ['GH014301.MP4', 'GH014302.MP4']
  gone = dashcam.qcam_redo(home, T0 + 300, T0 + 600, realdata)  # the second five minutes only
  assert gone == ['GH014302.MP4'] and (home / 'qcamera' / 'GH014301.MP4').exists()
  again = dashcam.qcam_join(home, realdata, now=T0 + 9000, overlay=False, final=True)
  assert [p.name for p in again] == ['GH014302.MP4']  # the same name: Google Drive's copy is replaced


def test_home_mode_is_not_a_drive():
  from openpilot.selfdrive.dashcam import smalld
  class P:
    def __init__(self, home): self.home = home
    def get_bool(self, k): return self.home if k == "HomeOnroadActive" else False
  sm = _SM(started=True)
  assert smalld.driving(sm, P(False))       # a real drive: wait
  assert not smalld.driving(sm, P(True))    # onroad only because of a home mode: make and send
  assert not smalld.driving(_SM(started=False), P(False))


class _SM:
  def __init__(self, started):
    from types import SimpleNamespace
    self.seen = {'deviceState': True}
    self._ds = SimpleNamespace(started=started)
  def __getitem__(self, k): return self._ds
