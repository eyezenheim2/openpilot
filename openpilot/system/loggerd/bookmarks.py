"""Bookmarked segments: their full logs (rlog) go up to comma connect when you ask, with a shake.

Pressing the bookmark on the driving screen marks the segment being recorded and the one before it (what was
bookmarked usually started a little earlier) in bookmarked_segments.json next to the logs. Out of the car (on a wall
socket) shake_calibd then shows "Shake to send bookmarks" (the most recent drive's only) instead of "Shake to recalibrate"; a shake sets SEND_PARAM
and the uploader sends the pending rlogs after the qlogs. Once they're all up, the flag is cleared and shaking is
for calibration again. Without a bookmark, rlogs go up only when asked for from comma connect.
"""
import json
import os
import re

from openpilot.common.hardware.hw import Paths

SEND_PARAM = "BookmarksSend"  # set by a shake: the uploader sends the bookmarked rlogs; cleared once all are up
UPLOAD_ATTR_NAME, UPLOAD_ATTR_VALUE = 'user.upload', b'1'  # how the uploader marks a file as up (uploader.py)
SEGMENT_RE = re.compile(r'^(.+)--(\d+)$')
BEFORE = 1  # segments before the bookmarked one that go up too
KEEP = 500  # bookmarked segments remembered


def bookmarks_path(root: str | None = None) -> str:
  return os.path.join(os.path.dirname(os.path.normpath(root or Paths.log_root())), 'bookmarked_segments.json')


def bookmarked(root: str | None = None) -> set[str]:
  try:
    with open(bookmarks_path(root)) as f:
      return set(json.load(f))
  except (OSError, ValueError, TypeError):
    return set()


def current_segment(root: str | None = None) -> str | None:
  """The segment being recorded: the newest segment folder."""
  root = root or Paths.log_root()
  best, best_t = None, -1.0
  try:
    names = os.listdir(root)
  except OSError:
    return None
  for name in names:
    if not SEGMENT_RE.match(name):
      continue
    try:
      t = os.path.getctime(os.path.join(root, name))
    except OSError:
      continue
    if t > best_t:
      best, best_t = name, t
  return best


def mark_current(root: str | None = None) -> list[str]:
  """Bookmark the segment being recorded (and BEFORE before it). Returns the segments marked."""
  seg = current_segment(root)
  if seg is None:
    return []
  m = SEGMENT_RE.match(seg)
  route, n = m.group(1), int(m.group(2))
  marked = [f"{route}--{i}" for i in range(max(0, n - BEFORE), n + 1)]
  keep = [s for s in _load(root) if s not in marked] + marked
  path = bookmarks_path(root)
  tmp = f"{path}.{os.getpid()}.tmp"
  try:
    with open(tmp, 'w') as f:
      json.dump(keep[-KEEP:], f)
    os.replace(tmp, path)
  except OSError:
    return []
  return marked


def _load(root: str | None) -> list[str]:
  try:
    with open(bookmarks_path(root)) as f:
      d = json.load(f)
    return [str(x) for x in d] if isinstance(d, list) else []
  except (OSError, ValueError, TypeError):
    return []


DRIVE_GAP_S = 300.0  # routes closer than this make one drive (openpilot starts a new route when it restarts)


def latest_drive(root: str | None = None) -> set[str]:
  """The routes of the most recent drive: the newest route, and the ones before it with less than DRIVE_GAP_S between
  one's end and the next's start."""
  root = root or Paths.log_root()
  spans: dict[str, list[float]] = {}
  try:
    names = os.listdir(root)
  except OSError:
    return set()
  for name in names:
    m = SEGMENT_RE.match(name)
    if not m:
      continue
    try:
      st = os.stat(os.path.join(root, name))
    except OSError:
      continue
    a, z = spans.setdefault(m.group(1), [st.st_ctime, st.st_mtime])
    spans[m.group(1)] = [min(a, st.st_ctime), max(z, st.st_mtime)]
  if not spans:
    return set()
  order = sorted(spans, key=lambda r: spans[r][0], reverse=True)  # the newest first
  drive = {order[0]}
  for newer, older in zip(order, order[1:], strict=False):
    if spans[newer][0] - spans[older][1] > DRIVE_GAP_S:
      break
    drive.add(older)
  return drive


def pending(root: str | None = None) -> list[str]:
  """Bookmarked segments of the most recent drive whose rlog is on the comma and not up yet (older drives' bookmarks
  aren't offered: only the latest drive's)."""
  root = root or Paths.log_root()
  drive = latest_drive(root)
  out = []
  for seg in sorted(s for s in bookmarked(root) if SEGMENT_RE.match(s) and SEGMENT_RE.match(s).group(1) in drive):
    for name in ('rlog.zst', 'rlog'):
      fn = os.path.join(root, seg, name)
      if not os.path.isfile(fn):
        continue
      try:
        up = os.getxattr(fn, UPLOAD_ATTR_NAME) == UPLOAD_ATTR_VALUE
      except OSError:
        up = False
      if not up:
        out.append(seg)
      break
  return out
