"""Parked-car ghosts for the top view (top_view.py): while we're in park, the cars around us are drawn as cartoon
ghosts floating over their spots instead of lavender shells. Just for fun (Dec 17 2026, the driver: "only in park, make
them very funny").

Ghosts are only drawn where a car was actually detected (the camera's lead and the Accord's own tracked cars, the
same cars the top view draws as shells), right over where it was detected: no made-up ghosts, no wandering off the spot.

Every ghost has its own look (ghosts differ in kind, size and color; see look()). Each one bobs up and down in place, sways, waves its little arms, rolls its googly eyes (one bigger than the
other), chatters its "O" mouth, and now and then yells "BOO!" in a speech bubble.

Pure geometry (numpy only): ghost_shapes() returns screen polygons with colors, so the comma (top_view.py, drawn with
its triangle fans) and the preview render draw exactly the same ghost.
"""
import math

import numpy as np

BODY = (238, 236, 255)
GLOW = (190, 175, 255)
EYE = (255, 255, 255)
PUPIL = (24, 22, 40)
MOUTH = (40, 26, 60)
TONGUE = (255, 120, 150)
CHEEK = (255, 150, 190)
ALPHA = 0.88

GHOST_W = 2.0  # m: about a car wide
FLOAT_H = 1.3  # m: how high it floats (its middle, over the ground)
BOB_H, BOB_HZ = 0.4, 0.35  # m, Hz: up and down
BOO_EVERY, BOO_FOR = 7.0, 1.3  # s: each ghost yells "BOO!" for BOO_FOR once every BOO_EVERY (out of step with the others)


def phase_for(key: float) -> float:
  """A steady per-ghost phase from anything stable about it (its track id, when it was first seen)."""
  return (key * 2.399963) % (2 * math.pi)  # golden angle: neighbours end up well out of step


def float_offset(t: float, phase: float) -> tuple[float, float, float]:
  """(forward m, right m, height m) of the ghost's middle relative to the detected car: straight above it, bobbing."""
  h = FLOAT_H + BOB_H * math.sin(2 * math.pi * BOB_HZ * t + phase)
  return 0.0, 0.0, h


FLY_AFTER = 15.0  # s a ghost has been detected before it starts flying past us
FLY_EVERY, FLY_FOR = 20.0, 4.0  # s: then once every FLY_EVERY (out of step with the others) it takes a FLY_FOR flight
FLY_BEHIND = 6.0  # m behind our car's middle where the flight ends
FLY_ARC = 0.9  # m: extra height at the top of the swoop
FLY_SIDE = 3.0  # m beside our car's middle where it passes us (on its own side), so it never covers our car


def fly_by(t: float, born: float, phase: float, x: float, y: float, ego_x: float) -> tuple[float, float, float, float]:
  """A ghost that's been around a while now and then flies past us: from its spot (x forward, y right) it swoops down
  alongside our car (on its own side) and out the back, fades, then pops back in over its car.
  Returns (x, y, extra height, alpha)."""
  age = t - born - FLY_AFTER
  if age < 0:
    return x, y, 0.0, 1.0
  k = (age + phase / (2 * math.pi) * FLY_EVERY) % FLY_EVERY
  if k >= FLY_FOR:
    back = k - FLY_FOR  # just back on its spot: fade in
    return x, y, 0.0, min(1.0, back / 0.5) if back < 0.5 else 1.0
  u = k / FLY_FOR
  e = u * u * (3 - 2 * u)  # ease in and out
  side = FLY_SIDE if y >= 0 else -FLY_SIDE
  if e < 0.5:  # spot -> beside our car
    q = e / 0.5
    fx, fy = x + (ego_x - x) * q, y + (side - y) * q
  else:  # beside our car -> out the back
    q = (e - 0.5) / 0.5
    fx, fy = ego_x - FLY_BEHIND * q, side * (1 + 0.3 * q)
  fade = 1.0 if u < 0.8 else max(0.0, 1.0 - (u - 0.8) / 0.2)
  return fx, fy, FLY_ARC * math.sin(math.pi * e), fade


def _ellipse(cx, cy, rx, ry, n=20) -> np.ndarray:
  a = np.linspace(0, 2 * math.pi, n, endpoint=False)
  return np.column_stack((cx + rx * np.cos(a), cy + ry * np.sin(a)))


