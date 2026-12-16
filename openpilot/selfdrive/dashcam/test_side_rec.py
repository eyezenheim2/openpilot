"""The side camera recorder: which camera, how often, where, and the space cap."""
import time

from openpilot.selfdrive.dashcam import side_rec


def test_pick_role():
  assert side_rec.pick_role(['left', 'right', 'rear']) == 'right'
  assert side_rec.pick_role([None]) is None  # a single unnamed camera
  assert side_rec.pick_role(['left']) is False
  assert side_rec.pick_role([]) is False


def test_two_a_second_in_day_folders(tmp_path):
  rec = side_rec.SideRecorder(root=tmp_path, fps=2.0)
  wall = time.mktime((2026, 12, 15, 7, 30, 1, 0, 0, -1))
  saved = []
  for i in range(30):  # 30 fps for a second
    t = 100.0 + i / 30
    p = rec.offer(b'jpeg', t, wall + i / 30)
    if p:
      saved.append(p)
  assert len(saved) == 2
  assert all(p.parent.name == '2026-12-15' for p in saved)
  assert [p.name for p in saved] == ['07-30-01_0.jpg', '07-30-01_1.jpg']
  assert saved[0].read_bytes() == b'jpeg'
  assert not list(tmp_path.rglob('.*'))  # no half-written leftovers


def test_no_burst_after_a_gap(tmp_path):
  rec = side_rec.SideRecorder(root=tmp_path, fps=2.0)
  assert rec.offer(b'x', 10.0, 0.0)
  assert rec.offer(b'x', 60.0, 50.0)  # the camera was away for 50 s
  assert rec.offer(b'x', 60.1, 50.1) is None  # not a catch-up burst


def test_trim_oldest_first(tmp_path):
  for day, n in (('2026-12-14', 3), ('2026-12-15', 3)):
    (tmp_path / day).mkdir()
    for i in range(n):
      (tmp_path / day / f'07-00-0{i}_0.jpg').write_bytes(b'x' * 100)
  assert side_rec.trim(tmp_path, max_bytes=350, min_free=0, free=lambda: 1) == 3
  assert not (tmp_path / '2026-12-14').exists()  # the emptied day folder goes too
  assert len(list((tmp_path / '2026-12-15').iterdir())) == 3


def test_trim_for_free_space(tmp_path):
  (tmp_path / '2026-12-15').mkdir()
  for i in range(4):
    (tmp_path / '2026-12-15' / f'07-00-0{i}_0.jpg').write_bytes(b'x')
  free = [0]
  def low():
    free[0] += 1
    return free[0]
  assert side_rec.trim(tmp_path, max_bytes=10**9, min_free=3, free=low) == 2


def test_an_empty_frame_isnt_saved(tmp_path):
  # Dec 15 2026: 3 empty pictures as the car parked (the camera going away)
  rec = side_rec.SideRecorder(tmp_path)
  assert rec.offer(b'', 10.0, 0.0) is None
  assert rec.offer(b'x', 10.0, 0.0) is not None
  assert all(p.stat().st_size for p in tmp_path.rglob('*.jpg'))
