"""Stop signs without YOLO: the sign's own look, found in the camera picture with numpy alone (no onnxruntime, no
model download, a few tens of ms a check). stopsignd.py uses it instead of YOLO with StopSignShape on.

A stop sign always looks the same: a red octagon with a thin white rim and white STOP across its middle, on a post
beside the road with its bottom above the driver's eyes (US: 5-7 ft). Each check (find_stop_signs_shape):

1. red pixels: clearly redder than green and blue (a faded, pinkish sign too), not too dark
2. red blobs (blobs: runs of red in each row joined to the overlapping runs of the row above), each one checked:
   - size: at least SIGN_MIN_H px tall (at SIGN_SIZE on the narrow camera, ~40 m for a 30 in sign) and not
     enormous (a red truck filling the picture)
   - above the horizon: the box's bottom above SIGN_MAX_BOTTOM of the picture's height. A sign's bottom is higher
     than the camera, so it never goes below the horizon however far or close; tail lights, brake lights and red
     cars are lower than the camera, so they're always below it
   - about as wide as tall (SIGN_ASPECT: a sign turned a little toward a diagonal street looks narrower; a cross
     street's sign seen edge-on is a sliver and doesn't count)
   - an octagon's fill: red is SIGN_FILL of its box (the letters and the rim are white), and its four corners are
     not red (cut corners: a red rectangle - a car, a truck, a billboard - is red right into its corners)
   - letters: across the middle of the sign, light (white) pixels in SIGN_MIN_RUNS or more separate runs, none
     wider than SIGN_MAX_RUN of the sign (S, T, O, P: several strokes). A do-not-enter sign has one wide white bar;
     a red traffic lamp at night is red round one white middle; neither counts
   - the white rim just outside the red counts toward the score but isn't required (it's 1 px on a far sign)

(score, (x0, y0, x1, y1)) like YOLO's, best first, so stopsignd's Confirm (HITS_NEEDED checks within HIT_WINDOW s) and
everything after work the same. Untuned on real drives yet: check a recorded drive with
  python -m openpilot.selfdrive.dashcam.stopsignd scan --shape <segment>/fcamera.hevc
or both side by side (needs the YOLO model):
  python -m openpilot.selfdrive.dashcam.stopsignd scan --compare <segment>/fcamera.hevc
"""
import numpy as np

SIGN_SIZE = (1280, 800)  # the camera's frame shrunk to fit this for the check (the comma four's narrow camera,
                         # OS04C10: 1344 x 760 -> 1280 x 724, focal ~1090 px; an OX03C10 one: 1928 x 1208)
SIGN_TOP = 0.05  # rows searched: from this share of the picture's height (the bonnet-side edge of the sky) ...
SIGN_MAX_BOTTOM = 0.56  # ... and a sign's box must end above this share (the horizon, ~0.5, plus the comma's tilt)
RED_MIN = 50  # a red pixel: red at least this bright (0-255; a sign in shade or in the headlights at night) ...
RED_OVER_G, RED_OVER_B = 45, 35  # ... and this much more red than green and than blue (stop-sign red ~190/30/40,
                                 # faded ~200/90/100; orange, brown and skin tones are under it)
RED_MAX_PX = 60000  # more red pixels than this in the search area (a sunset, a red truck alongside): skip the frame
SIGN_MIN_H = 20  # px tall at SIGN_SIZE (a 30 in sign ~40 m out on the OS04C10 narrow camera). Its letters read from
                 # ~24 px (~34 m; a 36 in sign ~41 m), ~29 px on compressed video (scan of an fcamera.hevc)
SIGN_MAX_H = 0.5  # share of the picture's height: taller is too close to matter, or not a sign
SIGN_ASPECT = (0.62, 1.3)  # width / height
SIGN_FILL = (0.42, 0.86)  # red pixels / box area (a red octagon with white letters ~0.6-0.75; a full rectangle ~1)
CORNER = 0.18  # the corner triangles checked: legs this share of the box's width and height ...
CORNER_MAX_RED = 0.35  # ... and at most this share of them red
BAND = (0.36, 0.64)  # the rows of the sign where the letters are (share of its height)
LIGHT_OF_RED = 0.6  # a letter pixel: its dimmest colour at least this share of the sign's red (white is bright in all
                    # three colours, red only in one; the same in shade and in the headlights) ...
