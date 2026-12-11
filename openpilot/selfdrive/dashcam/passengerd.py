#!/usr/bin/env python3
"""Passenger-side "car camping in your blind spot" warning at dusk and night, from the comma's driver camera's view of
the passenger windows. No AI model: a cheap check for headlights.

A car in the blind spot is a little behind, its headlights pointing at the passenger windows: in the driver camera's
picture, bright spots of real colour (not the camera's own pink infrared). Spots that never move (the comma's
infrared or the dash reflecting in the glass) are learned and left out. It can't fire in daylight (nothing is 3x
brighter than a bright window). When a light stays for CAMP_S seconds at MIN_MPH or more (streetlights, signs and
passing cars sweep past in a second or two), it writes a warning (WARN_PATH) that the drive narrator says ("Car on
your right.") and captions, once per car.

Not by day: YOLO missed half-hidden cars through the window (a dusk clip from the owner's car: <25% even with the
bigger YOLOX-Tiny), and "the window went steady" can't tell a car keeping pace from the door, pillar and distant
scenery that fill most of the window (a 40 mph clip). A USB side camera looking back is the way for daylight.

- PassengerCarWarning (developer settings), off by default. Warns only: never steers, brakes or blocks a lane change.
- The driver's side isn't covered: the driver sits between the camera and that window.
- Runs with the chestnut too: no model, a few ms a check.
- Tuning for another car or mount: WINDOW (the part of the picture that is the passenger window), LIGHT_*.
  `python -m openpilot.selfdrive.dashcam.passengerd scan dcamera.hevc` prints what it sees in a recorded drive.
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from openpilot.selfdrive.dashcam.stopsignd import FrameShrinker

PARAM = "PassengerCarWarning"
WARN_PATH = '/dev/shm/passenger_car.json'
STATUS_PATH = Path('/dev/shm/passenger_car_status.json')
WARN_FRESH_S = 3.0  # s a warning stays fresh for the narrator

CHECK_HZ = 2.0
DECODE_SIZE = (960, 600)  # the driver camera picture is shrunk to this first
WINDOW = (0.0, 0.10, 0.40, 0.75)  # x0, y0, x1, y1 as fractions of the picture: the passenger windows (the picture is
                                  # the camera's view of the cabin, so the passenger side is on the left of it; the
                                  # comma's own preview screen shows it mirrored, on the right)
LIGHT_MIN_LUM = 140  # a light: at least this bright (0-255)
LIGHT_VS_MEDIAN = 3.0  # and this many times brighter than the window around it (so never in daylight)
LIGHT_TINT = -10  # and not the camera's pink infrared: green no further than this below the red/blue average
LIGHT_MIN_PX = 6  # pixels of light (of the window at DECODE_SIZE) for a car's light, not a speck
FIXED_CELL = 8  # px: spots are learned on a grid this coarse
FIXED_TAU = 60.0  # s: how long a spot has to stay lit (while driving) to count as part of the car
FIXED_FRAC = 0.6  # lit this share of the time over FIXED_TAU: a fixed reflection, left out

MIN_MPH = 25.0  # slower than this (lights, traffic jams): a car beside you is normal, no warning
CAMP_S = 5.0  # s a car has to stay beside you
GAP_S = 1.5  # s a car can drop out of sight (a missed check) and still count as the same car staying
CLEAR_S = 3.0  # s with no car before the next one counts as new
REPEAT_S = 30.0  # s at least between two warnings
MS_TO_MPH = 2.237


class Lights:
  """Headlights in the passenger window at night: how many pixels of real-colour light there are, leaving out spots
  that stay lit for most of a minute while driving (the comma's own infrared, the dash, a sticker reflecting)."""

  def __init__(self):
    self.lit_avg: np.ndarray | None = None  # per grid cell: share of the time it was lit (FIXED_TAU average)

  def find(self, win: np.ndarray, dt: float) -> int:
    w = win.astype(np.float32)
    lum = w.mean(2)
    mask = (lum > max(LIGHT_MIN_LUM, float(np.median(lum)) * LIGHT_VS_MEDIAN)) & \
           (w[..., 1] - (w[..., 0] + w[..., 2]) / 2 > LIGHT_TINT)
    h, wd = mask.shape
    gh, gw = -(-h // FIXED_CELL), -(-wd // FIXED_CELL)
    padded = np.zeros((gh * FIXED_CELL, gw * FIXED_CELL), bool)
    padded[:h, :wd] = mask
    cells = padded.reshape(gh, FIXED_CELL, gw, FIXED_CELL).any(axis=(1, 3))
    if self.lit_avg is None or self.lit_avg.shape != cells.shape:
      self.lit_avg = np.zeros(cells.shape, np.float32)
    a = min(1.0, max(0.0, dt) / FIXED_TAU)
    self.lit_avg += a * (cells - self.lit_avg)
    fixed = np.repeat(np.repeat(self.lit_avg > FIXED_FRAC, FIXED_CELL, 0), FIXED_CELL, 1)[:h, :wd]
    return int((mask & ~fixed).sum())


def window_of(rgb: np.ndarray, window=WINDOW) -> np.ndarray:
  h, w = rgb.shape[:2]
  x0, y0, x1, y1 = window
  return np.ascontiguousarray(rgb[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)])


class Camper:
  """Decides when a car is camping beside you: in view for CAMP_S (gaps up to GAP_S, a missed check), the whole time at
  MIN_MPH or more. Lights flicking through (streetlights) never add up. Says so once per car, not again within REPEAT_S."""

  def __init__(self):
    self.start: float | None = None  # when this car was first seen
    self.last_seen = -1e9
    self.warned = False
    self.last_warn = -1e9

  def update(self, now: float, seen: bool, v_ego: float) -> bool:
    if v_ego * MS_TO_MPH < MIN_MPH:
      self.start, self.warned = None, False  # stopped or slow: start over
      if seen:
        self.last_seen = now
      return False
    gap = now - self.last_seen
    if seen:
      if self.start is None or gap > GAP_S:
        self.start = now  # the count starts: it has to stay in view (short gaps allowed) the whole CAMP_S
      if gap > CLEAR_S:
        self.warned = False  # gone a while: the next one is a new car
      self.last_seen = now
    elif gap > GAP_S:
      self.start = None
      if gap > CLEAR_S:
        self.warned = False
      return False
    if self.start is None or self.warned or now - self.start < CAMP_S or now - self.last_warn < REPEAT_S:
      return False
    self.warned, self.last_warn = True, now
    return True


def write_warning(now: float, kind: str, path: str = WARN_PATH) -> None:
  tmp = f"{path}.{os.getpid()}.tmp"
  try:
    with open(tmp, 'w') as f:
      json.dump({'time': now, 'id': f"{now:.1f}", 'kind': kind}, f)
    os.replace(tmp, path)
  except OSError:
    pass


def read_warning(now: float, path: str = WARN_PATH) -> dict | None:
  """The warning written in the last WARN_FRESH_S (time.monotonic): {'id', 'kind'}, else None."""
  try:
    with open(path) as f:
      w = json.load(f)
    if 0.0 <= now - float(w['time']) <= WARN_FRESH_S:
      return {'id': str(w['id']), 'kind': str(w.get('kind', 'car'))}
  except (OSError, ValueError, KeyError, TypeError):
    pass
  return None


def write_status(status: dict, path: Path = STATUS_PATH) -> None:
  try:
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(status))
    os.replace(tmp, path)
  except OSError:
    pass


