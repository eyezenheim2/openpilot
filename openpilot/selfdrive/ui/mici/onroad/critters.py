"""Parked-car characters for the top view (top_view.py): while we're in park, the cars around us are drawn as little
original creatures floating over their spots. The ParkedCharacters setting picks who: the ghosts (ghosts.py, the
default), the road crew, the pocket critters, or a mix of all. They move like the ghosts (ghosts.py has the bobbing, the
fly-bys and the timing), and where a ghost yells "BOO!" each of these has its own shout.

The road crew: Conky (a worried traffic cone that tips over and pops back up), Vroomba (a tire with a hubcap belly that
spins), Blinkie (a traffic light that blinks one eye at a time), Gasper (a gas pump hiccuping bubbles) and, now and then,
Honkers (a goose in a driver's cap that stretches its neck to honk).
The pocket critters: Cappo (a mushroom on stubby legs), Snorbit (a three-eyed planet with a ring), Prickadee (a coral
cactus with a flower), Cubble (a block of ice in mittens) and Toasto (a slice of toast with a pat of butter).

Pure geometry (numpy only), every polygon convex: each draws as one triangle fan.
"""
import math

import numpy as np

from openpilot.selfdrive.ui.mici.onroad.ghosts import _ellipse, booing

# who floats over the cars (the ParkedCharacters setting: 0 ghosts, 1 the road crew, 2 the pocket critters, 3 a mix)
GHOSTS, ROAD_CREW, POCKET, MIX = range(4)
CREW = ('conky', 'vroomba', 'blinkie', 'gasper', 'honkers')
POCKETS = ('cappo', 'snorbit', 'prickadee', 'cubble', 'toasto')
KINDS = CREW + POCKETS
SHOUTS = {'conky': 'CAREFUL!', 'vroomba': 'VROOM!', 'blinkie': 'GO GO GO!', 'gasper': 'FILL ME UP!', 'honkers': 'HONK!',
          **{k: k.upper() + '!' for k in POCKETS}}
GOOSE_ONE_IN = 10  # Honkers is the rare one
SIZES = (0.85, 1.0, 1.15)
INK = (30, 26, 44)
WHITE = (255, 255, 255)
MOUTH = (92, 30, 52)
TONGUE = (255, 128, 150)
TOP = 1.0  # critter units: how far the tallest one reaches above its middle


def _mixed(phase: float) -> int:
  idx = int(phase * 1e6)
  for _ in range(2):  # mix it well: cars first seen at an even pace would otherwise get matching looks
    idx = ((idx ^ (idx >> 15)) * 0x45D9F3B) & 0xFFFFFFFF
  return idx ^ (idx >> 16)


def cast_for(setting: int, phase: float) -> int:
  """GHOSTS, ROAD_CREW or POCKET for the car with this phase. An unknown setting means ghosts."""
  if setting == MIX:
    return (_mixed(phase) >> 12) % 3
  return setting if setting in (ROAD_CREW, POCKET) else GHOSTS


