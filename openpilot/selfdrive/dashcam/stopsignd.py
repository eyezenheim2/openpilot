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
  red light 0/1, red light score %). The first four are as before, so older readers still read the stop sign
- red lights (YoloRedLight): the wide road camera only (RED_CAM). The same YOLO pass also finds traffic lights (COCO class 9). YOLO doesn't know the colour,
  so the light's own lit pixels decide red / yellow / green (red_yellow_green). Only lights near the middle of the
  picture count (ours, not a cross street's), and the strongest lamp there wins (light_state): a cross street's green seen from the side doesn't hide our red.
  A red light counts once seen in RED_IN_A_ROW wide-camera checks in a row (one without it starts over). stop_line_assist
  only uses it on city streets, and only when the model is already slowing down: it never starts a stop by itself
- stop_line_assist.py takes a stop there like the car's own sign recognition (and with YoloStopSign on, only from
  here): it only *confirms* a rolling stop the driving model already plans (slowing below ~2.6 m/s within 35 m).
  It never starts a stop by itself, only adds braking, and gas or disengaging cancels it as before.

Without YOLO (StopSignShape, stopsign_shape.py): stop signs by their own look instead - a red octagon with a white rim
and white letters across its middle, above the horizon - found with numpy on a bigger picture (SIGN_SIZE). No
onnxruntime and no model download needed; the red light detector never used YOLO. Everything after (Confirm, the
message, stop_line_assist) is the same. Still only with the small model, like YOLO.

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
from openpilot.selfdrive.dashcam.stopsign_shape import SIGN_SIZE, find_stop_signs_shape

PARAM = "YoloStopSign"
RED_PARAM = "YoloRedLight"
SHAPE_PARAM = "StopSignShape"  # stop signs by their look (stopsign_shape.py) instead of YOLO: no onnxruntime, no model
STATUS_PATH = Path('/dev/shm/stopsign_status.json')
FRAME_PATH = Path('/dev/shm/stopsign_front.jpg')  # the USB front camera's newest frame, written by blindspotd
SERVICE = 'customReservedRawData2'
YOLO_VERSION = 1
STOP_CLASS = 11  # COCO 'stop sign'
RED_CAM = 'wide'  # red lights: the wide road camera only. It keeps the light in view right up to the line (the
                  # narrow one loses a light hung overhead as the car gets close) and at the stop, but sees it later:
                  # a light ~1 m tall is ~6 px of the 400 px picture at ~30 m
LIGHT_MID = (0.25, 0.85)  # only lights whose middle is in this part of the wide picture's width: ours, not a cross street's
                          # (wider to the right: a light on a far-right pole or mast arm read 0.82 across on a drive)
LIGHT_MAX_H = 0.4  # box height / picture height: taller isn't a traffic light (something at the wide camera's right edge,
                   # about half the picture tall, was tagged one all drive)
LIGHT_TOP = 0.5  # and whose middle is in the top half of the picture: a red light hangs above the road, brake lights are below
LIT_V, LIT_S = 150, 90  # a lit pixel: brightness and saturation (0-255). At night the middle of a light blows out to
                        # white (no saturation), so it's the coloured ring around it that counts
LAMP_MIN_PX, LAMP_MAX_PX = 4, 500  # pixels in one lit lamp at SNAP_SIZE (the lamps run at that size: a far-side red
                                   # light is ~5x5 there, ~2x2 at 640 px)
LAMP_BLOWN = 235  # at night a lamp's middle blows out to white: pixels this bright count as lamp, whatever the colour
LAMP_MAX_ASPECT = 2.5  # a lamp is round-ish: its box no longer than this times its width (or the other way)
LAMP_MIN_FILL = 0.25  # and fills at least this share of its box (a night lamp can be a ring round a white middle)
LAMP_RING = 2  # px round the lamp: its housing (wider reaches past a small far housing into the sky) ...
LAMP_RING_DARK = 0.6  # ... must be this much darker than the lamp (a traffic light's housing is black; a sign isn't)
NIGHT_V = 70  # median brightness of the lamps' search area below this: night (no blue sky to mistake for green)
NIGHT_GREEN_V, NIGHT_GREEN_S = 140, 60  # at night a green lamp's halo is dimmer and paler round a blown-out middle
NIGHT_RING_DARK = 1.0  # and its starburst covers the housing: at night the ring check is off for greens
NIGHT_GREEN_MAX_PX, NIGHT_GREEN_ASPECT = 2000, 4.0  # a night green is a tall starburst streak (~25x75 px). Greens
                                                   # only ever cancel a red, so a looser green can't start a stop
