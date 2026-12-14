#!/usr/bin/env python3
"""Stop signs seen by the comma's narrow road camera (YOLO), to confirm stop-line assist's stop-sign stops on a car
whose own Traffic Sign Recognition doesn't report stop signs (only speed limits).

Experiment, branch front_camera_yolo. Only with the small model: while a chestnut is loading or running this checks
nothing and sends nothing.

- an external USB front camera, when one is plugged in and recording (blindspotd drops its newest JPEG in FRAME_PATH
  a few times a second while YoloStopSign is on), is used *instead of* the comma's road cameras: they aren't checked
  while its frames keep coming, and are again within FRAME_MAX_AGE s of it stopping (unplugged, recorder off)
- otherwise reads the narrow and wide road cameras, taking turns (Turns: one frame a check, so no more work than one camera);
  once either sees a stop sign it stays on that camera until the sign is confirmed (or HIT_WINDOW passes), then
  goes back to taking turns. Without a wide camera it checks the narrow one only
- reads each camera's newest frame over VisionIPC (shared: the driving model loses nothing), shrunk to
  DECODE_SIZE, and runs YOLOX-Nano on it (the pedestrian detector's model, pedestrians.py: COCO, class 11 is a stop
  sign) with onnxruntime, CHECK_HZ times a second on two CPU threads. The narrow lens makes signs look bigger, so
  they're seen further out than on the wide camera; a sign close by off to the side can leave its view, but by then
  it was already seen (stop_line_assist remembers it for YOLO_SIGN_MEMORY s)
- each checked frame is one message on customReservedRawData2: bytes (YOLO_VERSION, stop 0/1, score %, box height px / 4,
  people): people is 0, or which of a person (1), a bicycle (2), a motorcycle (4) is ahead near the road, seen in
  PEOPLE_HITS checked frames within PEOPLE_WINDOW s (the same YOLO pass: no extra work). A speed lock ends on it
  (selfdrive/car/speed_lock.py); older readers only look at the first two bytes
- stop_line_assist.py takes a stop there like the car's own sign recognition (and with YoloStopSign on, only from
  here): it only *confirms* a rolling stop the driving model already plans (slowing below ~2.6 m/s within 35 m).
  It never starts a stop by itself, only adds braking, and gas or disengaging cancels it as before.

A stop sign counts when it's at least MIN_SCORE sure and big enough to be close (MIN_BOX_FRAC of the picture's
height), seen in HITS_NEEDED of the frames checked within HIT_WINDOW s.

On the comma, once (the same model as the pedestrian test):
  pip install onnxruntime
  python -m openpilot.selfdrive.dashcam.stopsignd setup
Test on a recorded drive's narrow camera video at home (fcamera.hevc in a route's segment folder):
  python -m openpilot.selfdrive.dashcam.stopsignd scan /data/media/0/realdata/<segment>/fcamera.hevc
Live: /dev/shm/stopsign_status.json has the mode, ms a frame, the last confirmed stop sign and the last SEEN_KEEP
sightings (each frame with a stop sign in it, confirmed or not: time, score, box height, confirmed).
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from openpilot.selfdrive.dashcam import pedestrians

PARAM = "YoloStopSign"
STATUS_PATH = Path('/dev/shm/stopsign_status.json')
FRAME_PATH = Path('/dev/shm/stopsign_front.jpg')  # the USB front camera's newest frame, written by blindspotd
SERVICE = 'customReservedRawData2'
YOLO_VERSION = 1
STOP_CLASS = 11  # COCO 'stop sign'
MIN_SCORE = 0.45
MIN_BOX_FRAC = 0.025  # box height / picture height: close enough to be the sign we're stopping for
HITS_NEEDED, HIT_WINDOW = 2, 2.5  # stop signs in this many checked frames within this many seconds (a check takes
                                 # ~0.45 s on the comma, so ~2 a second: 1.2 s left no room for one missed frame)
CAMS = ('narrow', 'wide')
SEEN_KEEP = 10  # the status file keeps this many recent sightings, confirmed or not
CHECK_HZ = 4.0
FRAME_MAX_AGE = 1.0  # s: an older USB frame (camera unplugged, recorder off) isn't used: back to the road cameras
DECODE_SIZE = (640, 400)  # the camera's frame shrunk to fit this (YOLO's input is 416 anyway)
PARAMS_EVERY = 2.0
THREADS = 2
# People and bikes ahead (for the speed lock): the same YOLO pass's COCO person, bicycle, motorcycle (pedestrians.py)
PEOPLE_FLAGS = {'person': 1, 'bicycle': 2, 'motorcycle': 4}
PEOPLE_SCORE = 0.5
# per camera: (left, right) edges of the middle of the picture a box's centre has to be in, and its least height (a
# fraction of the picture's): roughly the road ahead within ~45 m on the narrow camera, ~10 m on the wide one
PEOPLE_ZONE = {'narrow': (0.25, 0.75, 0.07), 'wide': (0.35, 0.65, 0.10), 'usb': (0.3, 0.7, 0.08)}
PEOPLE_HITS, PEOPLE_WINDOW = 2, 3.0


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


def find_people(out: np.ndarray, ratio: float, img_w: int, img_h: int, cam: str | None) -> list[tuple[str, float, tuple]]:
  """People, bicycles and motorcycles ahead near the road: sure enough (PEOPLE_SCORE), the box's centre in the middle
  of the picture and tall enough to be close (PEOPLE_ZONE for this camera)."""
  left, right, min_h = PEOPLE_ZONE.get(cam or 'narrow', PEOPLE_ZONE['narrow'])
  ahead = []
  for name, score, (x0, y0, x1, y1) in pedestrians.decode(out, ratio, PEOPLE_SCORE):
    if left * img_w <= (x0 + x1) / 2 <= right * img_w and y1 - y0 >= min_h * img_h:
      ahead.append((name, score, (x0, y0, x1, y1)))
  return ahead


def people_flags(people) -> int:
  flags = 0
  for name, _, _ in people:
    flags |= PEOPLE_FLAGS.get(name, 0)
  return flags


def payload(found, people: int = 0) -> bytes:
  """One message: version, stop sign 0/1, score in %, box height / 4 (px, capped at 255), people ahead (flags)."""
  if not found:
    return bytes((YOLO_VERSION, 0, 0, 0, people & 0xFF))
  score, (x0, y0, x1, y1) = found[0]
  return bytes((YOLO_VERSION, 1, min(100, int(round(score * 100))), min(255, max(0, (y1 - y0) // 4)), people & 0xFF))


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


class Turns:
  """Which camera to check next: they take turns, but once one sees a stop sign it keeps that camera until the sign
  is confirmed or `hold` s pass (whoever finds it first gets the second look too), then turns again."""
  def __init__(self, cams=CAMS, hold: float = HIT_WINDOW):
    self.cams, self.hold = tuple(cams), hold
    self.i = 0
    self.locked: str | None = None
    self.locked_until = 0.0

  def pick(self, now: float, available=None) -> str | None:
    cams = [c for c in self.cams if available is None or c in available]
    if not cams:
      return None
    if self.locked in cams and now < self.locked_until:
      return self.locked
    self.locked = None
    cam = cams[self.i % len(cams)]
    self.i += 1
    return cam

  def result(self, cam: str, found: bool, confirmed: bool, now: float) -> None:
    if confirmed:
      self.locked = None  # done: back to taking turns
    elif found and self.locked is None:
      self.locked, self.locked_until = cam, now + self.hold


class StopSignDetector:
  def __init__(self, path: Path = pedestrians.MODEL_PATH, threads: int = THREADS):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads  # the small model and the rest of openpilot keep the other cores
    self.sess = ort.InferenceSession(str(path), opts, providers=['CPUExecutionProvider'])
    self.input = self.sess.get_inputs()[0].name

  def detect(self, rgb: np.ndarray):
    return self.detect_all(rgb)[0]

  def detect_all(self, rgb: np.ndarray, cam: str | None = None):
    """(stop signs, people and bikes ahead) from one YOLO pass."""
    x, r = pedestrians.letterbox(rgb)
    out = self.sess.run(None, {self.input: x})[0][0]
    return find_stop_signs(out, r, rgb.shape[0]), find_people(out, r, rgb.shape[1], rgb.shape[0], cam)


def yuv_to_rgb(y: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
  """Video-range BT.601 YUV 4:2:0 planes (U, V at half size) -> RGB uint8."""
  yf = (y.astype(np.float32) - 16.0) * 1.164
  uf = np.repeat(np.repeat(u.astype(np.float32) - 128.0, 2, 0), 2, 1)[:y.shape[0], :y.shape[1]]
  vf = np.repeat(np.repeat(v.astype(np.float32) - 128.0, 2, 0), 2, 1)[:y.shape[0], :y.shape[1]]
  rgb = np.stack((yf + 1.596 * vf, yf - 0.392 * uf - 0.813 * vf, yf + 2.017 * uf), -1)
  return np.clip(rgb, 0, 255).astype(np.uint8)


def decode_jpeg(jpeg: bytes, size: tuple[int, int] = DECODE_SIZE) -> np.ndarray:
  """A USB camera's JPEG, decoded at reduced size (DCT scaling, cheap)."""
  import io
  from PIL import Image
  img = Image.open(io.BytesIO(jpeg))
  img.draft('RGB', size)
  return np.asarray(img.convert('RGB'))


