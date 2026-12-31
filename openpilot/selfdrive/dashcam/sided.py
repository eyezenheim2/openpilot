#!/usr/bin/env python3
"""Right blind spot from the USB right side camera: YOLO (YOLOX-Nano, the model stopsignd and passengerd use) looks
for a car, truck, bus or motorcycle close beside or just behind, twice a second. Built Dec 15 2026, the
driver's ask ("side camera detection using YOLO").

The frames come from blindspotd: while the SideCarWarning switch is on, it drops the right camera's newest JPEG (or the
only camera's, when one unnamed camera is plugged in: side_rec.pick_role) at FRAME_PATH a few times a second.

A car counts once it's been seen in 2 checks within CONFIRM_S, or at once when it's big and sure (SURE_H, SURE_SCORE:
right beside), and stays counted until HOLD_S without one. Then:
- **Right blinker on** at BLINKER_MPH or more with a car there: "Car on your right." right away, once per signal.
  Also for a car further back in the right lane catching up (Approach: its box growing and moving forward, toward the
  left of the picture, APPROACH_CHECKS checks in a row). Parked cars do the opposite: they shrink and slide back.
- **Camping**: the same car staying beside you 5 s at 25 mph or more (passengerd.Camper): the same warning, once per
  car. The same car: its box in about the same place and size as in the last check (Steady). A row of parked cars
  passes a new one every check, and isn't one car staying.
The warning goes in passengerd's note (passengerd.WARN_PATH), which the drive narrator says and captions.

At night (the picture too dark for YOLO) it follows headlights instead (night_cars.py, NIGHT_HZ times a second): lights
that keep up with the car, or are right beside it. Street lights slide back and don't count. It was any light at all
(passengerd.Lights), which said "car" in 76% of the checks above 25 mph on the wet drive home of Dec 31 2026.

Warns only: never steers, brakes or blocks a lane change. YOLO rests while the chestnut (big model) is on, like
stopsignd; the headlight check keeps going.

Tuned Dec 15 2026 on the first drive's pictures (1,409, 2 a second; the camera looks out the right rear window,
the way ahead to the left of the picture, the door pillar on the right). Before, it warned 4 times and none was a car
in the next lane: parked cars and a parking lot across the street (boxes 0.1-0.2 of the picture tall), and once a car
three lanes over (0.09). The cars really beside the car were 0.27-0.55 tall (the 58-63 mph pass at 10:43, a car
keeping pace at 10:37). YOLO also boxed the door itself (a box reaching the picture's right edge, nearly full height).
- ZONE: the part of the picture that is the next lane (x0, y0, x1, y1 as fractions); the whole picture
- MIN_BOX_H: how tall a car's box has to be (of ZONE's height) to be close, not across the street or lanes over
- MAX_BOX_RIGHT: a box reaching further right than this is the door, not a car (the door hides a car past it)
- the car's own body in view is learned and left out by itself (OwnCar, kept in OWN_PATH between drives)
  `python -m openpilot.selfdrive.dashcam.sided scan /data/media/0/sidecam/<day>` prints what it sees in the pictures
  (or a video), and `scan <folder> --boxes <out>` saves each picture with its boxes drawn.
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from openpilot.selfdrive.dashcam import night_cars, passengerd, pedestrians
from openpilot.selfdrive.dashcam.stopsignd import decode_jpeg, read_frame, small_model

PARAM = "SideCarWarning"
FRAME_PATH = Path('/dev/shm/side_right.jpg')  # written by blindspotd while PARAM is on
STATUS_PATH = Path('/dev/shm/side_car_status.json')
FRAME_HZ = 5.0  # blindspotd drops frames this often
CHECK_HZ = 2.0  # a check takes ~0.2 s of one core on the comma: twice a second, like passengerd
NIGHT_HZ = FRAME_HZ  # headlights are followed from picture to picture: every one (32 ms each on the 3X)
NIGHT_HOLD_S = 20.0  # s after the last dark picture it's still night: headlights right beside light up the whole picture
FRAME_MAX_AGE = 1.0  # s: an older frame means the camera's unplugged or the recorder stopped
DECODE_SIZE = (640, 360)  # 720p shrunk by JPEG draft mode (YOLO's input is 416 anyway)
THREADS = 1  # stopsignd and openpilot keep the rest
ZONE = (0.0, 0.0, 1.0, 1.0)  # the whole picture (Dec 15 drive: cars beside the car showed anywhere left of the door)
MIN_SCORE = 0.45
MIN_BOX_H = 0.25  # of ZONE's height. Dec 15 drive: cars in the next lane 0.27-0.55; parked across the street 0.1-0.2
MAX_BOX_RIGHT = 0.92  # of ZONE's width: a box reaching past this is the car's own door (nearly full height)
SAME_MOVE = 0.15  # of the picture: the same car if its box's middle moved at most this since the last check ...
SAME_SIZE = 0.6  # ... and its height changed by at most this ratio (either way). Parked cars passed at 25 mph move
# 5 m between checks: a different box each time
APPROACH_MIN_H = 0.08  # of ZONE's height: a car this small (well back) can already be seen catching up
APPROACH_GROW = 1.08  # its box at least this much taller each check ...
APPROACH_FORWARD = 0.25  # ... its middle moved forward (left) at most this much, back (right) at most APPROACH_BACK
APPROACH_BACK = 0.03
APPROACH_CHECKS = 3  # growing in this many checks in a row (1 s): catching up. Dec 15 2026 drive: cars in the right
# lane catching up at 10:36:15, 10:39:55 and 10:40:03 (0.17-0.21 tall, growing to 0.5); no parked car ever did
SAME_GAP_S = 1.1  # s: longer since the last check (a missed one is 1 s), no box carries over
MAX_BOX_AREA = 0.95  # nearly the whole picture: the camera's own housing or a smudge, not a car
OWN_CELL = 0.1  # boxes are compared on a grid this coarse (fractions of the picture)
OWN_TAU = 60.0  # s of driving: how long a box has to sit in one place to be learned as the car's own body
OWN_FRAC = 0.5  # there this share of the time: the car's own (a car really beside you moves, and goes)
OWN_MPH = 10.0  # learned only while driving at least this fast (parked, everything sits still)
OWN_PATH = Path('/data/dashcam/side_own_car.json')  # kept between drives
OWN_SAVE_S = 60.0
MIN_BRIGHTNESS = passengerd.MIN_BRIGHTNESS  # darker than this: headlights, not YOLO
CONFIRM_S = 1.5  # 2 sightings within this: a car (one frame alone can be a mistake) ...
SURE_H, SURE_SCORE = 0.4, 0.75  # ... or one this big and sure: right beside, no waiting. Dec 15 2026, 10:45:26: merging
# right at 13-16 mph, a Prius passed right beside (0.64 tall, 91%) in the one check before the blinker went off; the
# checks before and after saw only its tail or the sun's glare on it (39-44%)
HOLD_S = 1.0  # s a car stays counted after its last sighting (a missed check)
BLINKER_MPH = 10.0  # slower (parking lots, turns at lights): no blinker warning. Was 15: the 10:45 merge was at 13-16
BLINKER_RESET_S = 2.0  # s the blinker has to be off before the next signal counts as new (it flashes)
MS_TO_MPH = passengerd.MS_TO_MPH


def zone_of(rgb: np.ndarray, zone=ZONE) -> np.ndarray:
  return passengerd.window_of(rgb, zone)


class Presence:
  """A car's there: seen in 2 checks within CONFIRM_S; still there until HOLD_S without a sighting."""

  def __init__(self):
    self.sightings: list[float] = []
    self.last_seen = -1e9
    self.present = False

  def update(self, now: float, seen: bool, sure: bool = False) -> bool:
    if seen:
      self.sightings = [t for t in self.sightings if now - t <= CONFIRM_S] + [now]
      self.last_seen = now
      if len(self.sightings) >= 2 or sure:
        self.present = True
    elif now - self.last_seen > HOLD_S:
      self.present = False
    return self.present


