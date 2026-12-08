#!/usr/bin/env python3
"""comma connect with the overlay: each minute's qcamera.ts (the small road video comma's uploader sends to connect)
is redrawn just like the Google Drive video (qcam_overlay.render_connect: the picture with the hood trimmed off
and openpilot's data on it, the STEERING / LONGITUDINAL / MODEL CONFIDENCE cards under it), at a lower resolution
(540 x 394, the road at the qcamera's own pixels), before it's uploaded, so connect plays the overlay. The uploader holds each qcamera.ts back until it's done (uploader.py, held()).

Per segment (realdata/<route>--<n>/), once openpilot has finished it (no .lock):
  qcamera.ts        replaced by the overlaid video (same frame times and file time; the sound as it was)
  qcamera_plain.ts  the original, kept (a hard link) for the Google Drive videos, which draw their own overlay.
                    The uploader only sends qlog and qcamera.ts by itself, so this one stays on the comma; it's
                    deleted with the segment.
The new video is made as qcamera_overlay.lock: while it's there neither the uploader nor the deleter touches the
segment, and the uploader clears leftover .lock files at boot. Done segments are marked (xattr user.overlay: 1 drawn,
0 given up: no qlog, no PyAV, a broken video). The uploader never waits more than HOLD_MAX_S.

The oldest first (connect's order), while driving too (well behind driving, nice 15), not while the comma is hot.
On by default: ConnectOverlay (sunnylink: Developer -> Blind-Spot Camera -> Overlay on comma connect).
"""
import os
import time
from pathlib import Path

from openpilot.common.swaglog import cloudlog

PARAM = 'ConnectOverlay'
ATTR = 'user.overlay'
DONE, GAVE_UP = b'1', b'0'
PLAIN = 'qcamera_plain.ts'
PART = 'qcamera_overlay.lock'
HOLD_MAX_S = 3600.0  # the uploader holds a qcamera.ts back this long at most (then sends it plain)
SETTLE_S = 3.0  # s after openpilot's last write before a segment is taken
CHECK_EVERY_S = 5.0
HOT_C = 80.0


def overlay_mark(fn: str | os.PathLike) -> bytes | None:
  try:
    return os.getxattr(fn, ATTR)
  except OSError:
    return None


def held(fn: str, enabled: bool, now: float | None = None) -> bool:
  """For the uploader: hold this qcamera.ts back (its overlay isn't made yet)?"""
  if not enabled or overlay_mark(fn) is not None:
    return False
  try:
    age = (time.time() if now is None else now) - os.path.getmtime(fn)  # noqa: TID251 (file times are wall clock)
  except OSError:
    return False
  return age < HOLD_MAX_S


def _uploaded(fn: Path) -> bool:
  try:
    return os.getxattr(fn, 'user.upload') == b'1'
  except OSError:
    return False


def todo(realdata: Path, now: float | None = None) -> list[Path]:
  """Finished segments whose qcamera.ts still needs its overlay, oldest first."""
  now = time.time() if now is None else now  # noqa: TID251
  out = []
  for d in realdata.iterdir() if realdata.is_dir() else []:
    q = d / 'qcamera.ts'
    try:
      names = os.listdir(d)
      t = q.stat().st_mtime
    except OSError:
      continue
    if any(n.endswith('.lock') for n in names):
      continue  # openpilot still writing it (or this is mid-way)
    if not SETTLE_S <= now - t < HOLD_MAX_S:
      continue
    if overlay_mark(q) is not None or _uploaded(q):
      continue
    out.append((t, d))
  return [d for _, d in sorted(out)]


def mark(fn: Path, value: bytes) -> None:
  try:
    os.setxattr(fn, ATTR, value)
  except OSError as e:
    cloudlog.warning(f"connect_overlay: can't mark {fn}: {e}")


def overlay_segment(seg: Path, render=None, read_qlog=None) -> bool:
  """Redraw this segment's qcamera.ts with the overlay. True when replaced; on failure the plain one is marked given
  up, so the uploader sends it."""
  from openpilot.selfdrive.dashcam import qcam_overlay
  render = render or qcam_overlay.render_connect
  read_qlog = read_qlog or qcam_overlay.read_qlog
  q, part, plain = seg / 'qcamera.ts', seg / PART, seg / PLAIN
  st = q.stat()
  t0 = time.monotonic()
  try:
    track = read_qlog(seg)
    if track is None:
      raise ValueError("no readable qlog")
    if not render(q, track, part):
      raise ValueError("no frames")
    os.setxattr(part, ATTR, DONE)
    os.utime(part, ns=(st.st_atime_ns, st.st_mtime_ns))  # the file's time is the minute's end, for the Drive videos
    if not plain.exists():
      os.link(q, plain)
    os.replace(part, q)
    cloudlog.info(f"connect_overlay: {seg.name}: {time.monotonic() - t0:.0f} s")
    return True
  except Exception as e:
    part.unlink(missing_ok=True)
    if q.exists():
      mark(q, GAVE_UP)
    cloudlog.warning(f"connect_overlay: {seg.name}: sent plain ({e})")
    return False


def enabled(params=None) -> bool:
  try:
    if params is None:
      from openpilot.common.params import Params
      params = Params()
    return params.get_bool(PARAM)
  except Exception:
    return False


def main() -> None:
  from openpilot.common.params import Params
  from openpilot.cereal import messaging
  from openpilot.selfdrive.dashcam import dashcam, small
  try:
    os.nice(15)  # well behind driving
  except OSError:
    pass
  params = Params()
  sm = messaging.SubMaster(['deviceState'])
  have_av = small.have_encoder()
  if not have_av:
    cloudlog.warning("connect_overlay: no H.264 encoder (PyAV with libx264): connect gets the plain video")
  while True:
    sm.update(1000)
    if not enabled(params):
      time.sleep(CHECK_EVERY_S)
      continue
    try:
      segs = todo(dashcam.REALDATA)
      if not have_av:
        for seg in segs:
          mark(seg / 'qcamera.ts', GAVE_UP)
      elif segs and not (sm.seen['deviceState'] and sm['deviceState'].maxTempC >= HOT_C):
        overlay_segment(segs[0])  # one at a time, then look again (the newest minute may have finished)
        continue
    except Exception as e:
      cloudlog.exception(f"connect_overlay: {e}")
    time.sleep(CHECK_EVERY_S)


if __name__ == '__main__':
  main()