def read_frame(path: Path, last_mtime: int, now_wall: float, max_age: float = FRAME_MAX_AGE) -> tuple[bytes | None, int, bool]:
  """The USB front camera: (its newest JPEG if new, else None; its mtime; whether it's live, i.e. a frame within
  max_age s). Live means the road cameras are skipped even on a check with no new USB frame."""
  try:
    st = path.stat()
  except OSError:
    return None, last_mtime, False
  live = now_wall - st.st_mtime_ns / 1e9 <= max_age
  if not live or st.st_mtime_ns == last_mtime:
    return None, last_mtime, live
  try:
    return path.read_bytes(), st.st_mtime_ns, True
  except OSError:
    return None, last_mtime, live


class FrameShrinker:
  """A VisionBuf (NV12) -> a small RGB picture fitting DECODE_SIZE."""
  def __init__(self, size: tuple[int, int] = DECODE_SIZE):
    self.size, self.shrinker = size, None

  def __call__(self, buf) -> np.ndarray:
    from openpilot.selfdrive.dashcam import sentry_grid
    key = (buf.width, buf.height, buf.stride, buf.uv_offset)
    if self.shrinker is None or self.shrinker.key != key:
      self.shrinker = sentry_grid.Shrinker(*key, *self.size)
    return yuv_to_rgb(*self.shrinker(buf.data))