def box_key(box, w: int, h: int) -> str:
  return ','.join(str(round(v / s / OWN_CELL)) for v, s in zip(box, (w, h, w, h), strict=True))


def sure(found, h: int) -> bool:
  """One of the cars big and sure enough to count at once (right beside)."""
  return any(s >= SURE_SCORE and (b[3] - b[1]) >= SURE_H * h for _, s, b in found or [])


def near(found, h: int):
  """The cars close enough to count beside you (MIN_BOX_H); smaller ones only count catching up (Approach)."""
  return [f for f in found or [] if f[2][3] - f[2][1] >= MIN_BOX_H * h]


def grew(a, b, w: int, h: int) -> bool:
  """Box a (now) is box b (the last check) come closer from behind: taller, about the same place, moved forward."""
  ha, hb = a[3] - a[1], b[3] - b[1]
  if ha <= 0 or hb <= 0 or not APPROACH_GROW <= ha / hb <= 1 / SAME_SIZE ** 2:
    return False
  dx = (a[0] + a[2] - b[0] - b[2]) / 2 / w
  return -APPROACH_FORWARD <= dx <= APPROACH_BACK and abs((a[1] + a[3] - b[1] - b[3]) / 2 / h) <= APPROACH_FORWARD


class Approach:
  """A car further back in the right lane catching up: a box that grew (grew()) in APPROACH_CHECKS checks in a row."""

  def __init__(self):
    self.tracks: list = []  # (box, checks in a row it's been growing)
    self.t = -1e9

  def update(self, now: float, boxes, w: int, h: int) -> bool:
    last = self.tracks if now - self.t <= SAME_GAP_S else []
    self.tracks = [(b, max([n for bb, n in last if grew(b, bb, w, h)], default=0) + 1) for b in boxes]
    self.t = now
    return any(n >= APPROACH_CHECKS for _, n in self.tracks)