# Which colour our lights show: the strongest lamp wins, not any green. When our light is red the cross street's is
# green, and its lamps are often seen from the side (0.77-0.80 across on the Dec 11 SF stops), so 'any green cancels a
# red' called 12 of 23 real reds green on the Dec 11 stop snapshots (and 0-50% of the checks at each red stop). Each
# lamp counts its lit pixels, less the further its middle is from LIGHT_CENTRE across (LIGHT_CENTRE_K a picture-width);
# the strongest red against the strongest green, a tie to green. Dec 11 snapshots: 21/37 -> 32/37 right; at red stops
# red in 60-100% of the checks
LIGHT_CENTRE, LIGHT_CENTRE_K = 0.55, 2.0
RED_MIN_PX = 20  # a red lamp with fewer lit red pixels doesn't count: single far taillights at night (the Dec 11 freeway
                 # false reds were ~5x4 px, ~10 red px; real reds close enough to matter ~10x10, ~48). Freeway false
                 # reds on Dec 11: 14 -> 4
GREEN_MAX_WIDE = 1.4  # a 'green' this much wider than tall is a street name sign lit by a street light (teal, hue ~180,
                      # ~45x28 px), not a lamp: it cancelled a real red at night (Dec 11 evening drive)
GREEN_HUE, GREEN_V = (140, 205), 235  # a lit green lamp (blue-green): only this bright, or the sky counts (Dec 11 video)
LAMP_TOP = 0.43  # lamps only above this (share of the picture's height): the wide camera's horizon is ~0.47, and at
                 # night distant taillights sit at 0.43-0.50; a far-side red light read 0.40 (Dec 11 videos)
LAMP_PAIR_DY, LAMP_PAIR_DX = 0.012, 0.08  # a red lamp with a twin this level and this close beside it: taillights
LAMP_MAX_MASK = 6000  # more candidate pixels than this in our box (a sunset, a lit billboard): skip the frame
LIT_MIN_PX, LIT_MIN_FRAC = 3, 0.03  # at least this many lit pixels (and this share of the box) to call a colour
AMBER_HOLD = float('inf')  # off (was 4 s): with the lamps at full size a red reads red (hue ~345, Dec 11 video),
                          # and a steady amber light on a vehicle ahead was taken for a red light. Was:
                          # red or yellow (no green) in our box this long is a red light. The camera sees red LEDs as
                  # orange, which reads yellow; a real yellow lasts 3-5 s and only ever turns red
AMBER_GAP = 1.6  # s: a light not found for longer than this starts the AMBER_HOLD count over
RED_IN_A_ROW = 2  # a red light in this many wide-camera checks in a row (~0.5 s when the wide camera has them all,
                 # ~1 s when it takes turns for stop signs): one check alone isn't enough
LIT_WIN = 1.5  # and this many times more of the winning colour than the next
MIN_SCORE = 0.45
MIN_BOX_FRAC = 0.025  # box height / picture height: close enough to be the sign we're stopping for
HITS_NEEDED, HIT_WINDOW = 2, 2.5  # stop signs in this many checked frames within this many seconds (a check takes
                                 # ~0.45 s on the comma, so ~2 a second: 1.2 s left no room for one missed frame)
CAMS = ('narrow', 'wide')
LIGHTS_LOG_DIR = Path('/data/media/0/yolo_lights')  # every wide-camera check that finds a traffic light (lights log)
SEEN_KEEP = 10  # the status file keeps this many recent sightings, confirmed or not
CHECK_HZ = 4.0
FRAME_MAX_AGE = 1.0  # s: an older USB frame (camera unplugged, recorder off) isn't used: back to the road cameras
DECODE_SIZE = (640, 400)  # the camera's frame shrunk to fit this (YOLO's input is 416 anyway)
SNAP_SIZE = (1280, 800)  # stop snapshots: the wide camera at this size (lamps are only a few px at DECODE_SIZE)
SNAP_TOP = 0.55  # and only the top of it, where the lights hang
SNAP_DIR = Path('/data/media/0/yolo_lights/snaps')  # kept on the comma, never uploaded
SNAP_AFTER = 2.0  # s stopped (no car ahead) before the first snapshot
SNAP_EVERY = 8.0  # s between snapshots while still stopped
SNAP_PER_STOP = 4  # at most this many while stopped, plus one as the car moves off (the light gone green)
SNAP_KEEP = 600  # files: the oldest go first (~60-120 KB each)
SNAP_LEAD_M = 25.0  # a car ahead closer than this: not a stop at the light's line, no snapshot
PARAMS_EVERY = 2.0
THREADS = 2


def small_model(params) -> bool:
  """The small model is driving: no chestnut loading or running."""
  return not (params.get_bool("ChestnutActive") or params.get_bool("ChestnutLoading"))


def find_stop_signs(out: np.ndarray, ratio: float, img_h: int, min_score: float = MIN_SCORE,
                    min_box_frac: float = MIN_BOX_FRAC, cls: int = STOP_CLASS) -> list[tuple[float, tuple[int, int, int, int]]]:
  """YOLOX's raw output (3549 x 85) -> [(score, (x0, y0, x1, y1))] of stop signs (or class cls) big enough to be
  close, best first."""
  scores = out[:, 4] * out[:, 5 + cls]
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


