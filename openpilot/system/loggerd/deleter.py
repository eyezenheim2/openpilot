#!/usr/bin/env python3
import os
import time
import shutil
import threading
from pathlib import Path
from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog
from openpilot.system.loggerd.config import get_available_bytes, get_available_percent
from openpilot.system.loggerd.uploader import listdir_by_creation
from openpilot.system.loggerd.xattr_cache import getxattr
from openpilot.selfdrive.dashcam import sentry_rec

MIN_BYTES = 5 * 1024 * 1024 * 1024
MIN_PERCENT = 10

DELETE_LAST = ['boot', 'crash']

PRESERVE_ATTR_NAME = 'user.preserve'
PRESERVE_ATTR_VALUE = b'1'
PRESERVE_COUNT = 5


def has_preserve_xattr(d: str) -> bool:
  return getxattr(os.path.join(Paths.log_root(), d), PRESERVE_ATTR_NAME) == PRESERVE_ATTR_VALUE


def get_preserved_segments(dirs_by_creation: list[str]) -> set[str]:
  # skip deleting most recent N preserved segments (and their prior segment)
  preserved = set()
  for n, d in enumerate(filter(has_preserve_xattr, reversed(dirs_by_creation))):
    if n == PRESERVE_COUNT:
      break
    date_str, _, seg_str = d.rpartition("--")

    # ignore non-segment directories
    if not date_str:
      continue
    try:
      seg_num = int(seg_str)
    except ValueError:
      continue

    # preserve segment and two prior
    for _seg_num in range(max(0, seg_num - 2), seg_num + 1):
      preserved.add(f"{date_str}--{_seg_num}")

  return preserved


def oldest_dir_time(dirs: list[str]) -> float | None:
  times = []
  for d in dirs:
    if not sentry_rec.is_segment(Path(d)):
      continue  # boot, crash: not drives
    try:
      times.append(os.path.getmtime(os.path.join(Paths.log_root(), d)))
    except OSError:
      pass
  return min(times) if times else None


def delete_sentry_first(dirs: list[str]) -> str | None:
  """Home sentry minutes (/data/media/0/sentry) are freed oldest first too, when older than every realdata folder."""
  try:
    name = sentry_rec.delete_oldest_if_older(oldest_dir_time(dirs), sentry_rec.SENTRY_DIR)
  except OSError:
    cloudlog.exception("issue deleting a sentry minute")
    return None
  if name:
    cloudlog.info(f"deleting sentry minute {name}")
  return name


def free_sd_card() -> str | None:
  """SD card low on space: its oldest home sentry minute goes first (if older than its oldest drive folder)."""
  ext = Path(Paths.log_root_external())
  try:
    if not ext.is_mount():
      return None
  except OSError:
    return None
  out_of_bytes = get_available_bytes(default=MIN_BYTES + 1, path_type="external") < MIN_BYTES
  out_of_percent = get_available_percent(default=MIN_PERCENT + 1, path_type="external") < MIN_PERCENT
  if not (out_of_bytes or out_of_percent):
    return None
  times = []
  for d in os.listdir(ext):
    if sentry_rec.is_segment(ext / d) and (ext / d).is_dir():  # drive folders only (not sentry, lost+found)
      try:
        times.append((ext / d).stat().st_mtime)
      except OSError:
        pass
  try:
    name = sentry_rec.delete_oldest_if_older(min(times, default=None), ext / sentry_rec.SD_SENTRY)
  except OSError:
    cloudlog.exception("issue deleting an SD card sentry minute")
    return None
  if name:
    cloudlog.warning(f"deleting SD card sentry minute {name}")
  return name


def deleter_step() -> tuple[bool, str | None]:
  out_of_bytes = get_available_bytes(default=MIN_BYTES + 1) < MIN_BYTES
  out_of_percent = get_available_percent(default=MIN_PERCENT + 1) < MIN_PERCENT
  out_of_space = out_of_percent or out_of_bytes
  if not out_of_space:
    return False, None

  dirs = listdir_by_creation(Paths.log_root())
  sentry = delete_sentry_first(dirs)
  if sentry:
    return True, sentry
  preserved_dirs = get_preserved_segments(dirs)

  # remove the earliest directory we can
  for delete_dir in sorted(dirs, key=lambda d: (d in DELETE_LAST, d in preserved_dirs)):
    delete_path = os.path.join(Paths.log_root(), delete_dir)

    if any(name.endswith(".lock") for name in os.listdir(delete_path)):
      continue

    try:
      cloudlog.info(f"deleting {delete_path}")
      shutil.rmtree(delete_path)
      return True, delete_path
    except OSError:
      cloudlog.exception(f"issue deleting {delete_path}")
  return True, None


def deleter_thread(exit_event: threading.Event):
  while not exit_event.is_set():
    if free_sd_card():
      exit_event.wait(.1)
      continue
    out_of_bytes = get_available_bytes(default=MIN_BYTES + 1) < MIN_BYTES
    out_of_percent = get_available_percent(default=MIN_PERCENT + 1) < MIN_PERCENT

    if out_of_percent or out_of_bytes:
      dirs = listdir_by_creation(Paths.log_root())
      if delete_sentry_first(dirs):
        exit_event.wait(.1)
        continue
      preserved_dirs = get_preserved_segments(dirs)

      # remove the earliest directory we can
      for delete_dir in sorted(dirs, key=lambda d: (d in DELETE_LAST, d in preserved_dirs)):
        delete_path = os.path.join(Paths.log_root(), delete_dir)

        if any(name.endswith(".lock") for name in os.listdir(delete_path)):
          continue

        if Path(Paths.log_root_external()).is_mount():
          out_of_bytes_external = get_available_bytes(default=MIN_BYTES + 1, path_type="external") < MIN_BYTES
          out_of_percent_external = get_available_percent(default=MIN_PERCENT + 1, path_type="external") < MIN_PERCENT

          if out_of_percent_external or out_of_bytes_external:
            dirs_external = [d for d in listdir_by_creation(Paths.log_root_external()) if d != sentry_rec.SD_SENTRY]

            # remove the earliest external directory we can
            for delete_dir_external in sorted(dirs_external):
              delete_path_external = os.path.join(Paths.log_root_external(), delete_dir_external)
              try:
                cloudlog.warning(f"deleting {delete_path_external}")
                shutil.rmtree(delete_path_external)
                break
              except OSError:
                cloudlog.exception(f"issue deleting {delete_path_external}")

          # move directory from internal to external
          path_external = os.path.join(Paths.log_root_external(), delete_dir)
          try:
            cloudlog.warning(f"moving {delete_path} to {path_external}")
            start = time.monotonic()
            shutil.move(delete_path, path_external)
            cloudlog.warning(f"moved {delete_path} to {path_external} in {time.monotonic() - start:.2f}s")
            break
          except Exception:
            cloudlog.error(f"issue moving {delete_path} to {path_external}")
            try:
              cloudlog.warning(f"deleting {delete_path}")
              shutil.rmtree(delete_path)
              break
            except OSError:
              cloudlog.exception(f"issue deleting {delete_path}")
          continue

        try:
          cloudlog.info(f"deleting {delete_path}")
          shutil.rmtree(delete_path)
          break
        except OSError:
          cloudlog.exception(f"issue deleting {delete_path}")
      exit_event.wait(.1)
    else:
      exit_event.wait(30)


def main():
  deleter_thread(threading.Event())


if __name__ == "__main__":
  main()
