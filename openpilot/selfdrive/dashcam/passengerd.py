#!/usr/bin/env python3
"""Passenger-side "car camping in your blind spot" warning, from the comma's driver camera.

The driver camera's wide view looks across the cabin and out the passenger windows, so the lane on the right shows
there. Twice a second it looks at that part of the picture:
- when there's light to see: YOLOX-Nano (the same model as stopsignd / pedestrians.py) for a car, truck, bus or
  motorcycle close by
- always (it can only fire when the window is dark around a light: dusk and night): headlights. A car in the blind spot is a little behind, its headlights
  pointing at the passenger windows: bright spots of real colour (not the camera's pink infrared). Spots that never
  move (the comma's own infrared or the dash reflecting in the glass) are learned and left out (Lights).
When one stays for CAMP_S seconds at MIN_MPH or more (streetlights, signs and parked cars sweep past in under a
second), it writes a warning (WARN_PATH) that the drive narrator says ("Car on your right.") and captions, once per car.

- PassengerCarWarning (developer settings), off by default. Warns only: never steers, brakes or blocks a lane change.
- The driver's side isn't covered: the driver sits between the camera and that window.
- Day and night (see above). Headlights need a car's lights on, which they are at night.
- YOLO rests while the chestnut (big model) is on, like stopsignd; the headlight check keeps going.
- Tuning for another car or mount: WINDOW (the part of the picture that is the passenger window), MIN_BOX_H, LIGHT_*.
  `python -m openpilot.selfdrive.dashcam.passengerd scan dcamera.hevc` prints what it sees in a recorded drive.
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from openpilot.selfdrive.dashcam import pedestrians
from openpilot.selfdrive.dashcam.stopsignd import FrameShrinker, small_model

PARAM = "PassengerCarWarning"
WARN_PATH = '/dev/shm/passenger_car.json'
STATUS_PATH = Path('/dev/shm/passenger_car_status.json')
WARN_FRESH_S = 3.0  # s a warning stays fresh for the narrator

CHECK_HZ = 2.0
THREADS = 1  # stopsignd and openpilot keep the rest
DECODE_SIZE = (960, 600)  # the driver camera picture is shrunk to this first
WINDOW = (0.0, 0.10, 0.40, 0.75)  # x0, y0, x1, y1 as fractions of the picture: the passenger windows (the picture is
                                  # the camera's view of the cabin, so the passenger side is on the left of it)
VEHICLES = {2: 'car', 3: 'motorcycle', 5: 'bus', 7: 'truck'}  # COCO ids
MIN_SCORE = 0.5  # below this it also boxes the car's own window frame
MAX_BOX_AREA = 0.7  # a box this big (of the window area) is the car's own window frame; a car right beside fills ~0.4
MIN_BOX_H = 0.14  # a box at least this tall (of the window height) is in the next lane, not across the road
MIN_BRIGHTNESS = 35  # mean of the window part (0-255): darker than this is night: headlights, not YOLO
LIGHT_MIN_LUM = 140  # a light: at least this bright (0-255)
LIGHT_VS_MEDIAN = 3.0  # and this many times brighter than the window around it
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


def find_vehicles(out: np.ndarray, ratio: float, w: int, h: int, min_score: float = MIN_SCORE, max_area: float = MAX_BOX_AREA,
                  min_h: float = MIN_BOX_H) -> list[tuple[str, float, tuple[int, int, int, int]]]:
  """YOLOX's raw output (3549 x 85) for the window picture (w x h) -> [(kind, score, box)] close beside the car.
  (sided.py, the USB side camera, uses it with its own limits.)"""
  xy = (out[:, :2] + pedestrians.GRID) * pedestrians.STRIDE
  wh = np.exp(np.clip(out[:, 2:4], -10, 10)) * pedestrians.STRIDE
  scores = out[:, 4:5] * out[:, 5:]
  found = []
  for cid, name in VEHICLES.items():
    s = scores[:, cid]
    keep = np.where(s >= min_score)[0]
    if not len(keep):
      continue
    boxes = np.concatenate((xy[keep] - wh[keep] / 2, xy[keep] + wh[keep] / 2), 1) / ratio
    for i in pedestrians._nms(boxes, s[keep]):
      x0, y0, x1, y1 = boxes[i]
      bw, bh = max(0.0, x1 - x0), max(0.0, y1 - y0)
      if bw * bh > max_area * w * h or bh < min_h * h:
        continue
      found.append((name, float(s[keep][i]), (int(x0), int(y0), int(x1), int(y1))))
  return sorted(found, key=lambda f: -f[1])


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


class Detector:
  def __init__(self, path: Path = pedestrians.MODEL_PATH, threads: int = THREADS):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    self.sess = ort.InferenceSession(str(path), opts, providers=['CPUExecutionProvider'])
    self.input = self.sess.get_inputs()[0].name

  def detect(self, win: np.ndarray):
    x, r = pedestrians.letterbox(win)
    out = self.sess.run(None, {self.input: x})[0][0]
    return find_vehicles(out, r, win.shape[1], win.shape[0])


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
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog

  params = Params()
  sm = messaging.SubMaster(['carState'])
  try:
    os.nice(10)
  except Exception:
    pass
  client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_CABIN, True)
  shrink = FrameShrinker(DECODE_SIZE)
  camper = Camper()
  lights = Lights()
  last_check = None
  det, next_try, next_params, small = None, 0.0, 0.0, False
  last_frame_id, mode, warnings, last_seen = -1, 'starting', 0, None
  cloudlog.info("passengerd: started")
  while True:
    t0 = time.monotonic()
    sm.update(0)
    if t0 >= next_params:
      small = small_model(params)
      next_params = t0 + 2.0
    v_ego = sm['carState'].vEgo
    seen = False
    if small and det is None and t0 >= next_try:  # YOLO is for the small model only; the headlight check always runs
      try:
        det = Detector()
        cloudlog.info("passengerd: model loaded")
      except Exception as e:
        cloudlog.error(f"passengerd: no detector: {e}")
        next_try = t0 + 30.0
    if v_ego * MS_TO_MPH < MIN_MPH:
      mode = f'resting under {MIN_MPH:.0f} mph'
      camper.update(t0, False, v_ego)
    elif not (client.is_connected() or client.connect(False)):
      mode = 'waiting for the driver camera'
    else:
      buf = client.recv(timeout_ms=100)
      if buf is not None and client.frame_id != last_frame_id:
        last_frame_id = client.frame_id
        win = window_of(shrink(buf))
        dt = 0.0 if last_check is None else min(2.0, t0 - last_check)
        last_check = t0
        # lights every check (cheap; in daylight nothing is 3x brighter than the window, so it can't fire), YOLO when
        # there's light enough to see a car: dusk gets both
        px = lights.find(win, dt)
        found = []
        if float(win.mean()) < MIN_BRIGHTNESS:
          mode = 'night: watching for headlights'
        elif not small or det is None:
          mode = 'day: YOLO off (chestnut on)' if not small else 'day: YOLO not loaded'
        else:
          mode = 'day: checking the passenger window'
          try:
            found = det.detect(win)
          except Exception as e:
            cloudlog.error(f"passengerd: detect failed: {e}")
        seen = bool(found) or px >= LIGHT_MIN_PX
        kind, score = (found[0][0], round(found[0][1], 2)) if found else ('headlights', float(px))
        if seen:
          last_seen = {'time': time.time(), 'kind': kind, 'score': score}  # noqa: TID251  (wall clock, for reading the status)
        if camper.update(t0, seen, v_ego):
          warnings += 1
          write_warning(time.monotonic(), kind)
          cloudlog.info(f"passengerd: {kind} camping on the right ({warnings} this drive)")
    write_status({'mode': mode, 'seen_now': seen, 'last_seen': last_seen, 'warnings': warnings})
    time.sleep(max(0.0, 1.0 / CHECK_HZ - (time.monotonic() - t0)))


def scan(video: str, every: float = 0.5) -> None:
  """What it sees in a recorded driver-camera video (dcamera.hevc), every `every` s."""
  import subprocess
  w, h = DECODE_SIZE
  raw = subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', video, '-vf', f'fps={1 / every},scale={w}:{h}', '-f',
                        'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True, check=True).stdout
  det, lights = Detector(threads=2), Lights()
  for i, f in enumerate(np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)):
    win = window_of(f)
    px = lights.find(win, every)
    night = win.mean() < MIN_BRIGHTNESS
    found = [] if night else det.detect(win)
    seen = [f'{k} {int(s * 100)}%' for k, s, _ in found] + ([f'light {px} px'] if px >= LIGHT_MIN_PX else [])
    print(f'{i * every:7.1f}s  {"night" if night else "day  "}: ' + (', '.join(seen) or '-'))


if __name__ == "__main__":
  if len(sys.argv) > 2 and sys.argv[1] == 'scan':
    scan(sys.argv[2])
  else:
    main()
