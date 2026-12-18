"""Parked-car ghosts for the top view (top_view.py): while we're in park, the cars around us are drawn as cartoon
ghosts floating over their spots instead of lavender shells. Just for fun (Dec 17 2026, the driver: "only in park, make
them very funny").

Ghosts are only drawn where a car was actually detected (the camera's lead and the Accord's own tracked cars, the
same cars the top view draws as shells), right over where it was detected: no made-up ghosts, no wandering off the spot.

Each ghost bobs up and down in place, sways, waves its little arms, rolls its googly eyes (one bigger than the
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


def _ellipse(cx, cy, rx, ry, n=20) -> np.ndarray:
  a = np.linspace(0, 2 * math.pi, n, endpoint=False)
  return np.column_stack((cx + rx * np.cos(a), cy + ry * np.sin(a)))


def booing(t: float, phase: float) -> bool:
  return ((t + phase / (2 * math.pi) * BOO_EVERY) % BOO_EVERY) < BOO_FOR


def ghost_shapes(sx: float, sy: float, w: float, t: float, phase: float, alpha: float = 1.0):
  """The ghost around screen point (sx, sy) (its middle), `w` px wide: a list of (polygon (N,2), (r, g, b), alpha),
  back to front, every polygon convex (each draws as one triangle fan)."""
  out = []
  a = alpha * ALPHA
  boo = booing(t, phase)
  tilt = 0.14 * math.sin(1.7 * t + phase) + (0.1 * math.sin(30 * t) if boo else 0.0)  # sways; shivers while booing
  c, s = math.cos(tilt), math.sin(tilt)

  def place(p: np.ndarray) -> np.ndarray:  # ghost units (w = 1, y down, middle at 0) -> screen, tilted
    x, y = p[:, 0] * w, p[:, 1] * w
    return np.column_stack((sx + x * c - y * s, sy + x * s + y * c))

  def add(p, rgb, k=1.0):
    out.append((place(p), rgb, a * k))

  # soft glow, then the body: round head, straight sides, a wavy hem of four scallops that ripple
  add(_ellipse(0, -0.12, 0.66, 0.78, 28), GLOW, 0.22)
  add(_ellipse(0, -0.3, 0.5, 0.5, 28), BODY)
  add(np.array([[-0.5, -0.3], [0.5, -0.3], [0.5, 0.3], [-0.5, 0.3]]), BODY)
  for i, x in enumerate((-0.375, -0.125, 0.125, 0.375)):
    add(_ellipse(x, 0.3 + 0.045 * math.sin(6 * t + i * 1.6 + phase), 0.125, 0.13, 14), BODY)
  # little arms, waving (one up while the other's down; both up while booing)
  for side in (-1, 1):
    wave = 0.1 * math.sin(4 * t + phase + (0 if side < 0 else math.pi)) - (0.16 if boo else 0.0)
    add(_ellipse(side * 0.55, -0.02 + wave, 0.11, 0.07, 12), BODY)
  # cheeks
  for side in (-1, 1):
    add(_ellipse(side * 0.3, -0.2, 0.07, 0.045, 12), CHEEK, 0.55)
  # googly eyes, the left one bigger, pupils rolling around
  look_x, look_y = 0.05 * math.cos(1.3 * t + phase), 0.06 * math.sin(0.9 * t + 2 * phase)
  for side, big in ((-1, 1.25), (1, 1.0)):
    ex, ey = side * 0.18, -0.4
    add(_ellipse(ex, ey, 0.11 * big, 0.15 * big, 18), EYE)
    add(_ellipse(ex + look_x * big, ey + look_y * big, 0.055 * big, 0.065 * big, 14), PUPIL)
  # the "O" mouth chattering open and shut (wide open while booing, tongue out)
  open_ = 0.18 if boo else 0.04 + 0.05 * (0.5 + 0.5 * math.sin(3 * t + phase))
  add(_ellipse(0.02, -0.16, 0.1 if boo else 0.075, open_ / 2 + 0.02, 16), MOUTH)
  if boo:
    add(_ellipse(0.02, -0.16 + open_ / 2 - 0.01, 0.06, 0.04, 12), TONGUE)
  return out


def boo_bubble(sx: float, sy: float, w: float, t: float, phase: float):
  """While this ghost is booing: (rect (x, y, w, h), tail polygon, font size) of its "BOO!" speech bubble, else None."""
  if not booing(t, phase):
    return None
  fs = max(14.0, 0.32 * w)
  bw, bh = fs * 2.8, fs * 1.5
  bx, by = sx + 0.35 * w, sy - 0.95 * w - bh
  tail = np.array([[bx + bw * 0.2, by + bh - 1], [bx + bw * 0.45, by + bh - 1], [sx + 0.2 * w, sy - 0.75 * w]])
  return (bx, by, bw, bh), tail, fs
