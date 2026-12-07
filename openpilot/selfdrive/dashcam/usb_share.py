"""The USB cameras' newest frames for home sentry's comma connect video (sentry_rec.py / sentry_grid.py).

While a home sentry minute records, sentry_rec touches WANT_PATH about once a second. While that's fresh, blindspotd
copies each USB camera's newest JPEG (as the camera sent it, Huffman tables added) to /dev/shm a few times a second:

  /dev/shm/sentry_usb_left.jpg, _right, _rear, _front   (a single unnamed camera: sentry_usb_usb.jpg)

so nothing is copied when sentry isn't recording. Each file is replaced in one step (written beside it, then renamed),
so a reader never sees half a frame.
"""
import os
import time
from pathlib import Path

SHM = Path('/dev/shm')
WANT_PATH = SHM / 'sentry_usb_want'
WANT_FRESH_S = 3.0  # blindspotd stops copying this long after sentry_rec's last touch
FRAME_FRESH_S = 2.0  # a camera whose last copy is older than this is left out (unplugged, stalled)
SHARE_FPS = 5.0
ORDER = ('left', 'right', 'rear', 'front', 'usb')  # cameras.ROLES, then a single unnamed camera
LABELS = {'left': 'LEFT', 'right': 'RIGHT', 'rear': 'REAR', 'front': 'FRONT', 'usb': 'USB'}


def name(role: str | None) -> str:
  return role if role in ORDER else 'usb'


def frame_path(role: str | None, shm: Path = SHM) -> Path:
  return shm / f"sentry_usb_{name(role)}.jpg"


def want(path: Path = WANT_PATH) -> None:
  """sentry_rec: keep the frames coming."""
  try:
    path.touch()
  except OSError:
    pass


def wanted(path: Path = WANT_PATH, now: float | None = None) -> bool:
  """blindspotd: is a home sentry minute recording?"""
  try:
    return (time.time() if now is None else now) - path.stat().st_mtime < WANT_FRESH_S  # noqa: TID251
  except OSError:
    return False


def share(role: str | None, jpeg: bytes, shm: Path = SHM) -> None:
  dst = frame_path(role, shm)
  tmp = dst.with_name(dst.name + '.tmp')
  with open(tmp, 'wb') as f:
    f.write(jpeg)
  os.replace(tmp, dst)


def fresh(shm: Path = SHM, now: float | None = None) -> list[tuple[str, Path, int]]:
  """(name, path, mtime_ns) of each camera with a recent frame, in ORDER."""
  now = time.time() if now is None else now  # noqa: TID251
  out = []
  for n in ORDER:
    p = shm / f"sentry_usb_{n}.jpg"
    try:
      st = p.stat()
    except OSError:
      continue
    if now - st.st_mtime < FRAME_FRESH_S:
      out.append((n, p, st.st_mtime_ns))
  return out