LIGHT_MAX_SAT = 0.45  # ... and pale (saturation 0-1; white letters, not more red)
SIGN_MIN_RUNS = 2  # light runs across a letters row (S T O P: 3-6 when sharp; 2 when far and blurred)
SIGN_MAX_RUN = 0.42  # share of the sign's width: a wider white run is a bar (do not enter), not letters
SIGN_ROWS_OK = 0.5  # share of the letters rows that must look like letters
RIM = 0.08  # the white rim: this share of the sign's size just outside the red, on its four flat sides


def red_mask(rgb: np.ndarray) -> np.ndarray:
  c = rgb.astype(np.int16)
  r, g, b = c[..., 0], c[..., 1], c[..., 2]
  return (r >= RED_MIN) & (r - g >= RED_OVER_G) & (r - b >= RED_OVER_B)


def blobs(mask: np.ndarray, min_h: int = 2) -> list[tuple[int, int, int, int, int]]:
  """Connected red regions (8-neighbour) as (x0, y0, x1, y1, pixels), x1/y1 exclusive. Works on runs of each row, so a
  big region costs its rows, not its pixels."""
  runs: list[tuple[int, int, int]] = []  # (row, start, end)
  row_runs: list[list[int]] = []
  for y in range(mask.shape[0]):
    m = mask[y]
    idx: list[int] = []
    if m.any():
      d = np.diff(np.concatenate(([0], m.view(np.int8), [0])))
      for s, e in zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0], strict=True):
        idx.append(len(runs))
        runs.append((y, int(s), int(e)))
    row_runs.append(idx)
  parent = list(range(len(runs)))

  def find(a: int) -> int:
    while parent[a] != a:
      parent[a] = parent[parent[a]]
      a = parent[a]
    return a

  for y in range(1, len(row_runs)):
    prev = row_runs[y - 1]
    if not prev:
      continue
    j = 0
    for i in row_runs[y]:
      _, s, e = runs[i]
      while j < len(prev) and runs[prev[j]][2] < s:  # runs above ending before this one starts (with a diagonal step)
        j += 1
      k = j
      while k < len(prev) and runs[prev[k]][1] <= e:
        ri, rk = find(i), find(prev[k])
        if ri != rk:
          parent[ri] = rk
        k += 1
  out: dict[int, list[int]] = {}
  for i, (y, s, e) in enumerate(runs):
    r = find(i)
    b = out.get(r)
    if b is None:
      out[r] = [s, y, e, y + 1, e - s]
    else:
      b[0], b[1], b[2], b[3], b[4] = min(b[0], s), min(b[1], y), max(b[2], e), max(b[3], y + 1), b[4] + e - s
  return [tuple(b) for b in out.values() if b[3] - b[1] >= min_h]  # type: ignore[misc]


def _corners_red(m: np.ndarray) -> float:
  """Share of red in the box's four corner triangles."""
  h, w = m.shape
  yy, xx = np.mgrid[0:h, 0:w]
  u, v = xx / max(w - 1, 1), yy / max(h - 1, 1)
  near = np.minimum(u, 1 - u) + np.minimum(v, 1 - v) < CORNER  # inside one of the corner triangles
  return float(m[near].mean()) if near.any() else 1.0