def lit_hues(rgb: np.ndarray, box) -> tuple[np.ndarray, int]:
  """The hues (degrees) of the lit pixels inside a traffic light's box, and the box's size in pixels."""
  h, w = rgb.shape[:2]
  x0, y0, x1, y1 = box
  x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
  if x1 - x0 < 2 or y1 - y0 < 2:
    return np.zeros(0, np.float32), 0
  c = rgb[y0:y1, x0:x1].reshape(-1, 3).astype(np.int32)
  mx, mn = c.max(1), c.min(1)
  sat = np.where(mx > 0, (mx - mn) * 255 // np.maximum(mx, 1), 0)
  lit = (mx >= LIT_V) & (sat >= LIT_S)
  if not lit.any():
    return np.zeros(0, np.float32), len(c)
  r, g, b = c[lit, 0], c[lit, 1], c[lit, 2]
  d = np.maximum((mx - mn)[lit], 1).astype(np.float32)
  m = mx[lit]
  return np.where(m == r, ((g - b) / d) % 6, np.where(m == g, (b - r) / d + 2, (r - g) / d + 4)) * 60, len(c)


def colour_counts(rgb: np.ndarray, box) -> tuple[dict, int]:
  """Lit pixels of each colour inside a traffic light's box, and the box's size in pixels."""
  hue, n_px = lit_hues(rgb, box)
  return {'red': int(((hue < 20) | (hue >= 330)).sum()), 'yellow': int(((hue >= 20) & (hue < 70)).sum()),
          'green': int(((hue >= 110) & (hue < 210)).sum())}, n_px  # a traffic green is blue-green


def colour_from_counts(counts: dict, n_px: int) -> str | None:
  """'red', 'yellow', 'green', or None (not sure: too few lit pixels, or no clear winner)."""
  if n_px == 0:
    return None
  best, second = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:2]
  if best[1] == 0 or best[1] < max(LIT_MIN_PX, LIT_MIN_FRAC * n_px) or best[1] < LIT_WIN * second[1]:
    return None
  return best[0]


def red_yellow_green(rgb: np.ndarray, box) -> str | None:
  """The colour a traffic light shows, from its lit pixels inside the box: 'red', 'yellow', 'green', or None (not
  sure: too few lit pixels, or no clear winner)."""
  return colour_from_counts(*colour_counts(rgb, box))


def describe_lights(lights, rgb: np.ndarray) -> list[dict]:
  """Every traffic light YOLO found, for the lights log: score, box, where its middle is across the picture (0-1),
  whether that's in our box (LIGHT_MID across, LIGHT_TOP up and down), the lit pixels of each colour and the colour
  called (None: not sure)."""
  h, w = rgb.shape[:2]
  out = []
  for score, box in lights:
    counts, n_px = colour_counts(rgb, box)
    hue, _ = lit_hues(rgb, box)
    out.append({'hue': None if not len(hue) else int(round(float(np.median(hue)))),
                'score': round(float(score), 2), 'box': [int(v) for v in box],
                'cx': round((box[0] + box[2]) / 2 / w, 2), 'cy': round((box[1] + box[3]) / 2 / h, 2),
                'ours': in_our_box(box, w, h), 'px': n_px, 'lit': counts,
                'colour': colour_from_counts(counts, n_px)})
  return out


def log_lights(entry: dict, log_dir: Path | None = None) -> None:
  """One line of the lights log (JSON), in a file a day. Kept on the comma: never uploaded."""
  log_dir = LIGHTS_LOG_DIR if log_dir is None else log_dir
  try:
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(log_dir / time.strftime('%Y-%m-%d.jsonl'), 'a') as f:
      f.write(json.dumps(entry) + '\n')
  except OSError:
    pass  # a full disk or a read-only mount: the detector keeps going


def _blobs(mask: np.ndarray) -> list[list[tuple[int, int]]]:
  """Pixels of a mask grouped into 8-connected blobs (union-find: the comma has no scipy or OpenCV here)."""
  ys, xs = np.nonzero(mask)
  pts = list(zip(ys.tolist(), xs.tolist()))
  idx = {p: i for i, p in enumerate(pts)}
  parent = list(range(len(pts)))

  def find(a: int) -> int:
    while parent[a] != a:
      parent[a] = parent[parent[a]]
      a = parent[a]
    return a

  for i, (y, x) in enumerate(pts):
    for nb in ((y - 1, x - 1), (y - 1, x), (y - 1, x + 1), (y, x - 1)):
      j = idx.get(nb)
      if j is not None:
        ri, rj = find(i), find(j)
        if ri != rj:
          parent[ri] = rj
  groups: dict[int, list[tuple[int, int]]] = {}
  for i, p in enumerate(pts):
    groups.setdefault(find(i), []).append(p)
  return list(groups.values())