def build_message(messaging, raw: bytes):
  """One customReservedRawData2 event carrying raw. It's a Data field: new_message(SERVICE) can't init it (capnp:
  "init() without a size is only valid for struct and object fields"), so the event is made empty and the bytes set."""
  msg = messaging.new_message(None, valid=True)
  setattr(msg, SERVICE, raw)
  return msg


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
  from openpilot.common.realtime import set_core_affinity

  params = Params()
  pm = messaging.PubMaster([SERVICE])
  try:
    os.nice(10)  # below openpilot's own processes
    set_core_affinity([0, 1, 2, 3])
  except Exception:
    pass

  streams = {'narrow': VisionStreamType.VISION_STREAM_NARROW_ROAD, 'wide': VisionStreamType.VISION_STREAM_WIDE_ROAD}
  clients = {c: VisionIpcClient("camerad", st, True) for c, st in streams.items()}  # conflate: the newest frame only
  shrink = {c: FrameShrinker() for c in streams}
  last_frame_id = dict.fromkeys(streams, -1)
  turns = Turns()
  usb_mtime = 0
  det = None
  next_try = 0.0
  mode = 'starting'
  confirm = Confirm()
  people_confirm = Confirm(PEOPLE_HITS, PEOPLE_WINDOW)
  people_seen: list[dict] = []
  next_params, small = 0.0, False
  ms_avg, last_stop = None, None
  seen: list[dict] = []
  errors, last_error, next_error_log = 0, None, 0.0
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
      jpeg, usb_mtime, usb_live = read_frame(FRAME_PATH, usb_mtime, time.time())  # noqa: TID251
      rgb, cam = None, None
      if usb_live:  # the USB front camera is plugged in: it alone, the road cameras are skipped
        available = ['usb']
        if jpeg is not None:
          try:
            rgb, cam = decode_jpeg(jpeg), 'usb'
          except Exception:
            pass  # a frame caught mid-write: the next one
      else:
        available = [c for c, cl in clients.items() if cl.is_connected() or cl.connect(False)]
        cam = turns.pick(now, available)
        buf = clients[cam].recv(timeout_ms=100) if cam else None
        if cam is not None and buf is not None and clients[cam].frame_id != last_frame_id[cam]:
          last_frame_id[cam] = clients[cam].frame_id
          rgb = shrink[cam](buf)
      if rgb is None:
        mode = 'waiting for the usb front camera' if usb_live else 'waiting for the road cameras'
      else:
        mode = 'checking ' + ' + '.join(available)
        try:
          t0 = time.monotonic()
          found, people = det.detect_all(rgb, cam)
          ms = 1000 * (time.monotonic() - t0)
          ms_avg = ms if ms_avg is None else 0.9 * ms_avg + 0.1 * ms
          stop = confirm.update(bool(found), now)
          if cam != 'usb':
            turns.result(cam, bool(found), stop, now)
          if found:  # noted before sending, so the status file keeps sightings even if sending fails
            seen = (seen + [{'t': round(time.time(), 1), 'cam': cam, 'score': round(found[0][0], 2),  # noqa: TID251
                             'h': found[0][1][3] - found[0][1][1], 'confirmed': stop}])[-SEEN_KEEP:]
          if stop:
            last_stop = {'t': round(time.time(), 1), 'cam': cam, 'score': round(found[0][0], 2),  # noqa: TID251
                         'box': found[0][1]}
          people_ok = people_confirm.update(bool(people), now)
          if people:
            people_seen = (people_seen + [{'t': round(time.time(), 1), 'cam': cam, 'what': sorted({p[0] for p in people}),  # noqa: TID251
                                           'h': max(p[2][3] - p[2][1] for p in people), 'confirmed': people_ok}])[-SEEN_KEEP:]
          pm.send(SERVICE, build_message(messaging, payload(found if stop else [], people_flags(people) if people_ok else 0)))
        except Exception as e:
          errors += 1
          last_error = repr(e)[:200]
          if now >= next_error_log:  # once a minute, not on every frame (a drive log had 3600 of the same one)
            cloudlog.exception(f"stopsignd: frame failed ({errors} so far)")
            next_error_log = now + 60.0
    write_status({'mode': mode, 'ms': None if ms_avg is None else round(ms_avg), 'last_stop': last_stop,
                  'seen': seen, 'people': people_seen, 'errors': errors, 'last_error': last_error})
    time.sleep(max(0.0, 1.0 / CHECK_HZ - (time.monotonic() - now)))


