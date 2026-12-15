"""The side camera recorder: pictures from the right blind-spot camera, for training and testing a YOLO blind-spot
detector on the computer (the driver's ask, Dec 15 2026: "a recorder for the side camera, easily accessible in a
folder").

With the SideCamRecord switch on, blindspotd hands each new frame of the right camera (or of the only camera, when
just one is plugged in and not named) to SideRecorder, which keeps FPS of them a second while the car is out of
Park, as the camera sent them (no re-encoding, almost no CPU):

  /data/media/0/sidecam/<YYYY-MM-DD>/<HH-MM-SS>_<n>.jpg     (n: the picture's number in that second)

one folder a day. The oldest pictures go first to keep the folder under MAX_BYTES and the comma above MIN_FREE.
On the computer, tools/blindspot/get_side_pictures.ps1 copies the new days into Documents\\Side Camera.

It only reads the camera and never feeds anything that drives the car. Independent of the dashcam's Record switch.
"""
import os
import shutil
import time
from pathlib import Path

PARAM = "SideCamRecord"
ROOT = Path('/data/media/0/sidecam')
FPS = 2.0  # pictures a second: neighbouring frames at 30 fps are near copies, useless for training
MAX_BYTES = 4 * 1024**3  # ~4 hours of driving at 720p (~250 KB a picture)
MIN_FREE = 5 * 1024**3  # the comma keeps this much free for its own drives
TRIM_EVERY = 60.0  # s between space checks


def pick_role(roles: list[str | None]) -> str | None | bool:
  """Which camera to save: 'right', else the only camera when it's unnamed (None); False for none."""
  if 'right' in roles:
    return 'right'
  if roles == [None]:
    return None
  return False


def picture_path(root: Path, wall: float, n: int) -> Path:
  t = time.localtime(wall)
  return root / time.strftime('%Y-%m-%d', t) / f"{time.strftime('%H-%M-%S', t)}_{n}.jpg"


def pictures(root: Path) -> list[Path]:
  """All saved pictures, oldest first (the names sort by time)."""
  out: list[Path] = []
  if root.is_dir():
    for day in sorted(d for d in root.iterdir() if d.is_dir()):
      out += sorted(day.glob('*.jpg'))
  return out


def trim(root: Path, max_bytes: int = MAX_BYTES, min_free: int = MIN_FREE, free=None) -> int:
  """Delete the oldest pictures until the folder is under max_bytes and the disk has min_free. Returns how many."""
  free = free or (lambda: shutil.disk_usage(root).free)
  files = pictures(root)
  sizes = {}
  for p in files:
    try:
      sizes[p] = p.stat().st_size
    except OSError:
      sizes[p] = 0
  total = sum(sizes.values())
  gone = 0
  for p in files:
    if total <= max_bytes and free() >= min_free:
      break
    try:
      p.unlink()
      gone += 1
      total -= sizes[p]
    except OSError:
      pass
  for day in (d for d in root.iterdir() if d.is_dir()) if root.is_dir() else []:
    try:
      day.rmdir()  # only if it's empty now
    except OSError:
      pass
  return gone


class SideRecorder:
  def __init__(self, root: Path = ROOT, fps: float = FPS):
    self.root, self.fps = root, fps
    self.next_t = 0.0
    self.next_trim = 0.0
    self.saved = 0
    self._second, self._n = '', 0

  def offer(self, jpeg: bytes, now: float, wall: float | None = None) -> Path | None:
    """A new frame from the chosen camera: saved if it's time for the next picture. Returns its path, if saved."""
    if now < self.next_t or not jpeg:  # empty: the camera going away as the car parks (Dec 15: 3 empty pictures)
      return None
    period = 1.0 / self.fps
    self.next_t = (self.next_t if now - self.next_t < period else now) + period  # steady; after a gap, no burst
    if now >= self.next_trim:
      self.next_trim = now + TRIM_EVERY
      trim(self.root)
    wall = time.time() if wall is None else wall  # noqa: TID251
    path = picture_path(self.root, wall, 0)
    second = path.stem.rsplit('_', 1)[0]
    self._n = self._n + 1 if second == self._second else 0
    self._second = second
    path = path.with_name(f"{second}_{self._n}.jpg")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + path.name)
    with open(tmp, 'wb') as f:
      f.write(jpeg)
    os.replace(tmp, path)  # a copy to the computer never gets half a picture
    self.saved += 1
    return path