def find_lamps(rgb: np.ndarray) -> list[tuple[float, tuple[int, int, int, int]]]:
  """Lit traffic-light lamps in our box (the top half, LIGHT_MID across), no YOLO: small, round-ish blobs of bright,
  saturated red, orange, yellow or green (or blown-out white at night) in a dark housing. (score, box) like YOLO's, so
  everything after (colour, light_state, the red light tracker, the lights log) works the same. The colour is read
  from the box later (red_yellow_green); a white blob with no colour round it (a street light) reads None."""
  h, w = rgb.shape[:2]
  bx0, bx1, by1 = int(LIGHT_MID[0] * w), int(LIGHT_MID[1] * w), int(min(LIGHT_TOP, LAMP_TOP) * h)
  roi = rgb[:by1, bx0:bx1].astype(np.int32)
  mx, mn = roi.max(2), roi.min(2)
  sat = (mx - mn) * 255 // np.maximum(mx, 1)
  r, g, b = roi[..., 0], roi[..., 1], roi[..., 2]
  d = np.maximum(mx - mn, 1).astype(np.float32)
  hue = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60
  warm = (hue < 70) | (hue >= 330)  # red, orange, amber
  night = float(np.median(mx)) < NIGHT_V
  green_hue = (hue >= GREEN_HUE[0]) & (hue < GREEN_HUE[1])
  if night:
    green = green_hue & (mx >= NIGHT_GREEN_V) & (sat >= NIGHT_GREEN_S)
  else:
    green = green_hue & (mx >= GREEN_V) & (sat >= LIT_S)  # much brighter than blue sky (~200, hue ~200)
  mask = ((mx >= LIT_V) & warm & (sat >= LIT_S)) | green | (mx >= LAMP_BLOWN)
  if mask.sum() > LAMP_MAX_MASK:
    return []
  v_full = rgb.max(2)
  lamps = []
  for blob in _blobs(mask):
    n = len(blob)
    ys, xs = [p[0] for p in blob], [p[1] for p in blob]
    is_green = night and int(green[ys, xs].sum()) * 3 >= n
    if not LAMP_MIN_PX <= n <= (NIGHT_GREEN_MAX_PX if is_green else LAMP_MAX_PX):
      continue
    y0, y1, x0, x1 = min(ys), max(ys) + 1, min(xs) + bx0, max(xs) + 1 + bx0
    bw, bh = x1 - x0, y1 - y0
    if max(bw, bh) > (NIGHT_GREEN_ASPECT if is_green else LAMP_MAX_ASPECT) * min(bw, bh) or n < LAMP_MIN_FILL * bw * bh:
      continue
    if bw > GREEN_MAX_WIDE * bh and bw >= 6 and int(green[ys, xs].sum()) * 2 >= n:
      continue  # a lit street name sign
    lamp_v = float(np.mean([mx[p] for p in blob]))
    ry0, ry1, rx0, rx1 = max(0, y0 - LAMP_RING), min(h, y1 + LAMP_RING), max(0, x0 - LAMP_RING), min(w, x1 + LAMP_RING)
    outer = v_full[ry0:ry1, rx0:rx1].astype(np.float32)
    ring_n = outer.size - bw * bh
    if ring_n <= 0:
      continue
    ring_v = (outer.sum() - v_full[y0:y1, x0:x1].astype(np.float32).sum()) / ring_n
    if ring_v > (NIGHT_RING_DARK if is_green else LAMP_RING_DARK) * lamp_v:
      continue
    lamps.append((round(1.0 - ring_v / max(lamp_v, 1.0), 2), (x0, y0, x1, y1)))  # score: how much the lamp stands out
  return drop_pairs(lamps, rgb)


def drop_pairs(lamps, rgb: np.ndarray):
  """Red lamps that come in level pairs side by side are a car's taillights, not a traffic light: both go."""
  h, w = rgb.shape[:2]
  warm = [i for i, (_, box) in enumerate(lamps) if red_yellow_green(rgb, box) in ('red', 'yellow')]
  mid = {i: ((lamps[i][1][0] + lamps[i][1][2]) / 2 / w, (lamps[i][1][1] + lamps[i][1][3]) / 2 / h) for i in warm}
  paired = {i for i in warm for j in warm if i != j and abs(mid[i][1] - mid[j][1]) <= LAMP_PAIR_DY
            and 0.005 < abs(mid[i][0] - mid[j][0]) <= LAMP_PAIR_DX}
  return [lamp for i, lamp in enumerate(lamps) if i not in paired]


def in_our_box(box, w: int, h: int) -> bool:
  """A light whose middle is in our box: the middle of the picture across (LIGHT_MID) and its top half (LIGHT_TOP),
  and no taller than LIGHT_MAX_H."""
  cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
  return LIGHT_MID[0] * w <= cx <= LIGHT_MID[1] * w and cy <= LIGHT_TOP * h and box[3] - box[1] <= LIGHT_MAX_H * h


def lamp_weight(box, w: int, counts: dict, colour: str) -> float:
  """How much a lamp of ours counts: its lit pixels of its colour, less the further it is from LIGHT_CENTRE across."""
  cx = (box[0] + box[2]) / 2 / w
  return counts[colour] * max(0.0, 1.0 - LIGHT_CENTRE_K * abs(cx - LIGHT_CENTRE))