def booing(t: float, phase: float) -> bool:
  return ((t + phase / (2 * math.pi) * BOO_EVERY) % BOO_EVERY) < BOO_FOR


# every ghost gets its own look, kept for as long as its car is tracked: a kind, a size and a color
KINDS = ('classic', 'tall', 'blob', 'pointy', 'baby')
SIZES = (0.75, 0.9, 1.0, 1.15, 1.3)
COLORS = ((238, 236, 255), (214, 250, 232), (214, 234, 255), (255, 222, 236), (255, 246, 210))  # white, mint, sky, pink, cream
STRETCH = {'classic': (1.0, 1.0), 'tall': (0.78, 1.35), 'blob': (1.3, 0.78), 'pointy': (0.95, 1.1), 'baby': (1.0, 1.0)}


def look(phase: float) -> tuple[str, float, tuple]:
  """(kind, size, body color) for the ghost with this phase: steady for that ghost, varied between ghosts."""
  idx = int(phase / (2 * math.pi) * 9973)
  kind = KINDS[idx % len(KINDS)]
  size = 0.6 if kind == 'baby' else SIZES[(idx // 5) % len(SIZES)]
  return kind, size, COLORS[(idx // 25) % len(COLORS)]


def ghost_shapes(sx: float, sy: float, w: float, t: float, phase: float, alpha: float = 1.0):
  """The ghost around screen point (sx, sy) (its middle), about `w` px wide before its own size: a list of
  (polygon (N,2), (r, g, b), alpha), back to front, every polygon convex (each draws as one triangle fan).
  Five kinds: classic (googly eyes, "O" mouth), tall (sleepy eyes, tongue out), blob (one big eye, wide grin),
  pointy (a sheet with a pointed top and angry eyebrows), baby (small, huge sparkly eyes, a curl on top)."""
  out = []
  a = alpha * ALPHA
  kind, size, body = look(phase)
  gx, gy = STRETCH[kind]
  w = w * size
  boo = booing(t, phase)
  tilt = 0.14 * math.sin(1.7 * t + phase) + (0.1 * math.sin(30 * t) if boo else 0.0)  # sways; shivers while booing
  c, s = math.cos(tilt), math.sin(tilt)

  def place(p: np.ndarray) -> np.ndarray:  # ghost units (w = 1, y down, middle at 0), stretched per kind -> screen, tilted
    x, y = p[:, 0] * w * gx, p[:, 1] * w * gy
    return np.column_stack((sx + x * c - y * s, sy + x * s + y * c))

  def add(p, rgb, k=1.0):
    out.append((place(np.asarray(p, dtype=np.float64)), rgb, a * k))

  # soft glow, then the body: head, straight sides, a wavy hem of scallops that ripple
  add(_ellipse(0, -0.12, 0.66, 0.78, 28), GLOW, 0.22)
  if kind == 'pointy':  # a sheet pulled up to a point
    add(_ellipse(0, -0.28, 0.5, 0.42, 28), body)
    add([[0.0, -0.98 + 0.04 * math.sin(3 * t + phase)], [-0.36, -0.5], [0.36, -0.5]], body)
  else:
    add(_ellipse(0, -0.3, 0.5, 0.5, 28), body)
  add([[-0.5, -0.3], [0.5, -0.3], [0.5, 0.3], [-0.5, 0.3]], body)
  n = {'pointy': 3, 'blob': 5}.get(kind, 4)
  r = 0.5 / n
  for i in range(n):
    x = -0.5 + r + 2 * r * i
    add(_ellipse(x, 0.3 + 0.045 * math.sin(6 * t + i * 1.6 + phase), r, r * 1.04, 14), body)
  if kind == 'baby':  # a little curl on top
    add(_ellipse(0.04, -0.84, 0.07, 0.07, 12), body)
    add(_ellipse(0.1, -0.9, 0.05, 0.05, 12), body)
  # little arms, waving (one up while the other's down; both up while booing)
  for side in (-1, 1):
    wave = 0.1 * math.sin(4 * t + phase + (0 if side < 0 else math.pi)) - (0.16 if boo else 0.0)
    add(_ellipse(side * 0.55, -0.02 + wave, 0.11, 0.07, 12), body)
  # cheeks
  for side in (-1, 1):
    add(_ellipse(side * 0.3, -0.2, 0.07, 0.045, 12), CHEEK, 0.55)
  # eyes
  look_x, look_y = 0.05 * math.cos(1.3 * t + phase), 0.06 * math.sin(0.9 * t + 2 * phase)
  if kind == 'blob':  # one big eye
    add(_ellipse(0, -0.42, 0.2, 0.2, 22), EYE)
    add(_ellipse(look_x * 1.6, -0.42 + look_y * 1.4, 0.09, 0.09, 16), PUPIL)
  else:
    eyes = {'classic': ((-1, 1.25), (1, 1.0)), 'baby': ((-1, 1.5), (1, 1.5))}.get(kind, ((-1, 1.0), (1, 1.0)))
    for side, big in eyes:
      ex, ey = side * 0.18, -0.4
      add(_ellipse(ex, ey, 0.11 * big, 0.15 * big, 18), EYE)
      add(_ellipse(ex + look_x * big, ey + look_y * big, 0.055 * big, 0.065 * big, 14), PUPIL)
      if kind == 'baby':  # sparkle
        add(_ellipse(ex + look_x * big - 0.03, ey + look_y * big - 0.04, 0.022, 0.022, 8), EYE)
      elif kind == 'tall' and not boo:  # sleepy: lids halfway down, blinking now and then
        lid = 0.15 if (t + phase) % 4.0 < 0.2 else 0.0
        add([[ex - 0.13, ey - 0.17], [ex + 0.13, ey - 0.17], [ex + 0.13, ey + 0.01 + lid], [ex - 0.13, ey + 0.01 + lid]], body)
      elif kind == 'pointy':  # angry eyebrows, slanting down to the middle
        add([[ex - side * 0.13, ey - 0.23], [ex + side * 0.11, ey - 0.15], [ex + side * 0.11, ey - 0.11],
             [ex - side * 0.13, ey - 0.19]], PUPIL)
  # the mouth
  if boo:  # every kind yells with its mouth wide open, tongue out
    add(_ellipse(0.02, -0.16, 0.1, 0.11, 16), MOUTH)
    add(_ellipse(0.02, -0.08, 0.06, 0.04, 12), TONGUE)
  elif kind == 'blob':  # a wide grin (the lower half of an ellipse)
    ang = np.linspace(0, math.pi, 14)
    add(np.column_stack((0.24 * np.cos(ang), -0.18 + 0.12 * np.sin(ang))), MOUTH)
  elif kind == 'tall':  # little smile with the tongue hanging out
    add(_ellipse(0.0, -0.16, 0.08, 0.035, 14), MOUTH)
    add(_ellipse(0.03, -0.1 + 0.02 * math.sin(4 * t + phase), 0.045, 0.06, 12), TONGUE)
  elif kind == 'baby':
    ang = np.linspace(0, math.pi, 10)
    add(np.column_stack((0.06 * np.cos(ang), -0.17 + 0.05 * np.sin(ang))), MOUTH)
  elif kind == 'pointy':  # a grumpy flat line
    add([[-0.1, -0.15], [0.1, -0.17], [0.1, -0.13], [-0.1, -0.11]], MOUTH)
  else:  # classic: the "O" mouth chattering open and shut
    open_ = 0.04 + 0.05 * (0.5 + 0.5 * math.sin(3 * t + phase))
    add(_ellipse(0.02, -0.16, 0.075, open_ / 2 + 0.02, 16), MOUTH)
  return out


def boo_bubble(sx: float, sy: float, w: float, t: float, phase: float):
  """While this ghost is booing: (rect (x, y, w, h), tail polygon, font size) of its "BOO!" speech bubble, else None."""
  if not booing(t, phase):
    return None
  kind, size, _ = look(phase)
  gx, gy = STRETCH[kind]
  w = w * size
  fs = max(14.0, 0.32 * w)
  bw, bh = fs * 2.8, fs * 1.5
  top = sy - 0.85 * w * gy
  bx, by = sx + 0.35 * w * gx, top - 0.1 * w - bh
  tail = np.array([[bx + bw * 0.2, by + bh - 1], [bx + bw * 0.45, by + bh - 1], [sx + 0.2 * w * gx, top + 0.1 * w]])
  return (bx, by, bw, bh), tail, fs
