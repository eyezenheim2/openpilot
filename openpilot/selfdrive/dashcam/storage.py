"""Where the dashcam records (dashcam.py lays out the folders): a USB card or flash drive on the hub if there is one, else the comma's /data.

AGNOS has USB mass storage, FAT32 (vfat) and ext4 in its kernel, but no exFAT, so cards must be FAT32 or ext4.
The first partition of the first removable USB disk is mounted at MOUNT_POINT (sudo -n, like the USB speaker fix).
On the card, recordings may use the card up to CARD_FILL; on /data they always keep their
newest INTERNAL_KEEP, and more while there's INTERNAL_MIN_FREE free.
Unmounted (after a sync) when blindspotd stops, i.e. when going offroad: pull the card only when parked.
"""
import os
import shutil
import subprocess
from pathlib import Path

INTERNAL_DIR = Path('/data/media/0/dashcam')
MOUNT_POINT = Path('/data/media/0/dashcam_card')
OLD_MOUNT_POINT = Path('/data/media/0/blindspot_card')  # where the card was mounted before the rename
DATA_DIR = Path('/data/dashcam')  # the dashcam's own files outside the videos: PyAV (pylib), the restart note, models
OLD_DATA_DIR = Path('/data/blindspot')  # its name before: moved over once (move_old_data)
# the comma's own storage: the dashcam may use it down to this much free space (the oldest drives go first). It was a
# 2 GB cap, which deleted a whole 45-minute three-camera drive (~15 GB) as soon as the next recording started.
# Was 15 GB; 10 GB gives HD ~5 GB more. Still above openpilot's own deleter (which frees its drive logs below 10% of
# /data, ~9 GB on an 89 GB drive, or 5 GB), so the dashcam trims its own videos before openpilot deletes drive logs.
INTERNAL_MIN_FREE = 10 * 1024 ** 3
# but openpilot fills /data down to its own ~9 GB free all by itself, so once its drives did, the comma was always under
# the 10 GB and every side camera minute was deleted right after it was recorded (the driver's Dec 30 2026 drive: 40
# minutes, none kept). So this much of the newest dashcam video is kept whatever the free space: openpilot's deleter
# then clears its oldest drives instead. ~50 minutes of two side cameras (~200 MB a minute each).
INTERNAL_KEEP = 20 * 1024 ** 3
INTERNAL_FLOOR = 6 * 1024 ** 3  # ... unless the comma gets this low (its deleter can't keep up): then as before
CARD_FILL = 0.90  # keep 10% of the card free
SYS_BLOCK = Path('/sys/block')


def usb_disks(sys_block: Path = SYS_BLOCK) -> list[str]:
  """Block devices (sda, sdb, ...) that sit on USB, removable or not (many USB-C flash drives say not removable)."""
  out = []
  try:
    for d in sorted(sys_block.iterdir()):
      if not d.name.startswith('sd'):
        continue
      try:
        if '/usb' in os.path.realpath(d / 'device') and int((d / 'size').read_text()) > 0:
          out.append(d.name)
      except (OSError, ValueError):
        continue
  except OSError:
    pass
  return out


def first_partition(disk: str, sys_block: Path = SYS_BLOCK) -> str:
  """/dev/sda1 if the disk has partitions, else /dev/sda (a card formatted without a partition table)."""
  parts = sorted(p.name for p in (sys_block / disk).glob(f'{disk}[0-9]*'))
  return f"/dev/{parts[0] if parts else disk}"


def _run(cmd: list[str]) -> bool:
  try:
    return subprocess.run(cmd, check=False, timeout=15, capture_output=True).returncode == 0
  except (OSError, subprocess.TimeoutExpired):
    return False


def move_old_data(old: Path = OLD_DATA_DIR, new: Path = DATA_DIR) -> bool:
  """Move what's in the old folder (/data/blindspot) into the new one (/data/dashcam), once: PyAV stays installed
  across the rename. Where both have something, the new one is kept. True if it moved anything."""
  try:
    if not old.is_dir():
      return False
    new.mkdir(parents=True, exist_ok=True)
    moved = False
    for p in list(old.iterdir()):
      dest = new / p.name
      if dest.exists():
        if p.is_dir() and not p.is_symlink():
          shutil.rmtree(p, ignore_errors=True)
        else:
          p.unlink(missing_ok=True)
      else:
        os.rename(p, dest)
        moved = True
    old.rmdir()
    return moved
  except OSError:
    return False


def drop_old_mount(old: Path = OLD_MOUNT_POINT) -> None:
  """The card still mounted at its old spot (from before an update): unmounted there, the empty folder removed."""
  if is_mounted(old):
    os.sync()
    _run(['sudo', '-n', 'umount', str(old)])
  if not is_mounted(old):
    try:
      old.rmdir()  # only if empty: never deletes recordings
    except OSError:
      pass


def is_mounted(mount_point: Path = MOUNT_POINT) -> bool:
  try:
    return any(line.split()[1] == str(mount_point) for line in Path('/proc/mounts').read_text().splitlines())
  except (OSError, IndexError):
    return False


def mount_card(mount_point: Path = MOUNT_POINT) -> Path | None:
  """Mount the USB card if there is one and return where to record (its top level), else None."""
  if mount_point == MOUNT_POINT:
    drop_old_mount()
  if not is_mounted(mount_point):
    disks = usb_disks()
    if not disks:
      return None
    dev = first_partition(disks[0])
    mount_point.mkdir(parents=True, exist_ok=True)
    uid, gid = os.getuid(), os.getgid()
    # FAT32 has no owners: mount it as this user. ext4 keeps owners: mount, then hand the folder over.
    ok = _run(['sudo', '-n', 'mount', '-t', 'vfat', '-o', f'uid={uid},gid={gid},umask=022,noatime,flush', dev, str(mount_point)])
    if not ok:
      ok = _run(['sudo', '-n', 'mount', '-t', 'ext4', '-o', 'noatime', dev, str(mount_point)])
      if ok:
        _run(['sudo', '-n', 'chown', f'{uid}:{gid}', str(mount_point)])
    if not ok:
      return None
  out = mount_point  # the card's top level: HD/, LowRes/, Upload/ (dashcam.py)
  try:
    probe = out / '.write_test'
    probe.write_bytes(b'ok')
    probe.unlink()
  except OSError:
    return None
  return out


def unmount_card(mount_point: Path = MOUNT_POINT) -> None:
  if is_mounted(mount_point):
    os.sync()
    _run(['sudo', '-n', 'umount', str(mount_point)])


def folder_bytes(root: Path) -> int:
  total = 0
  for d, _, names in os.walk(root):
    for n in names:
      try:
        total += os.lstat(os.path.join(d, n)).st_size
      except OSError:  # deleted or renamed meanwhile
        pass
  return total


def is_full(out_dir: Path, on_card: bool, fill: float = CARD_FILL, min_free: int = INTERNAL_MIN_FREE,
            keep: int = INTERNAL_KEEP, floor: int = INTERNAL_FLOOR) -> bool:
  """At the limit dashcam.trim() keeps to: from here on, each new minute deletes the oldest ones."""
  try:
    du = shutil.disk_usage(out_dir)
  except OSError:
    return False
  if on_card:
    return du.used >= fill * du.total
  if du.free > min_free:
    return False
  return du.free <= min(floor, min_free) or folder_bytes(out_dir) >= keep