class Steady:
  """The same car as in the last check (camping): one of this check's boxes in about the place and size of one of the
  last check's (SAME_MOVE, SAME_SIZE)."""

  def __init__(self):
    self.boxes: list = []
    self.t = -1e9

  def update(self, now: float, boxes, w: int, h: int) -> bool:
    last, self.boxes = (self.boxes if now - self.t <= SAME_GAP_S else []), list(boxes)
    self.t = now
    return any(same_car(a, b, w, h) for a in boxes for b in last)


def same_car(a, b, w: int, h: int) -> bool:
  ha, hb = a[3] - a[1], b[3] - b[1]
  if ha <= 0 or hb <= 0 or not SAME_SIZE <= ha / hb <= 1 / SAME_SIZE:
    return False
  return abs((a[0] + a[2] - b[0] - b[2]) / 2 / w) <= SAME_MOVE and abs((a[1] + a[3] - b[1] - b[3]) / 2 / h) <= SAME_MOVE


class OwnCar:
  """Boxes that sit in the same place most of the time while driving: the car's own body, mirror or door that YOLO
  takes for a car (on the road camera it boxed the dashboard). Learned like passengerd.Lights' fixed spots, kept in
  OWN_PATH so the next drive starts knowing them, and left out."""

  def __init__(self, path: Path | None = None):
    self.path = path
    self.avg: dict[str, float] = {}
    if path is not None:
      try:
        self.avg = {str(k): float(v) for k, v in json.loads(path.read_text()).items()}
      except (OSError, ValueError, AttributeError):
        pass

  def filter(self, found, w: int, h: int, dt: float):
    """found minus the car's own boxes; dt > 0 (driving) also learns from this check."""
    keys = {box_key(b, w, h) for _, _, b in found}
    if dt > 0:
      a = min(1.0, dt / OWN_TAU)
      for k in set(self.avg) | keys:
        self.avg[k] = self.avg.get(k, 0.0) + a * ((k in keys) - self.avg.get(k, 0.0))
      self.avg = {k: v for k, v in self.avg.items() if k in keys or v > 0.001}  # forget long-gone ones
    return [f for f in found if self.avg.get(box_key(f[2], w, h), 0.0) <= OWN_FRAC]

  def save(self) -> None:
    if self.path is None:
      return
    try:
      tmp = self.path.with_name(self.path.name + '.tmp')
      tmp.write_text(json.dumps({k: round(v, 3) for k, v in self.avg.items()}))
      os.replace(tmp, self.path)
    except OSError:
      pass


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