def light_state(lights, rgb: np.ndarray) -> tuple[str | None, float | None]:
  """What our lights show, for the red light tracker: the strongest lamp in our box decides (lamp_weight) between red
  and green, a tie to green (a red arrow next to our green isn't ours to stop for); reds under RED_MIN_PX lit pixels
  don't count. ('green' or 'red', that colour's best score), else ('yellow', best yellow score) (a red that reads
  orange, or a real yellow), else (None, None)."""
  h, w = rgb.shape[:2]
  best: dict[str, float] = {}
  weight: dict[str, float] = {}
  for score, box in lights:
    if not in_our_box(box, w, h):
      continue
    counts, n_px = colour_counts(rgb, box)
    colour = colour_from_counts(counts, n_px)
    if colour is None or (colour == 'red' and counts['red'] < RED_MIN_PX):
      continue
    best[colour] = max(best.get(colour, 0.0), float(score))
    weight[colour] = max(weight.get(colour, 0.0), lamp_weight(box, w, counts, colour))
  if 'green' in best and weight['green'] >= weight.get('red', 0.0):
    return 'green', best['green']
  for colour in ('red', 'yellow'):
    if colour in best:
      return colour, best[colour]
  return None, None


def find_red_light(lights, rgb: np.ndarray) -> float | None:
  """The best score of a red light of ours, or None: light_state's call (the strongest lamp, so a cross street's green
  seen from the side doesn't hide our red, and our own green beats a red arrow beside it)."""
  state, score = light_state(lights, rgb)
  return score if state == 'red' else None


