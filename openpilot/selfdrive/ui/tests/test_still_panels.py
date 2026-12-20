from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.selfdrive.ui.onroad import still_panels as sp

W, H = 400, 300
PANEL = SimpleNamespace(x=20, y=20, width=120, height=240)


@pytest.fixture
def screen(monkeypatch):
  """A small screen drawn on by plain numpy, rows bottom up as the device's."""
  px = np.zeros((H, W, 4), dtype=np.uint8)
  calls = []

  def rect(x0, y0, x1, y1, a, b, c, d):
    calls.append((x0, y0, x1, y1, a, c))
    px[H - int(y1):H - int(y0), int(x0):int(x1)] = (a.r, a.g, a.b, a.a)

  monkeypatch.setattr(sp, 'rl', SimpleNamespace(
    Color=lambda r, g, b, a: SimpleNamespace(r=r, g=g, b=b, a=a), Rectangle=object,
    cpu=SimpleNamespace(rect=rect, screen=lambda: px, target_raylib=lambda: None)))
  monkeypatch.setattr(sp, 'gui_app', SimpleNamespace(width=W, height=H))
  return SimpleNamespace(px=px, calls=calls)


def color(v):
  return SimpleNamespace(r=v, g=v, b=v, a=255)


def test_gradient_covers_all_but_the_holes_once(screen):
  holes = [(20, 60, 140, 200), (260, 60, 380, 200)]
  sp.gradient(0, 30, W, 250, color(0), color(220), holes)
  hit = np.zeros((H, W), dtype=int)
  for x0, y0, x1, y1, top, bottom in screen.calls:
    hit[y0:y1, x0:x1] += 1
    assert abs(top.r - (y0 - 30)) <= 1 and abs(bottom.r - (y1 - 30)) <= 1  # the same shade as without holes
  want = np.zeros((H, W), dtype=int)
  want[30:250] = 1
  for x0, y0, x1, y1 in holes:
    want[y0:y1, x0:x1] = 0
  assert (hit == want).all()


def test_gradient_away_from_the_holes_is_one_piece(screen):
  sp.gradient(0, 0, W, 50, color(0), color(50), [(20, 60, 140, 200)])
  assert len(screen.calls) == 1


def test_pictures_are_kept_until_something_changes(screen):
  built = []

  def behind():
    screen.px[:] = 50

  def panel(r):
    built.append(r)
    screen.px[H - 260:H - 20, 20:140] = 9
    screen.px[H - 21, 20:30] = 50  # a rounded corner: what's behind shows there

  s = sp.StillPanels()
  for _ in range(sp.SETTLE):
    s.begin('day', [PANEL], behind, panel)
    assert not s.holes and not built  # not while it may still be changing
  for _ in range(3):
    s.begin('day', [PANEL], behind, panel)
  assert s.holes == [(20, 20 + sp.CORNER, 140, 260 - sp.CORNER)] and len(built) == 1

  screen.px[:] = 200  # the next frame's scene
  s.paste()
  assert (screen.px[H - 150, 20:140] == 9).all() and (screen.px[H - 150, :20] == 200).all() and (screen.px[H - 150, 140:] == 200).all()
  assert (screen.px[H - 21, 20:30] == 200).all() and (screen.px[H - 21, 30:140] == 9).all()
  assert (screen.px[:H - 260] == 200).all() and (screen.px[H - 20:] == 200).all()

  s.begin('night', [PANEL], behind, panel)
  assert not s.holes  # drawn the usual way meanwhile
  for _ in range(sp.SETTLE):
    s.begin('night', [PANEL], behind, panel)
  assert s.holes and len(built) == 2


def test_another_screen_size_draws_the_usual_way(screen, monkeypatch):
  monkeypatch.setattr(sp, 'gui_app', SimpleNamespace(width=W // 2, height=H // 2))
  s = sp.StillPanels()
  for _ in range(2 * sp.SETTLE):
    s.begin('day', [PANEL], lambda: None, lambda r: None)
  assert not s.holes
