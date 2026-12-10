#!/usr/bin/env python3
"""Stop signs seen by the external USB front camera (YOLO), to confirm stop-line assist's stop-sign stops on a car
whose own Traffic Sign Recognition doesn't report stop signs (only speed limits).

Experiment, branch front_camera_yolo. Only with the small model: the comma's one USB-C port has the front camera on
it instead of the chestnut, so while a chestnut is loading or running this checks nothing and sends nothing.

- the recorder (blindspotd) drops the front camera's newest JPEG into /dev/shm (FRAME_PATH) a few times a second
  while YoloStopSign is on: the front camera (cameras set front <port>), or the only camera plugged in
- this runs YOLOX-Nano (the pedestrian detector's model, pedestrians.py: COCO, class 11 is a stop sign) on it with
  onnxruntime, CHECK_HZ times a second on two CPU threads
- each checked frame is one message on customReservedRawData2: bytes (YOLO_VERSION, stop 0/1, score %, box height px / 4)
- stop_line_assist.py takes a stop there like the car's own sign recognition: it only *confirms* a rolling stop the
  driving model already plans (slowing below ~2.6 m/s within 35 m). It never starts a stop by itself, only adds
  braking, and gas or disengaging cancels it as before.

A stop sign counts when it's at least MIN_SCORE sure and big enough to be close (MIN_BOX_FRAC of the picture's
height: ~18 px at 720p, roughly 35-40 m away), seen in HITS_NEEDED of the last frames checked within HIT_WINDOW s.

On the comma, once (the same model as the pedestrian test):
  pip install onnxruntime
  python -m openpilot.selfdrive.dashcam.stopsignd setup
Test on a recorded front video at home:
  python -m openpilot.selfdrive.dashcam.stopsignd scan /data/media/0/dashcam_card/HD/Front/<minute>_front.mp4
Live: /dev/shm/stopsign_status.json has the mode, ms a frame and the last stop sign.
"""
import argparse
import io
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from openpilot.selfdrive.dashcam import pedestrians

PARAM = "YoloStopSign"
FRAME_PATH = Path('/dev/shm/stopsign_front.jpg')  # written by blindspotd
STATUS_PATH = Path('/dev/shm/stopsign_status.json')
SERVICE = 'customReservedRawData2'
YOLO_VERSION = 1
STOP_CLASS = 11  # COCO 'stop sign'
MIN_SCORE = 0.45
MIN_BOX_FRAC = 0.025  # box height / picture height: close enough to be the sign we're stopping for
HITS_NEEDED, HIT_WINDOW = 2, 1.2  # stop signs in this many checked frames within this many seconds
CHECK_HZ = 4.0
FRAME_MAX_AGE = 1.0  # s: an older frame (camera unplugged, recorder off) isn't checked
DECODE_SIZE = (640, 360)  # JPEGs are decoded at reduced size (DCT scaling, cheap); YOLO's input is 416 anyway
PARAMS_EVERY = 2.0
THREADS = 2


def small_model(params) -> bool:
  """The small model is driving: no chestnut loading or running."""
  return not (params.get_bool("ChestnutActive") or params.get_bool("ChestnutLoading"))


def find_stop_signs(out: np.ndarray, ratio: float, img_h: int, min_score: float = MIN_SCORE,
                    min_box_frac: float = MIN_BOX_FRAC) -> list[tuple[float, tuple[int, int, int, int]]]:
  """YOLOX's raw output (3549 x 85) -> [(score, (x0, y0, x1, y1))] of stop signs big enough to be close, best first."""
  scores = out[:, 4] * out[:, 5 + STOP_CLASS]
  keep = np.where(scores >= min_score)[0]
  if not len(keep):
    return []
  xy = (out[keep, :2] + pedestrians.GRID[keep]) * pedestrians.STRIDE[keep]
  wh = np.exp(np.clip(out[keep, 2:4], -10, 10)) * pedestrians.STRIDE[keep]
  boxes = np.concatenate((xy - wh / 2, xy + wh / 2), 1) / ratio
  s = scores[keep]
  found = []
  for i in pedestrians._nms(boxes, s):
    x0, y0, x1, y1 = (int(v) for v in boxes[i])
    if y1 - y0 >= min_box_frac * img_h:
      found.append((float(s[i]), (x0, y0, x1, y1)))
  return sorted(found, reverse=True)