def look(phase: float, cast: int = ROAD_CREW) -> tuple[str, float]:
  """(kind, size) for the critter with this phase: steady for that critter, varied between them."""
  idx = _mixed(phase)
  if cast == POCKET:
    kind = POCKETS[idx % len(POCKETS)]
  else:
    kind = 'honkers' if idx % GOOSE_ONE_IN == 0 else CREW[idx // GOOSE_ONE_IN % 4]
  return kind, SIZES[idx // 64 % len(SIZES)]


def _box(x0, y0, x1, y1, r=0.0) -> np.ndarray:
  """A rectangle with corners rounded by r."""
  if r <= 0:
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=float)
  a = np.linspace(0, math.pi / 2, 5)
  pts = []
  for cx, cy, start in ((x1 - r, y1 - r, 0), (x0 + r, y1 - r, 1), (x0 + r, y0 + r, 2), (x1 - r, y0 + r, 3)):
    pts.append(np.column_stack((cx + r * np.cos(a + start * math.pi / 2), cy + r * np.sin(a + start * math.pi / 2))))
  return np.vstack(pts)


def _arc(cx, cy, rx, ry, a0, a1, n=16) -> np.ndarray:
  a = np.linspace(a0, a1, n)
  return np.column_stack((cx + rx * np.cos(a), cy + ry * np.sin(a)))


def critter_shapes(sx: float, sy: float, w: float, t: float, phase: float, alpha: float = 1.0, cast: int = ROAD_CREW,
                   kind: str | None = None):
  """The critter around screen point (sx, sy) (its middle), about `w` px wide before its own size: a list of
  (polygon (N,2), (r, g, b), alpha), back to front."""
  own, size = look(phase, cast)
  kind = kind or own
  w = w * size
  out = []
  shout = booing(t, phase)
  tilt = 0.1 * math.sin(1.7 * t + phase) + (0.07 * math.sin(26 * t) if shout else 0.0)
  if kind == 'conky':  # tips over, wobbles there, then pops back up
    k = (t + phase) % 6.0
    tilt += 1.1 * (min(1.0, k / 0.5) if k < 1.3 else max(0.0, 1.0 - (k - 1.3) / 0.25)) if k < 1.55 else 0.0
  c, s = math.cos(tilt), math.sin(tilt)
  swing = math.sin(5 * t + phase)

  def add(p, rgb, k=1.0):
    p = np.asarray(p, dtype=np.float64) * w
    out.append((np.column_stack((sx + p[:, 0] * c - p[:, 1] * s, sy + p[:, 0] * s + p[:, 1] * c)), rgb, alpha * k))

  def eyes(y, gap, r, xs=(-1, 1)):
    if (t + phase) % 3.7 < 0.14:  # a blink
      for e in xs:
        add(_box(e * gap - r, y - 0.015, e * gap + r, y + 0.015), INK)
      return
    lx, ly = 0.3 * r * math.cos(1.3 * t + phase), 0.3 * r * math.sin(0.9 * t + 2 * phase)
    for e in xs:
      add(_ellipse(e * gap, y, r, r * 1.15, 18), WHITE)
      add(_ellipse(e * gap + lx, y + ly, r * 0.6, r * 0.7, 14), INK)
      add(_ellipse(e * gap + lx - r * 0.2, y + ly - r * 0.28, r * 0.2, r * 0.2, 8), WHITE)

  def mouth(y, r):
    if shout:
      add(_ellipse(0, y + r * 0.4, r, r * 1.05, 16), MOUTH)
      add(_ellipse(0, y + r * 0.95, r * 0.6, r * 0.4, 12), TONGUE)
    else:
      add(_arc(0, y, r, r * 0.8, 0, math.pi), MOUTH)

  def limbs(x, y, rgb, rx, ry, feet_y=None, feet_x=0.18):
    """Arms that wave (both up while shouting), and feet that paddle."""
    for side in (-1, 1):
      add(_ellipse(side * x, y - (0.16 if shout else 0.06 * swing * side), rx, ry, 14), rgb)
      if feet_y is not None:
        add(_ellipse(side * feet_x, feet_y + 0.03 * swing * side, 0.13, 0.08, 14), rgb)

  if kind == 'conky':
    cone, band, base = (255, 122, 40), (255, 248, 238), (206, 84, 22)
    half = lambda y: 0.09 + 0.33 * (y + 0.72) / 1.14  # noqa: E731  # the cone's half width at height y
    limbs(0.4, 0.14, cone, 0.11, 0.07)
    add(_box(-0.56, 0.4, 0.56, 0.56, 0.06), base)
    add([[-half(-0.72), -0.72], [half(-0.72), -0.72], [half(0.42), 0.42], [-half(0.42), 0.42]], cone)
    add(_ellipse(0, -0.72, 0.09, 0.045, 14), base)
    for y0, y1 in ((-0.52, -0.36), (0.22, 0.34)):
      add([[-half(y0), y0], [half(y0), y0], [half(y1), y1], [-half(y1), y1]], band)
    eyes(-0.12, 0.135, 0.12)
    for side in (-1, 1):  # worried eyebrows: up in the middle
      add([[side * 0.05, -0.33], [side * 0.25, -0.26], [side * 0.25, -0.22], [side * 0.05, -0.29]], INK)
    if shout:
      mouth(0.08, 0.075)
    else:  # a wobbly frown
      add(_arc(0, 0.16, 0.08, 0.06, math.pi, 2 * math.pi), MOUTH)
  elif kind == 'vroomba':
    rubber, tread, rim, hub = (58, 62, 78), (36, 39, 52), (206, 214, 226), (150, 160, 178)
    spin = (14 if shout else 1.5) * t
    limbs(0.6, 0.05, (255, 196, 60), 0.12, 0.08, 0.6)
    for i in range(12):  # tread blocks, going round
      a = spin + i * math.pi / 6
      q, n = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
      add([q * 0.5 + n * 0.08, q * 0.6 + n * 0.07, q * 0.6 - n * 0.07, q * 0.5 - n * 0.08], tread)
    add(_ellipse(0, 0, 0.56, 0.56, 32), rubber)
    add(_ellipse(0, 0.2, 0.27, 0.27, 24), rim)  # the hubcap belly
    for i in range(5):
      a = spin + i * 2 * math.pi / 5
      add(_ellipse(0.16 * math.cos(a), 0.2 + 0.16 * math.sin(a), 0.05, 0.05, 10), hub)
    add(_ellipse(0, 0.2, 0.07, 0.07, 12), (255, 196, 60))
    eyes(-0.28, 0.15, 0.125)
    if shout:
      add(_ellipse(0, -0.08, 0.1, 0.07, 16), TONGUE)
    else:
      add(_arc(0, -0.13, 0.1, 0.06, 0, math.pi), TONGUE)
  elif kind == 'blinkie':
    case, dark = (250, 204, 64), (198, 146, 30)
    limbs(0.4, 0.1, dark, 0.11, 0.07, 0.78, 0.15)
    add(_box(-0.07, -0.86, 0.07, -0.7), dark)
    add(_box(-0.33, -0.74, 0.33, 0.74, 0.12), case)
    lit = int(t * 1.5 + phase) % 3
    for i, (on, off) in enumerate((((255, 74, 74), (122, 44, 48)), ((255, 178, 40), (124, 88, 30)), ((66, 226, 120), (30, 100, 62)))):
      y = -0.5 + 0.37 * i
      add(_arc(0, y, 0.21, 0.21, math.pi, 2 * math.pi), dark)  # its little visor
      add(_ellipse(0, y, 0.17, 0.17, 20), on if i == lit or shout else off)
      if i == (lit + 1) % 3 and not shout:  # this one's shut
        add(_box(-0.1, y - 0.018, 0.1, y + 0.018), INK)
      else:
        lx, ly = 0.04 * math.cos(1.3 * t + phase), 0.04 * math.sin(0.9 * t + 2 * phase)
        add(_ellipse(lx, y + ly, 0.1, 0.11, 16), WHITE)
        add(_ellipse(lx * 1.8, y + ly * 1.8, 0.055, 0.065, 12), INK)
    mouth(0.5, 0.09)
  elif kind == 'gasper':
    body, dark, screen, hose = (64, 190, 178), (36, 134, 130), (226, 250, 240), (150, 160, 182)
    hic = max(0.0, math.sin(2.2 * t + phase)) ** 12  # a hiccup squeezes it up
    knots = [np.array([0.4 + 0.3 * math.sin(math.pi * u), 0.38 - 0.62 * u + 0.03 * swing * u]) for u in np.linspace(0, 1, 9)]
    for a, b in zip(knots[:-1], knots[1:], strict=True):  # the hose, its tail
      n = np.array([-(b - a)[1], (b - a)[0]])
      n = n / np.hypot(*n) * 0.035
      add([a + n, b + n, b - n, a - n], hose)
    add(_box(0.34, -0.36, 0.52, -0.2, 0.04), (236, 76, 76))  # the nozzle
    add(_ellipse(-0.5, 0.1 - (0.16 if shout else 0.06 * swing), 0.11, 0.07, 14), dark)
    for side in (-1, 1):
      add(_ellipse(side * 0.2, 0.58 + 0.03 * swing * side, 0.13, 0.08, 14), dark)
    add(_ellipse(0, -0.5 - 0.06 * hic, 0.38, 0.2, 24), dark)
    add(_box(-0.43, -0.54 - 0.06 * hic, 0.43, 0.56, 0.2), body)
    add(_box(-0.31, -0.4 - 0.06 * hic, 0.31, 0.02, 0.1), screen)
    eyes(-0.2 - 0.06 * hic, 0.14, 0.11)
    mouth(0.13, 0.09)
    add([[0, 0.28], [0.06, 0.38], [-0.06, 0.38]], (255, 214, 80))  # a drop on its belly
    add(_ellipse(0, 0.4, 0.065, 0.065, 14), (255, 214, 80))
    for i in range(3):  # hiccup bubbles
      u = (0.45 * t + i / 3 + phase) % 1.0
      add(_ellipse(-0.26 - 0.18 * u + 0.05 * math.sin(6 * u + i), -0.5 - 0.5 * u, 0.03 + 0.04 * u, 0.03 + 0.04 * u, 12), (190, 240, 255), 0.8 * (1 - u))
  elif kind == 'honkers':
    down, wing, bill, cap = (250, 250, 246), (214, 218, 226), (255, 152, 44), (48, 74, 140)
    up = 0.16 if shout else 0.03 * swing  # the neck stretches out to honk
    for side in (-1, 1):
      add(_ellipse(side * 0.15 - 0.05, 0.62 + 0.03 * swing * side, 0.13, 0.06, 14), bill)
      add(_box(side * 0.15 - 0.08, 0.42, side * 0.15 - 0.03, 0.6), bill)
    add([[-0.5, 0.1], [-0.72, -0.1 + 0.04 * swing], [-0.3, 0.02]], down)  # tail
    add(_ellipse(-0.06, 0.2, 0.52, 0.33, 28), down)
    add(_box(0.12, -0.5 - up, 0.34, 0.24, 0.1), down)  # neck
    flap = 0.16 * math.sin(16 * t) if shout else 0.03 * swing
    add([[0.14, 0.12], [-0.1, 0.36], [-0.5, 0.24 - flap], [-0.4, 0.08 - flap]], wing)
    y = -0.54 - up
    gape = 0.09 if shout else 0.012
    add([[0.36, y - 0.04], [0.56, y - 0.02 - gape], [0.7, y + 0.04 - gape], [0.66, y + 0.06 - gape], [0.38, y + 0.07]], bill)
    add([[0.36, y + 0.06], [0.64, y + 0.06 + gape], [0.6, y + 0.11 + gape], [0.38, y + 0.14]], (226, 112, 24))
    add(_ellipse(0.24, y, 0.21, 0.19, 24), down)
    add(_ellipse(0.31, y - 0.02, 0.075, 0.09, 16), WHITE)
    add(_ellipse(0.33, y - 0.01, 0.045, 0.055, 14), INK)
    add([[0.2, y - 0.14], [0.42, y - 0.07], [0.42, y - 0.03], [0.2, y - 0.09]], INK)  # a stern brow
    add(_arc(0.21, y - 0.1, 0.23, 0.19, math.pi, 2 * math.pi), cap)
    add(_box(0.2, y - 0.14, 0.54, y - 0.08, 0.03), (28, 44, 92))  # the peak
    add(_ellipse(0.25, y - 0.2, 0.04, 0.04, 10), (255, 214, 80))  # badge
  elif kind == 'cappo':
    stem, cap, rim = (255, 236, 206), (126, 78, 196), (92, 52, 152)
    limbs(0.36, 0.12, stem, 0.1, 0.07, 0.5)
    add(_box(-0.3, -0.25, 0.3, 0.48, 0.2), stem)
    add(_ellipse(0, -0.24, 0.62, 0.13, 28), rim)
    add(_arc(0, -0.24, 0.62, 0.62, math.pi, 2 * math.pi, 28), cap)
    for x, y, r in ((-0.34, -0.42, 0.08), (0.02, -0.64, 0.12), (0.36, -0.46, 0.07)):
      add(_ellipse(x, y, r, r * 0.85, 14), (150, 240, 214))
    eyes(0.04, 0.13, 0.085)
    mouth(0.2, 0.08)
  elif kind == 'snorbit':
    body, band, ring = (255, 148, 66), (232, 112, 44), (120, 222, 255)
    tip = 0.1 * math.sin(2 * t + phase)  # the ring rocks

    def half_ring(a0, a1):  # in short straight pieces: a whole half isn't convex
      a = np.linspace(a0, a1, 15)
      outer, inner = (np.column_stack((rx * np.cos(a), ry * np.sin(a) + tip * rx * np.cos(a))) for rx, ry in ((0.78, 0.22), (0.62, 0.13)))
      for i in range(len(a) - 1):
        add([outer[i], outer[i + 1], inner[i + 1], inner[i]], ring)
    half_ring(math.pi, 2 * math.pi)  # behind the planet
    add(_ellipse(0, 0, 0.5, 0.5, 30), body)
    add(_arc(0, 0, 0.5, 0.5, math.pi * 0.2, math.pi * 0.8), band)
    eyes(-0.2, 0.24, 0.1, (-1, 0, 1))
    mouth(-0.04, 0.09)
    half_ring(0, math.pi)  # and in front of it
  elif kind == 'prickadee':
    body, dark, pot = (255, 112, 116), (214, 74, 92), (70, 98, 150)
    for side in (-1, 1):
      up = 0.06 * swing * side - (0.12 if shout else 0.0)
      add(_box(side * 0.36 - 0.16, -0.02, side * 0.36 + 0.16, 0.12, 0.06), body)
      add(_box(side * 0.46 - 0.08, -0.26 + up, side * 0.46 + 0.08, 0.12, 0.08), body)
    add(_box(-0.28, -0.72, 0.28, 0.42, 0.27), body)
    for x in (-0.18, 0.18):
      for y in (-0.5, 0.26):
        add([[x - 0.035, y], [x, y - 0.06], [x + 0.035, y]], dark)
    add([[-0.36, 0.3], [0.36, 0.3], [0.27, 0.62], [-0.27, 0.62]], pot)
    add(_box(-0.4, 0.26, 0.4, 0.37, 0.04), (94, 126, 184))
    for i in range(5):
      a = i * 2 * math.pi / 5 + 0.3 * swing
      add(_ellipse(0.12 + 0.09 * math.cos(a), -0.76 + 0.09 * math.sin(a), 0.07, 0.07, 10), (255, 244, 160))
    add(_ellipse(0.12, -0.76, 0.055, 0.055, 10), (255, 160, 60))
    eyes(-0.25, 0.12, 0.095)
    mouth(-0.06, 0.08)
  elif kind == 'cubble':
    front, top, edge, mitt = (150, 216, 246), (214, 244, 255), (104, 174, 224), (232, 70, 92)
    for side in (-1, 1):
      add(_ellipse(side * 0.2, 0.52 + 0.03 * swing * side, 0.14, 0.08, 14), mitt)
    add([[0.36, -0.36], [0.54, -0.52], [0.54, 0.3], [0.36, 0.48]], edge)
    add([[-0.46, -0.36], [-0.28, -0.52], [0.54, -0.52], [0.36, -0.36]], top)
    add(_box(-0.46, -0.36, 0.36, 0.48), front)
    add([[-0.38, -0.12], [-0.38, -0.28], [-0.22, -0.28]], WHITE, 0.7)  # a glint
    for side in (-1, 1):
      add(_ellipse(-0.05 + side * 0.53, 0.14 - (0.2 if shout else 0.08 * swing * side), 0.12, 0.1, 14), mitt)
    eyes(-0.06, 0.16, 0.1)
    mouth(0.14, 0.1)
  else:  # toasto
    crust, bread, butter = (176, 104, 48), (250, 212, 146), (255, 238, 112)
    limbs(0.52, 0.08, crust, 0.11, 0.07, 0.54)
    for grow, rgb in ((0.0, crust), (0.07, bread)):
      add(_box(-0.44 + grow, -0.4 + grow, 0.44 - grow, 0.5 - grow, 0.08), rgb)
      for side in (-1, 1):
        add(_ellipse(side * 0.25, -0.38, 0.27 - grow, 0.2 - grow, 20), rgb)
      add(_box(-0.26, -0.58 + grow, 0.26, -0.3), rgb)
    add([[-0.17, -0.48], [0.1, -0.54], [0.16, -0.33], [-0.11, -0.27]], butter)
    add(_ellipse(0.1, -0.26 + 0.03 * swing, 0.05, 0.1, 12), butter)  # a drip
    eyes(-0.04, 0.17, 0.095)
    mouth(0.16, 0.1)
  return out


def name_bubble(sx: float, sy: float, w: float, t: float, phase: float, cast: int = ROAD_CREW):
  """While this critter is shouting: (rect (x, y, w, h), tail polygon, font size, text) of its speech bubble, else None."""
  if not booing(t, phase):
    return None
  kind, size = look(phase, cast)
  text = SHOUTS[kind]
  w = w * size
  fs = max(14.0, 0.28 * w)
  bw, bh = fs * (0.66 * len(text) + 0.8), fs * 1.5
  top = sy - TOP * w
  bx, by = sx + 0.25 * w, top - bh
  tail = np.array([[bx + fs * 0.5, by + bh - 1], [bx + fs * 1.2, by + bh - 1], [sx + 0.2 * w, top + 0.15 * w]])
  return (bx, by, bw, bh), tail, fs, text
