import os

from openpilot.selfdrive.dashcam import storage


def _disk(sys_block, name, size, usb=True, parts=()):
  dev = sys_block.parent / "devices" / ("usb3/3-1/3-1.4/host0" if usb else "platform/ufs") / name
  dev.mkdir(parents=True)
  d = sys_block / name
  d.mkdir(parents=True)
  (d / "size").write_text(f"{size}\n")
  os.symlink(dev, d / "device")
  for p in parts:
    (d / p).mkdir()


def test_usb_disks_and_partition(tmp_path):
  sys_block = tmp_path / "block"
  _disk(sys_block, "sda", 500000, usb=False, parts=("sda1",))  # the comma's own UFS
  _disk(sys_block, "sdb", 62521344, parts=("sdb1",))  # a 32 GB card with one partition
  _disk(sys_block, "sdc", 0)  # an empty card reader
  _disk(sys_block, "sdd", 1000)  # a flash drive formatted without a partition table
  assert storage.usb_disks(sys_block) == ["sdb", "sdd"]
  assert storage.first_partition("sdb", sys_block) == "/dev/sdb1"
  assert storage.first_partition("sdd", sys_block) == "/dev/sdd"


def _rec(out_dir, name, size):
  d = out_dir / name
  d.mkdir()
  (d / "a.jpg").write_bytes(b"x" * size)
  return d


def test_is_full(tmp_path, monkeypatch):
  import shutil
  from collections import namedtuple
  from openpilot.selfdrive.dashcam import storage
  Usage = namedtuple('Usage', 'total used free')
  monkeypatch.setattr(shutil, 'disk_usage', lambda p: Usage(100, 95, 5))
  assert storage.is_full(tmp_path, True)  # card over 90% used
  assert not storage.is_full(tmp_path, False, min_free=4)
  assert storage.is_full(tmp_path, False, min_free=5)


def test_the_comma_keeps_the_newest_minutes_when_openpilot_filled_it(tmp_path, monkeypatch):
  import types
  free = [9]  # openpilot's own drives keep it here: under min_free, above the floor
  monkeypatch.setattr(storage.shutil, 'disk_usage', lambda p: types.SimpleNamespace(total=100, used=100 - free[0], free=free[0]))
  d = tmp_path / 'HD' / 'Left'
  d.mkdir(parents=True)

  def full() -> bool:
    return storage.is_full(tmp_path, False, min_free=10, keep=30, floor=6)
  assert not full()  # nothing saved yet: the first minute stays
  for i in range(2):
    (d / f'{i}.mp4').write_bytes(b'x' * 10)
  assert not full()
  (d / '2.mp4').write_bytes(b'x' * 10)
  assert full()  # its share is used up
  (d / '0.mp4').unlink()
  assert not full()  # the oldest minute gone: the rest stay
  free[0] = 6
  assert full()  # the comma really is running out: as before
  free[0] = 11
  (d / '3.mp4').write_bytes(b'x' * 50)
  assert not full()  # plenty free: no limit on its share
