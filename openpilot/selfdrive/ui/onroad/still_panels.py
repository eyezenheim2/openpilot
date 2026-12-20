"""Ready pictures of the dashboard's two side panels over Sunset Drive.

The device UI draws in software, and blending the two big see-through panels took 9 ms of a 50 ms frame on the 3X. What
is behind them, Sunset Drive's sky, hills and ground, stands still, so each panel is drawn once over that, kept, and
copied onto the screen after that (under 1 ms). It is drawn again whenever anything it's made of changes: the light
(day to night), the fade at the bottom (engaging), the layout. Cars and the road aren't seen through the panels then.
"""
import numpy as np
import raylib_nb as rl

from openpilot.system.ui.lib.application import gui_app

CORNER = 44  # px: rows this near a panel's top and bottom have rounded ends, so what's behind shows there
SETTLE = 10  # frames everything must hold still before a picture is made: at dusk the colors drift for a few seconds
EDGE = 4  # px around a panel for its faint edge


def gradient(x0: float, y0: float, x1: float, y1: float, top: rl.Color, bottom: rl.Color, holes=()) -> None:
  """A rectangle shaded top to bottom, leaving out `holes` (x0, y0, x1, y1; side by side), which get covered later."""
  if y1 <= y0:
    return

  def part(a: float, b: float, c: float, d: float):
    if c <= a or d <= b:
      return
    mix = lambda y: top if y == y0 else bottom if y == y1 else rl.Color(*(round(p + (q - p) * (y - y0) / (y1 - y0)) for p, q in
                               ((top.r, bottom.r), (top.g, bottom.g), (top.b, bottom.b), (top.a, bottom.a))))
    t, u = mix(b), mix(d)
    rl.cpu.rect(a, b, c, d, t, t, u, u)

  rl.cpu.target_raylib()
  x = x0
  for hx0, hy0, hx1, hy1 in holes:
    if hy1 <= y0 or hy0 >= y1:
      continue
    part(x, y0, hx0, y1)
    part(hx0, y0, hx1, max(y0, hy0))
    part(hx0, min(y1, hy1), hx1, y1)
    x = hx1
  part(x, y0, x1, y1)


class StillPanels:
  def __init__(self):
    self._key = None
    self._steady = 0  # frames the key has stayed the same
    self._built = None  # the key the kept pictures were made for
    self._pictures: list[tuple[int, int, np.ndarray, np.ndarray, np.ndarray]] = []
    self.holes: list[tuple[int, int, int, int]] = []  # what needs no drawing this frame: a ready picture covers it

  def begin(self, key, rects: list[rl.Rectangle], draw_behind, draw_panel) -> None:
    """Before the scene. Makes the pictures once `key` has held still for a while; `holes` is empty until they're ready."""
    self._steady = self._steady + 1 if key == self._key else 0
    self._key = key
    self.holes = []
    screen = rl.cpu.screen()
    if (self._built != key and self._steady < SETTLE) or screen.shape[:2] != (gui_app.height, gui_app.width):
      return
    if self._built != key:
      self._build(rects, draw_behind, draw_panel)
      self._built = key
    self.holes = [(int(r.x), int(r.y) + CORNER, int(r.x + r.width), int(r.y + r.height) - CORNER) for r in rects]

  def skip(self) -> None:
    self.holes = []

  @staticmethod
  def _region(x0: int, y0: int, w: int, h: int) -> np.ndarray:
    rl.cpu.target_raylib()
    screen = rl.cpu.screen()  # its rows are bottom up
    return screen.view(np.uint32)[screen.shape[0] - y0 - h:screen.shape[0] - y0, x0:x0 + w, 0]

  def _build(self, rects, draw_behind, draw_panel) -> None:
    draw_behind()
    boxes = [(int(r.x) - EDGE, int(r.y) - EDGE, int(r.width) + 2 * EDGE, int(r.height) + 2 * EDGE) for r in rects]
    before = [self._region(*b).copy() for b in boxes]
    for r in rects:
      draw_panel(r)
    self._pictures = []
    for b, old in zip(boxes, before, strict=True):
      new = self._region(*b).copy()
      changed = new != old
      first = np.where(changed.any(axis=1), changed.argmax(axis=1), 0)
      last = np.where(changed.any(axis=1), b[2] - changed[:, ::-1].argmax(axis=1), 0)
      self._pictures.append((b[0], b[1], new, first, last))

  def paste(self) -> None:
    for x, y, picture, first, last in self._pictures:
      h, w = picture.shape
      screen = self._region(x, y, w, h)
      a, b = CORNER + EDGE, h - CORNER - EDGE
      f, t = int(first[h // 2]), int(last[h // 2])
      screen[a:b, f:t] = picture[a:b, f:t]
      for rows in (range(a), range(b, h)):
        for i in rows:
          screen[i, first[i]:last[i]] = picture[i, first[i]:last[i]]