def _fit_rgb(rgb: np.ndarray, size: tuple[int, int] = DECODE_SIZE) -> np.ndarray:
  from PIL import Image
  h, w = rgb.shape[:2]
  r = min(size[0] / w, size[1] / h)
  return np.asarray(Image.fromarray(rgb).resize((max(2, int(w * r)), max(2, int(h * r))), Image.BILINEAR))


def scan(video: Path, every: float = 0.25, model: Path = pedestrians.MODEL_PATH) -> list:
  """Stop signs in a recorded video (a route's fcamera.hevc: the narrow camera): prints each, saves a picture with
  the box (stopsigns/ next to it)."""
  from openpilot.selfdrive.dashcam import small
  det = StopSignDetector(model)
  c = small._av().open(str(video))
  st = c.streams.video[0]
  fps = float(st.average_rate or 20)
  if video.suffix == '.hevc':
    fps = 20.0  # the comma's road cameras: 20 fps (a raw stream carries no rate)
  step = max(1, round(fps * every))
  out_dir = video.parent / 'stopsigns'
  out_dir.mkdir(parents=True, exist_ok=True)
  confirm, hits, times = Confirm(), [], []
  for n, frame in enumerate(c.decode(st)):
    if n % step:
      continue
    rgb = _fit_rgb(frame.to_ndarray(format='rgb24'))
    t0 = time.monotonic()
    found = det.detect(rgb)
    times.append(time.monotonic() - t0)
    t = n / fps
    if confirm.update(bool(found), t):
      hits.append((t, found))
      pedestrians.draw(rgb, [('stop sign', sc, b) for sc, b in found], out_dir / f"{video.stem}_{int(t // 60):02d}m{t % 60:04.1f}s.jpg")
      print(f"{int(t // 60):02d}:{t % 60:04.1f}  stop sign {found[0][0]:.2f}, {found[0][1][3] - found[0][1][1]} px tall")
  if times:
    print(f"{len(hits)} stop sign moments; {1000 * sum(times) / len(times):.0f} ms a frame ({len(times)} checked); pictures in {out_dir}")
  return hits


def cli(argv=None) -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest='cmd')
  sub.add_parser('setup', help="download the model (shared with the pedestrian test)")
  sc = sub.add_parser('scan', help="find stop signs in a recorded video (a route\'s fcamera.hevc)")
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
