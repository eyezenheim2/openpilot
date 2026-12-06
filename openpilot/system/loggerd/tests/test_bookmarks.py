import os
import time

from openpilot.system.loggerd import bookmarks


def test_a_bookmark_marks_the_segment_being_recorded_and_the_one_before(tmp_path):
  root = tmp_path / 'realdata'
  root.mkdir()
  for n in range(3):
    (root / f"000000c0--abc--{n}").mkdir()
    t = time.time() - 100 + n
    os.utime(root / f"000000c0--abc--{n}", (t, t))
    time.sleep(0.01)  # ctimes in order
  assert bookmarks.current_segment(str(root)) == '000000c0--abc--2'
  assert bookmarks.mark_current(str(root)) == ['000000c0--abc--1', '000000c0--abc--2']
  assert bookmarks.bookmarked(str(root)) == {'000000c0--abc--1', '000000c0--abc--2'}
  assert os.path.basename(bookmarks.bookmarks_path(str(root))) == 'bookmarked_segments.json'
  assert not (root / 'bookmarked_segments.json').exists()  # next to the logs, not among them (the uploader lists them)


def test_the_first_segment_has_nothing_before_it(tmp_path):
  root = tmp_path / 'realdata'
  (root / '000000c1--def--0').mkdir(parents=True)
  assert bookmarks.mark_current(str(root)) == ['000000c1--def--0']


def test_pending_is_bookmarked_full_logs_not_up_yet(tmp_path):
  import pytest
  root = tmp_path / 'realdata'
  (root / '000000c2--ghi--3').mkdir(parents=True)
  rlog = root / '000000c2--ghi--3' / 'rlog.zst'
  rlog.write_bytes(b'log')
  bookmarks.mark_current(str(root))
  assert bookmarks.pending(str(root)) == ['000000c2--ghi--3']
  try:
    os.setxattr(rlog, bookmarks.UPLOAD_ATTR_NAME, bookmarks.UPLOAD_ATTR_VALUE)  # the uploader sent it
  except OSError:
    pytest.skip("no xattrs here")
  assert bookmarks.pending(str(root)) == []


def test_only_the_most_recent_drive_s_bookmarks_are_offered(tmp_path):
  root = tmp_path / 'realdata'
  root.mkdir()
  now = time.time()

  def seg(name, end):
    d = root / name
    d.mkdir()
    (d / 'rlog.zst').write_bytes(b'log')
    os.utime(d, (end, end))
    time.sleep(0.01)  # ctimes in order
  seg('000000d0--old--0', now - 7200)  # yesterday's drive, bookmarked but never sent
  bookmarks.mark_current(str(root))
  seg('000000d1--new--0', now)  # today's
  seg('000000d1--new--1', now)
  bookmarks.mark_current(str(root))
  assert bookmarks.latest_drive(str(root)) == {'000000d1--new'}
  assert bookmarks.pending(str(root)) == ['000000d1--new--0', '000000d1--new--1']


def test_the_latest_drive_is_the_highest_route_number_whatever_the_folders_times(tmp_path):
  root = tmp_path / 'realdata'
  root.mkdir()
  now = time.time()
  for name, t in (('000000b8--aaa--0', now), ('000000bf--bbb--0', now - 3 * 86400)):  # the clock was off for bf
    (root / name).mkdir()
    os.utime(root / name, (t, t))
  assert bookmarks.latest_drive(str(root)) == {'000000bf--bbb'}