def _letters(rgb: np.ndarray, m: np.ndarray) -> float:
  """How much the middle of the sign looks like white letters (0-1): the share of its letters rows with
  SIGN_MIN_RUNS+ light runs, none wider than SIGN_MAX_RUN of the sign."""
  h, w = m.shape
  c = rgb.astype(np.float32)
  mx, mn = c.max(2), c.min(2)
  red_v = float(mx[m].mean()) if m.any() else 255.0
  light = (mn >= LIGHT_OF_RED * red_v) & ((mx - mn) <= LIGHT_MAX_SAT * np.maximum(mx, 1))
  x0, x1 = int(0.08 * w), int(np.ceil(0.92 * w))  # not the rim
  rows = range(int(BAND[0] * h), max(int(BAND[0] * h) + 1, int(np.ceil(BAND[1] * h))))
  good = 0
  for y in rows:
    row = light[y, x0:x1]
    d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
    lens = np.nonzero(d == -1)[0] - np.nonzero(d == 1)[0]
    if len(lens) >= SIGN_MIN_RUNS and lens.max() <= SIGN_MAX_RUN * w:
      good += 1
  return good / len(rows)


def _rim(rgb: np.ndarray, box) -> float:
  """Share of the four flat sides just outside the red that are light (the white rim)."""
  H, W = rgb.shape[:2]
  x0, y0, x1, y1 = box
  w, h = x1 - x0, y1 - y0
  t = max(1, int(round(RIM * max(w, h))))
  cx0, cx1, cy0, cy1 = x0 + w // 3, x1 - w // 3, y0 + h // 3, y1 - h // 3
  sides = [rgb[max(0, y0 - t):y0, cx0:cx1], rgb[y1:min(H, y1 + t), cx0:cx1],
           rgb[cy0:cy1, max(0, x0 - t):x0], rgb[cy0:cy1, x1:min(W, x1 + t)]]
  ok = 0
  for s in sides:
    if s.size == 0:
      continue
    c = s.reshape(-1, 3).astype(np.float32)
    mx, mn = c.max(1), c.min(1)
    ok += float(((mx >= 110) & ((mx - mn) <= 0.3 * np.maximum(mx, 1))).mean()) >= 0.5
  return ok / 4


def check_sign(rgb: np.ndarray, mask: np.ndarray, blob) -> float | None:
  """A red blob's score as a stop sign (0-1), or None if it isn't one."""
  H, W = mask.shape
  x0, y0, x1, y1, n = blob
  w, h = x1 - x0, y1 - y0
  if h < SIGN_MIN_H or h > SIGN_MAX_H * H or y1 > SIGN_MAX_BOTTOM * H:
    return None
  aspect = w / h
  if not SIGN_ASPECT[0] <= aspect <= SIGN_ASPECT[1]:
    return None
  fill = n / (w * h)
  if not SIGN_FILL[0] <= fill <= SIGN_FILL[1]:
    return None
  m = mask[y0:y1, x0:x1]
  corners = _corners_red(m)
  if corners > CORNER_MAX_RED:
    return None
  letters = _letters(rgb[y0:y1, x0:x1], m)
  if letters < SIGN_ROWS_OK:
    return None
  rim = _rim(rgb, (x0, y0, x1, y1))
  shape = 1.0 - min(1.0, abs(aspect - 1.0) / 0.4) * 0.5 - corners
  return round(float(np.clip(0.25 + 0.35 * letters + 0.2 * shape + 0.2 * rim, 0.0, 1.0)), 3)


def find_stop_signs_shape(rgb: np.ndarray) -> list[tuple[float, tuple[int, int, int, int]]]:
  """[(score, (x0, y0, x1, y1))] of the stop signs in the picture, best first (boxes in this picture's pixels)."""
  H = rgb.shape[0]
  top, bottom = int(SIGN_TOP * H), int(SIGN_MAX_BOTTOM * H)
  mask = np.zeros(rgb.shape[:2], bool)
  mask[top:bottom] = red_mask(rgb[top:bottom])
  if mask.sum() > RED_MAX_PX:
    return []
  found = []
  for b in blobs(mask, SIGN_MIN_H):
    s = check_sign(rgb, mask, b)
    if s is not None:
      found.append((s, (b[0], b[1], b[2], b[3])))
  return sorted(found, reverse=True)
