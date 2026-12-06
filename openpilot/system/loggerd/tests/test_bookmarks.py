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