def main() -> None:
  from msgq.visionipc import VisionIpcClient
  from openpilot.cereal import messaging
  from openpilot.cereal.visionipc import VisionStreamType
  from openpilot.common.swaglog import cloudlog

  sm = messaging.SubMaster(['carState'])
  try:
    os.nice(10)
  except Exception:
    pass
  client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_CABIN, True)
  shrink = FrameShrinker(DECODE_SIZE)
  camper, lights = Camper(), Lights()
  last_frame_id, mode, warnings, last_seen, last_check = -1, 'starting', 0, None, None
  cloudlog.info("passengerd: started")
  while True:
    t0 = time.monotonic()
    sm.update(0)
    v_ego = sm['carState'].vEgo
    seen = False
    if v_ego * MS_TO_MPH < MIN_MPH:
      mode = f'resting under {MIN_MPH:.0f} mph'
      camper.update(t0, False, v_ego)
      last_check = None
    elif not (client.is_connected() or client.connect(False)):
      mode = 'waiting for the driver camera'
    else:
      buf = client.recv(timeout_ms=100)
      if buf is not None and client.frame_id != last_frame_id:
        last_frame_id = client.frame_id
        win = window_of(shrink(buf))
        dt = 0.0 if last_check is None else min(2.0, t0 - last_check)
        last_check = t0
        px = lights.find(win, dt)
        seen = px >= LIGHT_MIN_PX
        mode = f'watching for headlights: {px} px of light'
        if seen:
          last_seen = {'time': time.time(), 'kind': 'headlights', 'light_px': px}  # noqa: TID251  (wall clock, for reading the status)
        if camper.update(t0, seen, v_ego):
          warnings += 1
          write_warning(time.monotonic(), 'headlights')
          cloudlog.info(f"passengerd: car camping on the right ({warnings} this drive)")
    write_status({'mode': mode, 'seen_now': seen, 'last_seen': last_seen, 'warnings': warnings})
    time.sleep(max(0.0, 1.0 / CHECK_HZ - (time.monotonic() - t0)))


def scan(video: str, every: float = 0.5, window=WINDOW) -> list[tuple[float, bool, str]]:
  """What it sees in a recorded driver-camera video (dcamera.hevc), every `every` s, as if driving at speed the whole
  time. Prints and returns (time, seen, what)."""
  import subprocess
  w, h = DECODE_SIZE
  raw = subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', video, '-vf', f'fps={1 / every},scale={w}:{h}', '-f',
                        'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True, check=True).stdout
  lights, rows = Lights(), []
  for i, f in enumerate(np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)):
    win = window_of(f, window)
    px = lights.find(win, every)
    seen = px >= LIGHT_MIN_PX
    what = f'{px} px light' + ('  <- car' if seen else '')
    rows.append((i * every, seen, what))
    print(f'{i * every:7.1f}s  {what}')
  return rows


if __name__ == "__main__":
  if len(sys.argv) > 2 and sys.argv[1] == 'scan':
    scan(sys.argv[2])
  else:
    main()
