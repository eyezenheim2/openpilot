#!/usr/bin/env python3
"""Black box clips and photos to Google Drive while parked (blackbox_syncd, offroad only).

The black box itself (blackboxd) only runs on a drive, and on the road the comma usually has no internet, so its clips
wait in the outbox (/data/media/0/blackbox/outbox). Once parked (at home, on Wi-Fi), this sends them up: right away,
then every SYNC_RETRY_S while any wait. Nothing waiting, nothing to do: it only looks at the outbox folder. It uses the
same DriveSync as blackboxd (the dashcam's rclone sign-in and its "google drive" switch), never both at once (one runs
onroad, this one offroad).
"""
import time

from openpilot.selfdrive.blackbox.blackbox import SYNC_RETRY_S, DriveSync


def run_once(drive: DriveSync) -> bool:
  """One look: sends what waits. True when nothing is left."""
  return drive.send() if drive.waiting() else True


def main(drive: DriveSync | None = None, sleep=time.sleep, rounds: int | None = None) -> None:
  from openpilot.common.swaglog import cloudlog
  drive = drive or DriveSync()
  n = 0
  while rounds is None or n < rounds:
    n += 1
    try:
      before = drive.waiting()
      if before and run_once(drive):
        cloudlog.event("blackbox: sent while parked", files=before)
    except Exception as e:
      cloudlog.warning(f"blackbox sync: {e}")
    sleep(SYNC_RETRY_S)


if __name__ == "__main__":
  main()
