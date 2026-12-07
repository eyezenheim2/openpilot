#!/usr/bin/env python3
"""Restore calibration: put back the most recent finished calibration from the drive logs, after a reset, so it
doesn't have to be relearned by driving.

calibrationd writes its calibration (extrinsicsCalibration, 4 Hz; ~1 Hz in the qlog) into every drive's log. This looks
through the drives still on the comma, newest first, and takes the last calibration of the newest one that was
finished (calibrated, at least MIN_BLOCKS blocks), then saves it as CalibrationParams (what calibrationd starts from).
Only the camera calibration: the learned steering values (torque, steer ratio, delay) relearn by themselves.

Settings > Device > restore calibration, or over SSH:
  cd /data/openpilot && python3 -m openpilot.selfdrive.locationd.restore_calibration

Only right if the comma sits where it did on that drive: moved or re-mounted since, reset and let it relearn instead.
"""
import glob
import math
import os
import time
from dataclasses import dataclass

REALDATA = '/data/media/0/realdata'
MIN_BLOCKS = 10  # calibrationd's "calibrated" needs at least this many
MAX_SEGMENTS = 400  # newest first: enough for weeks of driving, and it stops at the first good one anyway


@dataclass
class Found:
  segment: str
  when: float  # the segment's time (mtime)
  blocks: int
  rpy_deg: list[float]
  height: list[float]
  event_bytes: bytes

  def summary(self) -> str:
    day = time.strftime('%b %-d %-I:%M %p', time.localtime(self.when))
    return f"{day}: pitch {self.rpy_deg[1]:.1f}°, yaw {self.rpy_deg[2]:.1f}°, {self.blocks} blocks"


def _qlog(d: str) -> str | None:
  for name in ('qlog.zst', 'qlog'):
    if os.path.exists(os.path.join(d, name)):
      return os.path.join(d, name)
  return None


def find_last_calibration(root: str = REALDATA, reader=None, max_segments: int = MAX_SEGMENTS,
                          car: str | None = None) -> Found | None:
  """The newest drive segment's last finished calibration, or None. car: only drives in that car (car_profiles.car_key);
  a segment whose log doesn't say which car counts."""
  from openpilot.cereal import log
  if reader is None:
    from openpilot.tools.lib.logreader import LogReader as reader
  segs = sorted((d for d in glob.glob(os.path.join(root, '*--*--*')) if os.path.isdir(d)), key=os.path.getmtime, reverse=True)
  for d in segs[:max_segments]:
    q = _qlog(d)
    if q is None:
      continue
    last, seg_car = None, None
    try:
      for m in reader(q):
        w = m.which()
        if w == 'extrinsicsCalibration':
          last = m
        elif car is not None and w == 'carParams' and seg_car is None:
          from openpilot.selfdrive.locationd.car_profiles import car_key
          seg_car = car_key(m.carParams.carVin, m.carParams.carFingerprint)
    except Exception:
      pass  # a cut-off log: use what was read
    if last is None or (car is not None and seg_car is not None and seg_car != car):
      continue
    c = last.extrinsicsCalibration
    if c.calStatus != log.ExtrinsicsCalibration.Status.calibrated or c.validBlocks < MIN_BLOCKS:
      continue
    return Found(os.path.basename(d), os.path.getmtime(d), int(c.validBlocks), [round(math.degrees(x), 2) for x in c.rpyCalib],
                 [round(h, 2) for h in c.height], last.as_builder().to_bytes())
  return None


def restore(params=None, root: str = REALDATA, cycle: bool = True, reader=None) -> Found | None:
  """Saves the found calibration as CalibrationParams; cycle: restart openpilot's onroad processes so it's used now."""
  if params is None:
    from openpilot.common.params import Params
    params = Params()
  car = None
  try:
    from openpilot.selfdrive.locationd.car_profiles import Profiles
    car = Profiles(params).active()  # the car the comma's in (car profiles): only its drives
  except Exception:
    pass
  found = find_last_calibration(root, reader=reader, car=car)
  if found is not None:
    params.put("CalibrationParams", found.event_bytes)
    if cycle:
      params.put_bool("OnroadCycleRequested", True)
  return found


def main() -> None:
  import warnings
  warnings.simplefilter("ignore")  # "Corrupted events detected": a drive's cut-off end, harmless here
  found = restore()
  if found is None:
    print("no finished calibration found in the drives on the comma")
  else:
    print(f"restored from {found.segment} ({found.summary()}), roll {found.rpy_deg[0]:.2f}°, height {found.height}")


if __name__ == "__main__":
  main()