class Detector(passengerd.Detector):
  def detect(self, win: np.ndarray):
    x, r = pedestrians.letterbox(win)
    out = self.sess.run(None, {self.input: x})[0][0]
    return close_cars(passengerd.find_vehicles(out, r, win.shape[1], win.shape[0], MIN_SCORE, MAX_BOX_AREA,
                                               APPROACH_MIN_H), win.shape[1])


def close_cars(found, w: int):
  """find_vehicles' boxes minus the car's own door (reaching past MAX_BOX_RIGHT)."""
  return [f for f in found if f[2][2] <= MAX_BOX_RIGHT * w]


class Night:
  """Too dark for YOLO, until NIGHT_HOLD_S without a dark picture."""

  def __init__(self):
    self.last_dark = -1e9

  def update(self, now: float, win: np.ndarray) -> bool:
    if float(win.mean()) < MIN_BRIGHTNESS:
      self.last_dark = now
    return now - self.last_dark <= NIGHT_HOLD_S


def look(det, own, win: np.ndarray, dt: float, yolo: bool, driving: bool = True):
  """One daytime check of the zone: (seen, kind, score, mode, found). driving: the car's own boxes are learned (OwnCar).
  seen: a car close beside (near()). found: all the cars [(kind, score, box)], the ones further back too (Approach)."""
  if det is None or not yolo:
    return False, '', 0.0, 'day: YOLO off (chestnut on)' if not yolo else 'day: YOLO not loaded', []
  found = own.filter(det.detect(win), win.shape[1], win.shape[0], dt if driving else 0.0)
  if close := near(found, win.shape[0]):
    return True, close[0][0], round(close[0][1], 2), 'day: checking the right side', found
  return False, '', 0.0, 'day: checking the right side', found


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
  presence, blinker, camper, steady, approach = Presence(), BlinkerWarn(), passengerd.Camper(), Steady(), Approach()
  night, headlights, dark = Night(), night_cars.NightCars(), False
  own, next_save = OwnCar(OWN_PATH), time.monotonic() + OWN_SAVE_S
  det, next_try, next_params, small = None, 0.0, 0.0, False
  last_mtime, last_check, mode, warnings, last_seen, last_warn = 0, None, 'starting', 0, None, None
  cloudlog.info("sided: started")
  while True:
    t0 = time.monotonic()
    sm.update(0)
    if t0 >= next_params:
      small = small_model(params)
      next_params = t0 + 2.0
    if small and det is None and t0 >= next_try:
      try:
        det = Detector(threads=THREADS)
        cloudlog.info("sided: model loaded")
      except Exception as e:
        cloudlog.error(f"sided: no detector: {e}")
        next_try = t0 + 30.0
    cs = sm['carState']
    jpeg, last_mtime, live = read_frame(FRAME_PATH, last_mtime, time.time(), FRAME_MAX_AGE)  # noqa: TID251
    seen, staying, close, coming = False, False, False, False
    if not live:
      mode = 'waiting for the right camera'
    elif jpeg is not None:
      try:
        win = zone_of(decode_jpeg(jpeg, DECODE_SIZE))
        dt = 0.0 if last_check is None else min(2.0, t0 - last_check)
        last_check = t0
        mph = cs.vEgo * MS_TO_MPH
        dark = night.update(t0, win)
        if dark:
          seen = staying = close = headlights.update(win, t0, mph)  # followed for a while already: no second sighting
          kind, score = 'headlights', 0.0
          mode = 'night: watching for headlights' if mph >= night_cars.MIN_MPH else 'night: too slow to tell headlights'
        else:
          seen, kind, score, mode, found = look(det, own, win, dt, small, mph >= OWN_MPH)
          wh = win.shape[1], win.shape[0]
          staying = steady.update(t0, [b for _, _, b in near(found, wh[1])], *wh)
          coming = approach.update(t0, [b for _, _, b in found], *wh)
          close = sure(found, wh[1])
        if seen:
          last_seen = {'time': time.time(), 'kind': kind, 'score': score}  # noqa: TID251  (wall clock, for reading)
      except Exception as e:
        cloudlog.error(f"sided: check failed: {e}")
    present = presence.update(t0, seen, close)
    why = None
    if blinker.update(t0, present or coming, bool(cs.rightBlinker), cs.vEgo):
      why = 'blinker'
    elif camper.update(t0, staying, cs.vEgo):
      why = 'camping'
    if why:
      warnings += 1
      passengerd.write_warning(time.monotonic(), (last_seen or {}).get('kind', 'car'))
      last_warn = {'time': time.time(), 'why': why}  # noqa: TID251
      cloudlog.info(f"sided: car on the right ({why}, {warnings} this drive)")
    if t0 >= next_save:
      own.save()
      next_save = t0 + OWN_SAVE_S
    write_status({'mode': mode, 'seen_now': seen, 'present': present, 'last_seen': last_seen, 'warnings': warnings,
                  'last_warning': last_warn})
    time.sleep(max(0.0, 1.0 / (NIGHT_HZ if dark and live else CHECK_HZ) - (time.monotonic() - t0)))


