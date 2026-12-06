"""Bookmarked segments: their full logs (rlog) go up to comma connect on their own, like the qlogs.

Pressing the bookmark on the driving screen marks the segment being recorded and the one before it (what was
bookmarked usually started a little earlier) in bookmarked_segments.json next to the logs; the uploader sends
those segments' rlogs after the qlogs. Without a bookmark, rlogs still go up only when asked for from comma connect.
"""
import json
import os
import re

from openpilot.common.hardware.hw import Paths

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
