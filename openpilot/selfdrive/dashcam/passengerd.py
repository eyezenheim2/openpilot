#!/usr/bin/env python3
"""Passenger-side "car camping in your blind spot" warning, from the comma's driver camera.

The driver camera's wide view looks across the cabin and out the passenger windows, so the lane on the right shows
there. Twice a second this runs YOLOX-Nano (the same model as stopsignd / pedestrians.py) on that part of the picture.
When a car, truck, bus or motorcycle stays close beside the car for CAMP_S seconds at MIN_MPH or more, it writes a
warning (WARN_PATH) that the drive narrator says ("Car on your right.") and captions, once per car.

- PassengerCarWarning (developer settings), off by default. Warns only: never steers, brakes or blocks a lane change.
- The driver's side isn't covered: the driver sits between the camera and that window.
- Daytime: at night the windows go dark in the driver camera's picture and it rests (too dark to check).
- Rests too while the chestnut (big model) is on, like stopsignd.
- Tuning for another car or mount: WINDOW (the part of the picture that is the passenger window), MIN_BOX_H.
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
MAX_BOX_AREA = 0.25  # a box this big (of the window area) is the car's own interior, not a car outside
MIN_BOX_H = 0.14  # a box at least this tall (of the window height) is in the next lane, not across the road
MIN_BRIGHTNESS = 35  # mean of the window part (0-255): darker than this and there's nothing to see (night)

MIN_MPH = 25.0  # slower than this (lights, traffic jams): a car beside you is normal, no warning
CAMP_S = 5.0  # s a car has to stay beside you
GAP_S = 1.5  # s a car can drop out of sight (a missed check) and still count as the same car staying
CLEAR_S = 3.0  # s with no car before the next one counts as new
REPEAT_S = 30.0  # s at least between two warnings
MS_TO_MPH = 2.237


def find_vehicles(out: np.ndarray, ratio: float, w: int, h: int) -> list[tuple[str, float, tuple[int, int, int, int]]]:
  """YOLOX's raw output (3549 x 85) for the window picture (w x h) -> [(kind, score, box)] close beside the car."""
  xy = (out[:, :2] + pedestrians.GRID) * pedestrians.STRIDE
  wh = np.exp(np.clip(out[:, 2:4], -10, 10)) * pedestrians.STRIDE
  scores = out[:, 4:5] * out[:, 5:]
  found = []
  for cid, name in VEHICLES.items():
    s = scores[:, cid]
    keep = np.where(s >= MIN_SCORE)[0]
    if not len(keep):
      continue
    boxes = np.concatenate((xy[keep] - wh[keep] / 2, xy[keep] + wh[keep] / 2), 1) / ratio
    for i in pedestrians._nms(boxes, s[keep]):
      x0, y0, x1, y1 = boxes[i]
      bw, bh = max(0.0, x1 - x0), max(0.0, y1 - y0)
      if bw * bh > MAX_BOX_AREA * w * h or bh < MIN_BOX_H * h:
        continue
      found.append((name, float(s[keep][i]), (int(x0), int(y0), int(x1), int(y1))))
  return sorted(found, key=lambda f: -f[1])


def window_of(rgb: np.ndarray, window=WINDOW) -> np.ndarray:
  h, w = rgb.shape[:2]
  x0, y0, x1, y1 = window
  return np.ascontiguousarray(rgb[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)])


class Camper:
  """Decides when a car is camping beside you: seen (with short gaps) for CAMP_S, the whole time at MIN_MPH or
  more. Says so once per car, and not again within REPEAT_S."""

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
    if seen:
      if self.start is None or now - self.last_seen > CLEAR_S:
        self.start, self.warned = now, False  # a new car
      self.last_seen = now
    elif self.start is not None and now - self.last_seen > GAP_S:
      if now - self.last_seen > CLEAR_S:
        self.start, self.warned = None, False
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
    if not small:
      mode = 'chestnut (big model): off'
    elif det is None:
      if t0 >= next_try:
        try:
          det = Detector()
          cloudlog.info("passengerd: model loaded")
        except Exception as e:
          mode, next_try = f'no detector: {e}'[:120], t0 + 30.0
    elif v_ego * MS_TO_MPH < MIN_MPH:
      mode = f'resting under {MIN_MPH:.0f} mph'
      camper.update(t0, False, v_ego)
    elif not (client.is_connected() or client.connect(False)):
      mode = 'waiting for the driver camera'
    else:
      buf = client.recv(timeout_ms=100)
      if buf is not None and client.frame_id != last_frame_id:
        last_frame_id = client.frame_id
        win = window_of(shrink(buf))
        if float(win.mean()) < MIN_BRIGHTNESS:
          mode = 'too dark to see out'
        else:
          mode = 'checking the passenger window'
          try:
            found = det.detect(win)
          except Exception as e:
            found = []
            cloudlog.error(f"passengerd: detect failed: {e}")
          seen = bool(found)
          if found:
            last_seen = {'time': time.time(), 'kind': found[0][0], 'score': round(found[0][1], 2)}  # noqa: TID251  (wall clock, for reading the status)
          if camper.update(t0, seen, v_ego):
            warnings += 1
            write_warning(time.monotonic(), found[0][0] if found else 'car')
            cloudlog.info(f"passengerd: car camping on the right ({warnings} this drive)")
    write_status({'mode': mode, 'seen_now': seen, 'last_seen': last_seen, 'warnings': warnings})
    time.sleep(max(0.0, 1.0 / CHECK_HZ - (time.monotonic() - t0)))


def scan(video: str, every: float = 0.5) -> None:
  """What it sees in a recorded driver-camera video (dcamera.hevc), every `every` s."""
  import subprocess
  w, h = DECODE_SIZE
  raw = subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', video, '-vf', f'fps={1 / every},scale={w}:{h}', '-f',
                        'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True, check=True).stdout
  det = Detector(threads=2)
  for i, f in enumerate(np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)):
    win = window_of(f)
    found = [] if win.mean() < MIN_BRIGHTNESS else det.detect(win)
    print(f'{i * every:7.1f}s  ' + ('too dark' if win.mean() < MIN_BRIGHTNESS else
                                     ', '.join(f'{k} {int(s * 100)}%' for k, s, _ in found) or '-'))


if __name__ == "__main__":
  if len(sys.argv) > 2 and sys.argv[1] == 'scan':
    scan(sys.argv[2])
  else:
    main()