def payload(found) -> bytes:
  """One message: version, stop sign 0/1, score in %, box height / 4 (px, capped at 255)."""
  if not found:
    return bytes((YOLO_VERSION, 0, 0, 0))
  score, (x0, y0, x1, y1) = found[0]
  return bytes((YOLO_VERSION, 1, min(100, int(round(score * 100))), min(255, max(0, (y1 - y0) // 4))))


def parse(raw: bytes) -> bool:
  """A message reports a stop sign (stop_line_assist reads it this way)."""
  return len(raw) >= 2 and raw[0] == YOLO_VERSION and raw[1] == 1


class Confirm:
  """A stop sign in HITS_NEEDED checked frames within HIT_WINDOW s (one frame alone can be a red octagon on a truck)."""
  def __init__(self, needed: int = HITS_NEEDED, window: float = HIT_WINDOW):
    self.needed, self.window = needed, window
    self.hits: list[float] = []

  def update(self, seen: bool, now: float) -> bool:
    self.hits = [t for t in self.hits if now - t <= self.window]
    if seen:
      self.hits.append(now)
    return seen and len(self.hits) >= self.needed


class StopSignDetector:
  def __init__(self, path: Path = pedestrians.MODEL_PATH, threads: int = THREADS):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads  # the small model and the rest of openpilot keep the other cores
    self.sess = ort.InferenceSession(str(path), opts, providers=['CPUExecutionProvider'])
    self.input = self.sess.get_inputs()[0].name

  def detect(self, rgb: np.ndarray):
    x, r = pedestrians.letterbox(rgb)
    out = self.sess.run(None, {self.input: x})[0][0]
    return find_stop_signs(out, r, rgb.shape[0])


def decode_jpeg(jpeg: bytes, size: tuple[int, int] = DECODE_SIZE) -> np.ndarray:
  from PIL import Image
  img = Image.open(io.BytesIO(jpeg))
  img.draft('RGB', size)
  return np.asarray(img.convert('RGB'))


def read_frame(path: Path, last_mtime: int, now_wall: float) -> tuple[bytes | None, int]:
  """The front camera's newest JPEG if it's new and fresh, else None."""
  try:
    st = path.stat()
    if st.st_mtime_ns == last_mtime or now_wall - st.st_mtime_ns / 1e9 > FRAME_MAX_AGE:
      return None, last_mtime
    return path.read_bytes(), st.st_mtime_ns
  except OSError:
    return None, last_mtime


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
  from openpilot.common.realtime import set_core_affinity

  params = Params()
  pm = messaging.PubMaster([SERVICE])
  try:
    os.nice(10)  # below openpilot's own processes
    set_core_affinity([0, 1, 2, 3])
  except Exception:
    pass

  det = None
  next_try = 0.0
  mode = 'starting'
  confirm = Confirm()
  last_mtime, next_params, small = 0, 0.0, False
  ms_avg, last_stop = None, None
  cloudlog.info("stopsignd: started")
  while True:
    now = time.monotonic()
    if now >= next_params:
      small = small_model(params)
      next_params = now + PARAMS_EVERY
    if not small:
      mode = 'chestnut (big model): off'
    elif det is None:
      if now >= next_try:
        try:
          det = StopSignDetector()
          cloudlog.info("stopsignd: model loaded")
        except Exception as e:  # no onnxruntime, or the model not downloaded yet (setup)
          mode = f'no detector: {e!r}'[:200]
          cloudlog.warning(f"stopsignd: {mode}")
          next_try = now + 60.0
    else:
      jpeg, last_mtime = read_frame(FRAME_PATH, last_mtime, time.time())  # noqa: TID251
      if jpeg is None:
        mode = 'waiting for the front camera'
      else:
        mode = 'checking'
        try:
          t0 = time.monotonic()
          found = det.detect(decode_jpeg(jpeg))
          ms = 1000 * (time.monotonic() - t0)
          ms_avg = ms if ms_avg is None else 0.9 * ms_avg + 0.1 * ms
          stop = confirm.update(bool(found), now)
          msg = messaging.new_message(SERVICE)
          setattr(msg, SERVICE, payload(found if stop else []))
          pm.send(SERVICE, msg)
          if stop:
            last_stop = {'t': round(time.time(), 1), 'score': round(found[0][0], 2), 'box': found[0][1]}  # noqa: TID251
        except Exception:
          cloudlog.exception("stopsignd: frame failed")
    write_status({'mode': mode, 'ms': None if ms_avg is None else round(ms_avg), 'last_stop': last_stop})
    time.sleep(max(0.0, 1.0 / CHECK_HZ - (time.monotonic() - now)))


def scan(video: Path, every: float = 0.25, model: Path = pedestrians.MODEL_PATH) -> list:
  """Stop signs in a recorded front-camera video: prints each, saves a picture with the box (stopsigns/ next to it)."""
  from openpilot.selfdrive.dashcam.avi import read_avi
  det = StopSignDetector(model)
  if video.suffix == '.mp4':
    from openpilot.selfdrive.dashcam import small
    c = small._av().open(str(video))
    st = c.streams.video[0]
    fps = float(st.average_rate or 30)
    frames = (bytes(pk) for pk in c.demux(st) if pk.size)
  else:
    (_, _, fps), frames = read_avi(video)
  step = max(1, round(fps * every))
  out_dir = video.parent / 'stopsigns'
  out_dir.mkdir(parents=True, exist_ok=True)
  confirm, hits, times = Confirm(), [], []
  for n, jpeg in enumerate(frames):
    if n % step:
      continue
    rgb = decode_jpeg(jpeg)
    t0 = time.monotonic()
    found = det.detect(rgb)
    times.append(time.monotonic() - t0)
    t = n / fps
    if confirm.update(bool(found), t):
      hits.append((t, found))
      pedestrians.draw(rgb, [('stop sign', s, b) for s, b in found], out_dir / f"{video.stem}_{int(t // 60):02d}m{t % 60:04.1f}s.jpg")
      print(f"{int(t // 60):02d}:{t % 60:04.1f}  stop sign {found[0][0]:.2f}, {found[0][1][3] - found[0][1][1]} px tall")
  if times:
    print(f"{len(hits)} stop sign moments; {1000 * sum(times) / len(times):.0f} ms a frame ({len(times)} checked); pictures in {out_dir}")
  return hits


def cli(argv=None) -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest='cmd')
  sub.add_parser('setup', help="download the model (shared with the pedestrian test)")
  sc = sub.add_parser('scan', help="find stop signs in a recorded front-camera video")
  sc.add_argument('video', type=Path)
  sc.add_argument('--every', type=float, default=0.25, help="seconds between checked frames")
  args = ap.parse_args(argv)
  if args.cmd == 'setup':
    print(f"model at {pedestrians.setup()}")
  elif args.cmd == 'scan':
    scan(args.video, args.every)
  else:
    main()
  return 0


if __name__ == '__main__':
  sys.exit(cli())