def _frames(path: Path, every: float):
  """(label, RGB) for each picture in a folder (side_rec's), or every `every` s of a video."""
  if path.is_dir():
    for p in sorted(path.rglob('*.jpg')):
      if not p.name.startswith('.'):
        yield p.name, decode_jpeg(p.read_bytes(), DECODE_SIZE)
    return
  import subprocess
  w, h = DECODE_SIZE
  raw = subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', str(path), '-vf', f'fps={1 / every},scale={w}:{h}', '-f',
                        'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True, check=True).stdout
  for i, f in enumerate(np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)):
    yield f'{i * every:7.1f}s', f


def scan(path: str, every: float = 0.5, boxes: str | None = None) -> int:
  """What it sees in side camera pictures (a folder) or a video. With boxes: each picture with a car, boxes drawn."""
  det, own = Detector(threads=2), OwnCar()
  out = Path(boxes) if boxes else None
  if out:
    out.mkdir(parents=True, exist_ok=True)
  hits = 0
  for label, rgb in _frames(Path(path), every):
    win = zone_of(rgb)
    night = float(win.mean()) < MIN_BRIGHTNESS
    found = [] if night else own.filter(det.detect(win), win.shape[1], win.shape[0], every)
    seen = [f'{k} {int(s * 100)}% h{(b[3] - b[1]) / win.shape[0]:.2f}' for k, s, b in found]
    hits += bool(seen)
    print(f'{label}  {"night" if night else "day  "}: ' + (', '.join(seen) or '-'))
    if out and found:
      pedestrians.draw(win, found, out / (Path(label).stem.strip().replace(' ', '') + '.jpg'))
  print(f'{hits} with a car')
  return hits


if __name__ == "__main__":
  a = sys.argv[1:]
  if len(a) >= 2 and a[0] == 'scan':
    scan(a[1], boxes=a[a.index('--boxes') + 1] if '--boxes' in a else None)
  else:
    main()
