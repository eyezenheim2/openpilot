import os
import time

import pytest

from openpilot.selfdrive.dashcam import connect_overlay as co


def _xattrs_work(tmp_path) -> bool:
  f = tmp_path / 'x'
  f.write_bytes(b'')
  try:
    os.setxattr(f, 'user.t', b'1')
    return True
  except OSError:
    return False


@pytest.fixture
def realdata(tmp_path):
  if not _xattrs_work(tmp_path):
    pytest.skip("no xattrs here")
  return tmp_path / 'realdata'


def _segment(realdata, name, age=60.0, lock=False):
  d = realdata / name
  d.mkdir(parents=True)
  q = d / 'qcamera.ts'
  q.write_bytes(b'plain')
  t = time.time() - age  # noqa: TID251
  os.utime(q, (t, t))
  (d / 'qlog.zst').write_bytes(b'')
  if lock:
    (d / 'rlog.lock').write_bytes(b'')
  return d


def test_finished_segments_oldest_first_not_while_written_uploaded_done_or_too_old(realdata):
  a = _segment(realdata, 'r--0', age=120)
  b = _segment(realdata, 'r--1', age=60)
  _segment(realdata, 'r--2', age=10, lock=True)  # openpilot still writing it
  _segment(realdata, 'r--3', age=1)  # just finished: wait a moment
  up = _segment(realdata, 'r--4', age=30)
  os.setxattr(up / 'qcamera.ts', 'user.upload', b'1')  # already on connect: leave it
  _segment(realdata, 'old--0', age=co.HOLD_MAX_S + 10)  # the uploader no longer waits for it
  done = _segment(realdata, 'r--5', age=40)
  os.setxattr(done / 'qcamera.ts', co.ATTR, co.DONE)
  assert co.todo(realdata) == [a, b]


def test_overlay_replaces_qcamera_keeps_the_plain_one_and_the_files_time(realdata):
  seg = _segment(realdata, 'r--0')
  q = seg / 'qcamera.ts'
  mtime = q.stat().st_mtime_ns
  assert co.held(str(q), True)  # the uploader waits

  def render(src, track, out):
    assert src == q and track == 'track'
    out.write_bytes(b'overlaid')
    return True
  assert co.overlay_segment(seg, render=render, read_qlog=lambda d: 'track')
  assert q.read_bytes() == b'overlaid' and (seg / co.PLAIN).read_bytes() == b'plain'
  assert q.stat().st_mtime_ns == mtime  # the Drive videos go by it
  assert not (seg / co.PART).exists()
  assert os.getxattr(q, co.ATTR) == co.DONE and not co.held(str(q), True)  # the uploader sends it now
  assert co.todo(realdata) == []


def test_without_a_qlog_or_on_failure_connect_gets_the_plain_video(realdata):
  seg = _segment(realdata, 'r--0')
  q = seg / 'qcamera.ts'
  assert not co.overlay_segment(seg, render=lambda *a: True, read_qlog=lambda d: None)
  assert q.read_bytes() == b'plain' and os.getxattr(q, co.ATTR) == co.GAVE_UP and not co.held(str(q), True)

  seg2 = _segment(realdata, 'r--1')

  def broken(src, track, out):
    out.write_bytes(b'half')
    raise RuntimeError("encoder died")
  assert not co.overlay_segment(seg2, render=broken, read_qlog=lambda d: 'track')
  assert (seg2 / 'qcamera.ts').read_bytes() == b'plain' and not (seg2 / co.PART).exists()


def test_the_uploader_holds_only_while_on_and_not_forever(realdata):
  q = _segment(realdata, 'r--0') / 'qcamera.ts'
  assert co.held(str(q), True)
  assert not co.held(str(q), False)  # turned off: sent as it is
  assert not co.held(str(q), True, now=time.time() + co.HOLD_MAX_S)  # noqa: TID251  never stuck: sent plain after an hour


def test_drive_videos_use_the_plain_copy(realdata):
  from openpilot.selfdrive.dashcam import dashcam
  seg = _segment(realdata, 'r--0')
  assert dashcam.qcam_segments(realdata) == {'r': [(0, seg / 'qcamera.ts')]}
  co.overlay_segment(seg, render=lambda s, t, o: o.write_bytes(b'x') or True, read_qlog=lambda d: 'track')
  assert dashcam.qcam_segments(realdata) == {'r': [(0, seg / co.PLAIN)]}
