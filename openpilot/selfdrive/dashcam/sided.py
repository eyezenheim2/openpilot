#!/usr/bin/env python3
"""Right blind spot from the USB right side camera, at night: headlights that keep up with the car in the next lane, or are
right beside it (night_cars.py, NIGHT_HZ times a second). Street lights slide back and don't count.

**By day it doesn't check anything.** YOLO did (Dec 15 to Dec 31 2026), but it rested while the chestnut (big model) was
on and needed a model file and onnxruntime. Taken out, the driver's ask; a daytime check that needs neither comes once
there are daytime side camera recordings to build and test it on.

The frames come from blindspotd: while the SideCarWarning switch is on, it drops the right camera's newest JPEG (or the
only camera's, when one unnamed camera is plugged in: side_rec.pick_role) at FRAME_PATH a few times a second.

A car counts as soon as night_cars says so (it has followed its headlights for a while already), until HOLD_S without
one. Then:
- **Right blinker on** with a car there: "Car on your right." right away, once per signal. Not below BLINKER_MPH, but
  headlights only count at night_cars.MIN_MPH or more, so that's the speed that matters.
- **Camping**: a car staying beside you 5 s at 25 mph or more (passengerd.Camper): the same warning, once per car.
The warning goes in passengerd's note (passengerd.WARN_PATH), which the drive narrator says and captions.

Warns only: never steers, brakes or blocks a lane change. It never says the lane is clear.
"""
import json
import os
import time
from pathlib import Path

import numpy as np

from openpilot.selfdrive.dashcam import night_cars, passengerd
from openpilot.selfdrive.dashcam.stopsignd import decode_jpeg, read_frame

PARAM = "SideCarWarning"
FRAME_PATH = Path('/dev/shm/side_right.jpg')  # written by blindspotd while PARAM is on
STATUS_PATH = Path('/dev/shm/side_car_status.json')
FRAME_HZ = 5.0  # blindspotd drops frames this often
CHECK_HZ = 2.0  # by day: only looks whether it has got dark
NIGHT_HZ = FRAME_HZ  # headlights are followed from picture to picture: every one (32 ms each on the 3X)
NIGHT_HOLD_S = 20.0  # s after the last dark picture it's still night: headlights right beside light up the whole picture
FRAME_MAX_AGE = 1.0  # s: an older frame means the camera's unplugged or the recorder stopped
DECODE_SIZE = (640, 360)  # 720p shrunk by JPEG draft mode; what night_cars is tuned on
MIN_BRIGHTNESS = passengerd.MIN_BRIGHTNESS  # darker than this: night
HOLD_S = 1.0  # s a car stays counted after its last sighting (a missed check)
BLINKER_MPH = 10.0  # slower (parking lots, turns at lights): no blinker warning. Was 15: the 10:45 merge was at 13-16
BLINKER_RESET_S = 2.0  # s the blinker has to be off before the next signal counts as new (it flashes)
MS_TO_MPH = passengerd.MS_TO_MPH


class Presence:
  """A car's there: from its first sighting until HOLD_S without one."""

  def __init__(self):
    self.last_seen = -1e9

  def update(self, now: float, seen: bool) -> bool:
    if seen:
      self.last_seen = now
    return now - self.last_seen <= HOLD_S


class BlinkerWarn:
  """The right blinker with a car there: warn once per signal, right away (BLINKER_MPH or more)."""

  def __init__(self):
    self.warned = False
    self.off_since: float | None = None

  def update(self, now: float, present: bool, right_blinker: bool, v_ego: float) -> bool:
    if not right_blinker:
      self.off_since = now if self.off_since is None else self.off_since
      if now - self.off_since >= BLINKER_RESET_S:
        self.warned = False
      return False
    self.off_since = None
    if self.warned or not present or v_ego * MS_TO_MPH < BLINKER_MPH:
      return False
    self.warned = True
    return True


class Night:
  """Dark out, until NIGHT_HOLD_S without a dark picture."""

  def __init__(self):
    self.last_dark = -1e9

  def update(self, now: float, win: np.ndarray) -> bool:
    if float(win.mean()) < MIN_BRIGHTNESS:
      self.last_dark = now
    return now - self.last_dark <= NIGHT_HOLD_S


def write_status(status: dict, path: Path = STATUS_PATH) -> None:
  try:
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(status))
    os.replace(tmp, path)
  except OSError:
    pass


def main() -> None:
  from openpilot.cereal import messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog

  params = Params()
  sm = messaging.SubMaster(['carState'])
  try:
    os.nice(10)
  except Exception:
    pass
  presence, blinker, camper = Presence(), BlinkerWarn(), passengerd.Camper()
  night, headlights, dark = Night(), night_cars.NightCars(), False
  last_mtime, mode, warnings, last_seen, last_warn = 0, 'starting', 0, None, None
  cloudlog.info("sided: started")
  while True:
    t0 = time.monotonic()
    sm.update(0)
    cs = sm['carState']
    jpeg, last_mtime, live = read_frame(FRAME_PATH, last_mtime, time.time(), FRAME_MAX_AGE)  # noqa: TID251
    seen = False
    if not live:
      mode = 'waiting for the right camera'
    elif jpeg is not None:
      try:
        win = decode_jpeg(jpeg, DECODE_SIZE)
        mph = cs.vEgo * MS_TO_MPH
        dark = night.update(t0, win)
        if dark:
          seen = headlights.update(win, t0, mph)
          mode = 'night: watching for headlights' if mph >= night_cars.MIN_MPH else 'night: too slow to tell headlights'
        else:
          mode = 'day: not checking (night only)'
        if seen:
          last_seen = {'time': time.time(), 'kind': 'headlights'}  # noqa: TID251  (wall clock, for reading)
      except Exception as e:
        cloudlog.error(f"sided: check failed: {e}")
    present = presence.update(t0, seen)
    why = None
    if blinker.update(t0, present, bool(cs.rightBlinker), cs.vEgo):
      why = 'blinker'
    elif camper.update(t0, seen, cs.vEgo):
      why = 'camping'
    if why:
      warnings += 1
      passengerd.write_warning(time.monotonic(), 'headlights')
      last_warn = {'time': time.time(), 'why': why}  # noqa: TID251
      cloudlog.info(f"sided: car on the right ({why}, {warnings} this drive)")
    write_status({'mode': mode, 'seen_now': seen, 'present': present, 'last_seen': last_seen, 'warnings': warnings,
                  'last_warning': last_warn})
    time.sleep(max(0.0, 1.0 / (NIGHT_HZ if dark and live else CHECK_HZ) - (time.monotonic() - t0)))


if __name__ == "__main__":
  main()
