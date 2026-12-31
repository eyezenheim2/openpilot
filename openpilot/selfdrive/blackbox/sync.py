#!/usr/bin/env python3
"""Black box clips and photos to Google Drive while parked (blackbox_syncd, offroad only).

The black box itself (blackboxd) only runs on a drive, and on the road the comma usually has no internet, so its clips
wait in the outbox (/data/media/0/blackbox/outbox). Once parked (at home, on Wi-Fi), this sends them up: right away,
then every SYNC_RETRY_S while any wait. Nothing waiting, nothing to do: it only looks at the outbox folder. It uses the
same DriveSync as blackboxd (the dashcam's rclone sign-in and its "google drive" switch), never both at once (one runs
onroad, this one offroad).

Crash reports go up too: any process that crashed on the road left its traceback in /data/media/0/blackbox/crashes
(manager/process.py save_crash); they go to Comma-Blackbox/crashes/<day>/ in Drive.
"""
import time

from openpilot.selfdrive.blackbox.blackbox import CRASH_DIR, REMOTE_FOLDER, SYNC_RETRY_S, DriveSync


def run_once(drive: DriveSync) -> bool:
  """One look: sends what waits. True when nothing is left."""
  return drive.send() if drive.waiting() else True


def main(drive: DriveSync | None = None, sleep=time.sleep, rounds: int | None = None, crashes: DriveSync | None = None) -> None:
  from openpilot.common.swaglog import cloudlog
  drive = drive or DriveSync()
  crashes = crashes or DriveSync(outbox=CRASH_DIR, remote_folder=f"{REMOTE_FOLDER}/crashes", kinds=('.txt',))
  n = 0
  while rounds is None or n < rounds:
    n += 1
    for box, what in ((drive, "clips"), (crashes, "crash reports")):
      try:
        before = box.waiting()
        if before and run_once(box):
          cloudlog.event(f"blackbox: {what} sent while parked", files=before)
      except Exception as e:
        cloudlog.warning(f"blackbox sync ({what}): {e}")
    sleep(SYNC_RETRY_S)


if __name__ == "__main__":
  main()