def payload(found, red: float | None = None) -> bytes:
  """One message: version, stop sign 0/1, score in %, box height / 4 (px, capped at 255), red light 0/1, its score %."""
  light = bytes((1, min(100, int(round(red * 100))))) if red is not None else bytes((0, 0))
  if not found:
    return bytes((YOLO_VERSION, 0, 0, 0)) + light
  score, (x0, y0, x1, y1) = found[0]
  return bytes((YOLO_VERSION, 1, min(100, int(round(score * 100))), min(255, max(0, (y1 - y0) // 4)))) + light


def parse(raw: bytes) -> bool:
  """A message reports a stop sign (stop_line_assist reads it this way)."""
  return len(raw) >= 2 and raw[0] == YOLO_VERSION and raw[1] == 1


def parse_red(raw: bytes) -> bool:
  """A message reports a confirmed red light."""
  return len(raw) >= 5 and raw[0] == YOLO_VERSION and raw[4] == 1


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


class InARow:
  """A red light in `needed` checks of its camera in a row: any check without one starts over. Stricter than Confirm
  (a red-ish flicker of an LED light, a tail light or night glare rarely lasts several checks in a row)."""
  def __init__(self, needed: int = RED_IN_A_ROW):
    self.needed, self.n = needed, 0

  def update(self, seen: bool) -> bool:
    self.n = self.n + 1 if seen else 0
    return self.n >= self.needed


class RedTracker:
  """A red light of ours: red in RED_IN_A_ROW wide-camera checks in a row, or red or yellow (never green) for
  AMBER_HOLD s, with no gap longer than AMBER_GAP without the light. Green starts everything over."""
  def __init__(self, needed: int = RED_IN_A_ROW, hold: float = AMBER_HOLD, gap: float = AMBER_GAP):
    self.needed, self.hold, self.gap = needed, hold, gap
    self.n, self.since, self.last = 0, None, None

  def update(self, state: str | None, now: float) -> bool:
    if state == 'green':
      self.n, self.since, self.last = 0, None, None
      return False
    self.n = self.n + 1 if state == 'red' else 0
    if state in ('red', 'yellow'):
      if self.since is None or self.last is None or now - self.last > self.gap:
        self.since = now
      self.last = now
      return self.n >= self.needed or now - self.since >= self.hold
    if self.last is not None and now - self.last > self.gap:
      self.since = self.last = None
    return False


class StopSnaps:
  """When to save a snapshot of the wide camera: stopped (driver or openpilot) with no car close ahead, SNAP_AFTER s
  in, then every SNAP_EVERY s up to SNAP_PER_STOP, and once more as the car moves off. Mostly red lights: the
  pictures the red light detector is tuned on."""
  def __init__(self):
    self.stopped_at, self.taken, self.next_at = None, 0, 0.0

  def update(self, v_ego: float, lead_close: bool, now: float) -> str | None:
    """'stop' or 'go' when a snapshot is due, else None."""
    if v_ego < 0.3:
      if self.stopped_at is None:
        self.stopped_at, self.taken, self.next_at = now, 0, now + SNAP_AFTER
      if not lead_close and self.taken < SNAP_PER_STOP and now >= self.next_at:
        self.taken += 1
        self.next_at = now + SNAP_EVERY
        return 'stop'
      return None
    if self.stopped_at is not None and v_ego > 1.0:
      took = self.taken
      self.stopped_at, self.taken = None, 0
      if took:
        return 'go'
    return None


def save_snap(rgb: np.ndarray, kind: str, meta: dict, snap_dir: Path | None = None) -> Path | None:
  """The top SNAP_TOP of a wide-camera picture as a JPEG (time_kind.jpg) and a line in snaps.jsonl; the oldest past
  SNAP_KEEP are deleted."""
  from PIL import Image
  snap_dir = SNAP_DIR if snap_dir is None else snap_dir
  try:
    snap_dir.mkdir(parents=True, exist_ok=True)
    name = time.strftime('%Y%m%d_%H%M%S') + f'_{kind}.jpg'
    top = rgb[:int(SNAP_TOP * rgb.shape[0])]
    Image.fromarray(np.ascontiguousarray(top)).save(snap_dir / name, quality=85)
    with open(snap_dir / 'snaps.jsonl', 'a') as f:
      f.write(json.dumps({'file': name, 'kind': kind, **meta}) + '\n')
    files = sorted(snap_dir.glob('*.jpg'))
    for old in files[:max(0, len(files) - SNAP_KEEP)]:
      old.unlink(missing_ok=True)
    return snap_dir / name
  except Exception:
    return None  # a full disk: the detector keeps going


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


def pick_cam(want_signs: bool, want_red: bool, usb_live: bool, road, turns: 'Turns', now: float, tick: int) -> str | None:
  """Which camera this check reads. Red lights come from the wide road camera only (RED_CAM); stop signs as before
  (the USB front camera when it's live, else narrow and wide taking turns). With both on and the USB camera live,
  the USB camera and the wide one take turns."""
  wide = RED_CAM if RED_CAM in road else None
  if want_red and not want_signs:
    return wide
  if usb_live:
    return 'usb' if not (want_red and wide) or tick % 2 else wide
  return turns.pick(now, road)


class StopSignDetector:
  def __init__(self, path: Path = pedestrians.MODEL_PATH, threads: int = THREADS):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads  # the small model and the rest of openpilot keep the other cores
    self.sess = ort.InferenceSession(str(path), opts, providers=['CPUExecutionProvider'])
    self.input = self.sess.get_inputs()[0].name

  def detect(self, rgb: np.ndarray):
    return self.detect_all(rgb)[0]

  def detect_all(self, rgb: np.ndarray, lights: bool = True, lamp_rgb: np.ndarray | None = None,
                 sign_rgb: np.ndarray | None = None):
    """One YOLO pass for stop signs, and the lamp finder for traffic lights: (stop signs, score of a red light of ours
  or None)."""
    self.last_lights, self.last_state = [], (None, None)
    x, r = pedestrians.letterbox(rgb)
    out = self.sess.run(None, {self.input: x})[0][0]
    signs = find_stop_signs(out, r, rgb.shape[0])
    if not lights:
      return signs, None
    lamp_rgb = rgb if lamp_rgb is None else lamp_rgb  # the lamps: at SNAP_SIZE when given (YOLO stays at 640)
    found = find_lamps(lamp_rgb)  # red lights: the lamps themselves, not YOLO (it hardly ever found a red signal, Dec 11)
    self.last_lights = found
    self.last_state = light_state(found, lamp_rgb)
    return signs, find_red_light(found, lamp_rgb)


class ShapeDetector:
  """StopSignDetector without YOLO (StopSignShape): stop signs by their look (stopsign_shape.py) on a bigger picture
  (SIGN_SIZE: a far sign's letters need the pixels), traffic lights by the lamp finder as before. Boxes come back in
  the DECODE_SIZE picture's pixels like YOLO's, so the status file and the message read the same."""
  def __init__(self):
    self.last_lights, self.last_state = [], (None, None)

  def detect(self, rgb: np.ndarray):
    return self.detect_all(rgb, lights=False)[0]

  def detect_all(self, rgb: np.ndarray, lights: bool = True, lamp_rgb: np.ndarray | None = None,
                 sign_rgb: np.ndarray | None = None):
    self.last_lights, self.last_state = [], (None, None)
    big = rgb if sign_rgb is None else sign_rgb
    k = DECODE_SIZE[1] / big.shape[0] if big.shape[0] > DECODE_SIZE[1] else 1.0
    signs = [(sc, tuple(int(round(v * k)) for v in box)) for sc, box in find_stop_signs_shape(big)]
    if not lights:
      return signs, None
    lamp_rgb = rgb if lamp_rgb is None else lamp_rgb
    found = find_lamps(lamp_rgb)
    self.last_lights = found
    self.last_state = light_state(found, lamp_rgb)
    return signs, find_red_light(found, lamp_rgb)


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
  sign_shrink = {c: FrameShrinker(SIGN_SIZE) for c in streams}  # StopSignShape: the bigger picture for the sign check
  snap_shrink, snaps, snap_due = FrameShrinker(SNAP_SIZE), StopSnaps(), None
  sm = messaging.SubMaster(['carState', 'radarState', 'selfdriveState'])
  last_frame_id = dict.fromkeys(streams, -1)
  turns = Turns()
  usb_mtime = 0
  det = None
  next_try = 0.0
  mode = 'starting'
  confirm, red_tracker = Confirm(), RedTracker()
  next_params, small = 0.0, False
  want_signs, want_red, shape = True, False, False
  last_red = None
  tick = 0
  ms_avg, last_stop = None, None
  seen: list[dict] = []
  errors, last_error, next_error_log = 0, None, 0.0
  cloudlog.info("stopsignd: started")
  while True:
    now = time.monotonic()
    sm.update(0)
    lead = sm['radarState'].leadOne
    due = snaps.update(sm['carState'].vEgo, bool(lead.present) and lead.dRel < SNAP_LEAD_M, now)
    snap_due = due or snap_due  # taken on the next wide-camera frame
    if now >= next_params:
      small = small_model(params)
      want_signs, want_red = params.get_bool(PARAM), params.get_bool(RED_PARAM)
      shape = params.get_bool(SHAPE_PARAM)
      if det is not None and isinstance(det, ShapeDetector) != shape:  # switched: the other detector
        det, next_try = None, 0.0
      next_params = now + PARAMS_EVERY
    if not small:
      mode = 'chestnut (big model): off'
    elif det is None:
      if now >= next_try:
        try:
          det = ShapeDetector() if shape else StopSignDetector()
          cloudlog.info("stopsignd: " + ("stop signs by their look (no YOLO)" if shape else "model loaded"))
        except Exception as e:  # no onnxruntime, or the model not downloaded yet (setup)
          mode = f'no detector: {e!r}'[:200]
          cloudlog.warning(f"stopsignd: {mode}")
          next_try = now + 60.0
    else:
      jpeg, usb_mtime, usb_live = read_frame(FRAME_PATH, usb_mtime, time.time())  # noqa: TID251
      rgb, hi, sign_rgb = None, None, None
      road = [] if usb_live and not want_red else [c for c, cl in clients.items() if cl.is_connected() or cl.connect(False)]
      tick += 1
      cam = pick_cam(want_signs, want_red, usb_live, road, turns, now, tick)
      available = (['usb'] if usb_live and want_signs else []) + \
        [c for c in road if (want_signs and not usb_live) or (want_red and c == RED_CAM)]
      if cam == 'usb':
        if jpeg is not None:
          try:
            rgb = decode_jpeg(jpeg)
            if shape:
              sign_rgb = decode_jpeg(jpeg, SIGN_SIZE)
          except Exception:
            pass  # a frame caught mid-write: the next one
      elif cam is not None:
        buf = clients[cam].recv(timeout_ms=100)
        if buf is not None and clients[cam].frame_id != last_frame_id[cam]:
          last_frame_id[cam] = clients[cam].frame_id
          hi = snap_shrink(buf) if cam == RED_CAM else None  # the lamps at full size, and the stop snapshots
          if shape and want_signs:  # the sign check's bigger picture (the wide camera's is hi, the same size)
            sign_rgb = hi if hi is not None and hi.shape[1] == SIGN_SIZE[0] else sign_shrink[cam](buf)
          rgb = sign_rgb if sign_rgb is not None and cam != RED_CAM else shrink[cam](buf)  # the small one: YOLO and lamps
          if cam == RED_CAM and snap_due:  # stop snapshots, for tuning the red light detector (kept on the comma)
            save_snap(hi, snap_due, {'t': round(time.time(), 1),  # noqa: TID251
                      'v': round(sm['carState'].vEgo, 1), 'engaged': sm['selfdriveState'].enabled,
                      'lead_m': round(lead.dRel, 1) if lead.present else None})
            snap_due = None
      if rgb is None:
        mode = 'waiting for the usb front camera' if usb_live else 'waiting for the road cameras'
      else:
        mode = 'checking ' + ' + '.join(available)
        try:
          t0 = time.monotonic()
          found, red = det.detect_all(rgb, cam == RED_CAM, hi, sign_rgb)  # traffic lights: the wide camera only, logged even with red lights off
          if not want_signs:
            found = []
          ms = 1000 * (time.monotonic() - t0)
          ms_avg = ms if ms_avg is None else 0.9 * ms_avg + 0.1 * ms
          stop = confirm.update(bool(found), now)
          state, light_score = det.last_state if cam == RED_CAM else (None, None)
          red_seen = cam == RED_CAM and red_tracker.update(state, now)  # tracked whatever the switch, for the lights log
          red_ok = want_red and red_seen  # red light stops: only with the switch on
          red = light_score if red_seen else None
          if cam == RED_CAM and det.last_lights:  # the lights log records all the time, whatever the red light switch
            lamp_rgb = rgb if hi is None else hi
            log_lights({'t': round(time.time(), 2), 'size': [lamp_rgb.shape[1], lamp_rgb.shape[0]],  # noqa: TID251
                        'lights': describe_lights(det.last_lights, lamp_rgb),
                        'state': state, 'red': None if red is None else round(red, 2), 'would_stop': bool(red_seen),
                        'confirmed': bool(red_ok), 'switch': want_red})
          if red_ok:
            last_red = {'t': round(time.time(), 1), 'cam': cam, 'score': round(red, 2)}  # noqa: TID251
          if cam != 'usb' and want_signs:
            turns.result(cam, bool(found), stop, now)
          if found:  # noted before sending, so the status file keeps sightings even if sending fails
            seen = (seen + [{'t': round(time.time(), 1), 'cam': cam, 'score': round(found[0][0], 2),  # noqa: TID251
                             'h': found[0][1][3] - found[0][1][1], 'confirmed': stop}])[-SEEN_KEEP:]
          if stop:
            last_stop = {'t': round(time.time(), 1), 'cam': cam, 'score': round(found[0][0], 2),  # noqa: TID251
                         'box': found[0][1]}
          pm.send(SERVICE, build_message(messaging, payload(found if stop else [], red if red_ok else None)))
        except Exception as e:
          errors += 1
          last_error = repr(e)[:200]
          if now >= next_error_log:  # once a minute, not on every frame (a drive log had 3600 of the same one)
            cloudlog.exception(f"stopsignd: frame failed ({errors} so far)")
            next_error_log = now + 60.0
    write_status({'mode': mode, 'ms': None if ms_avg is None else round(ms_avg), 'last_stop': last_stop, 'last_red': last_red,
                  'seen': seen, 'errors': errors, 'last_error': last_error})
    time.sleep(max(0.0, 1.0 / CHECK_HZ - (time.monotonic() - now)))


def _fit_rgb(rgb: np.ndarray, size: tuple[int, int] = DECODE_SIZE) -> np.ndarray:
  from PIL import Image
  h, w = rgb.shape[:2]
  r = min(size[0] / w, size[1] / h)
  return np.asarray(Image.fromarray(rgb).resize((max(2, int(w * r)), max(2, int(h * r))), Image.BILINEAR))


def scan(video: Path, every: float = 0.25, model: Path = pedestrians.MODEL_PATH, shape: bool = False,
         compare: bool = False) -> list:
  """Stop signs in a recorded video (a route's fcamera.hevc: the narrow camera): prints each, saves a picture with
  the box (stopsigns/ next to it). shape: by their look (StopSignShape) instead of YOLO. compare: both on every frame,
  printing each frame where either sees one (YOLO / shape) and the totals."""
  from openpilot.selfdrive.dashcam import small
  if compare:
    return _compare(video, every, model)
  det = ShapeDetector() if shape else StopSignDetector(model)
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
    full = frame.to_ndarray(format='rgb24')
    rgb = _fit_rgb(full)
    t0 = time.monotonic()
    found = det.detect_all(rgb, False, None, _fit_rgb(full, SIGN_SIZE))[0] if shape else det.detect(rgb)
    times.append(time.monotonic() - t0)
    t = n / fps
    if confirm.update(bool(found), t):
      hits.append((t, found))
      pedestrians.draw(rgb, [('stop sign', sc, b) for sc, b in found], out_dir / f"{video.stem}_{int(t // 60):02d}m{t % 60:04.1f}s.jpg")
      print(f"{int(t // 60):02d}:{t % 60:04.1f}  stop sign {found[0][0]:.2f}, {found[0][1][3] - found[0][1][1]} px tall")
  if times:
    print(f"{len(hits)} stop sign moments; {1000 * sum(times) / len(times):.0f} ms a frame ({len(times)} checked); pictures in {out_dir}")
  return hits


def _compare(video: Path, every: float, model: Path) -> list:
  from openpilot.selfdrive.dashcam import small
  yolo, look = StopSignDetector(model), ShapeDetector()
  c = small._av().open(str(video))
  st = c.streams.video[0]
  fps = 20.0 if video.suffix == '.hevc' else float(st.average_rate or 20)
  step = max(1, round(fps * every))
  rows, n_both, n_yolo, n_look = [], 0, 0, 0
  for n, frame in enumerate(c.decode(st)):
    if n % step:
      continue
    full = frame.to_ndarray(format='rgb24')
    rgb = _fit_rgb(full)
    a = yolo.detect(rgb)
    b = look.detect_all(rgb, False, None, _fit_rgb(full, SIGN_SIZE))[0]
    if a or b:
      t = n / fps
      n_both, n_yolo, n_look = n_both + bool(a and b), n_yolo + bool(a and not b), n_look + bool(b and not a)
      rows.append((t, a, b))
      f = lambda x: f"{x[0][0]:.2f} {x[0][1][3] - x[0][1][1]}px" if x else '-'  # noqa: E731
      print(f"{int(t // 60):02d}:{t % 60:04.1f}  yolo {f(a):12}  shape {f(b)}")
  print(f"frames with a stop sign: both {n_both}, only yolo {n_yolo}, only shape {n_look}")
  return rows


def cli(argv=None) -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest='cmd')
  sub.add_parser('setup', help="download the model (shared with the pedestrian test)")
  sc = sub.add_parser('scan', help="find stop signs in a recorded video (a route\'s fcamera.hevc)")
  sc.add_argument('video', type=Path)
  sc.add_argument('--every', type=float, default=0.25, help="seconds between checked frames")
  sc.add_argument('--shape', action='store_true', help="stop signs by their look (no YOLO, StopSignShape)")
  sc.add_argument('--compare', action='store_true', help="YOLO and the look side by side (needs the YOLO model)")
  args = ap.parse_args(argv)
  if args.cmd == 'setup':
    print(f"model at {pedestrians.setup()}")
  elif args.cmd == 'scan':
    scan(args.video, args.every, shape=args.shape, compare=args.compare)
  else:
    main()
  return 0


if __name__ == '__main__':
  sys.exit(cli())
