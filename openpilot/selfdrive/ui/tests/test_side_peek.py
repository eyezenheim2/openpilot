"""The comma four's right swipe while engaged (mici/onroad/side_peek.py)."""
from types import SimpleNamespace

import pytest

from openpilot.selfdrive.ui.mici.onroad import side_peek as sp


class _View:
  def __init__(self, picture):
    self.picture, self.drawn = picture, 0

  def render_view(self, content, show, full=False):
    self.drawn += self.picture
    return self.picture


@pytest.fixture
def peek(tmp_path, monkeypatch):
  clock = [100.0]
  monkeypatch.setattr(sp.time, 'monotonic', lambda: clock[0])
  monkeypatch.setattr(sp, 'UIStatus', SimpleNamespace(DISENGAGED='off'))
  monkeypatch.setattr(sp, 'ui_state', SimpleNamespace(started=True, smart_camera_mode=False, status='on'))
  p = sp.SidePeek(_View(False), _View(True), str(tmp_path / 'peek'))
  return p, clock, tmp_path / 'peek'


def test_a_right_swipe_while_engaged_opens_it_for_a_while(peek):
  p, clock, path = peek
  assert p.takes_swipe() and p.swipe(120, 10) and p.is_open()
  assert float(path.read_text()) == 100.0 + sp.PEEK_S  # what blindspotd reads
  assert not p.takes_swipe()  # the next right swipe goes to the home screen
  clock[0] += sp.PEEK_S
  assert not p.is_open() and p.takes_swipe()


def test_other_swipes_and_not_engaged_do_nothing(peek):
  p, _, path = peek
  for dx, dy in ((-120, 0), (40, 0), (120, 90), (0, 0)):
    assert not p.swipe(dx, dy)
  sp.ui_state.status = 'off'
  assert not p.takes_swipe() and not p.swipe(120, 0)
  sp.ui_state.status, sp.ui_state.started = 'on', False
  assert not p.swipe(120, 0)
  sp.ui_state.started, sp.ui_state.smart_camera_mode = True, True
  assert not p.swipe(120, 0) and not path.exists()


def test_a_tap_or_a_turn_signal_closes_it(peek):
  p, _, path = peek
  assert not p.close()  # not open: the tap does what it always did
  p.swipe(120, 0)
  assert p.close() and not p.is_open() and float(path.read_text()) == 0.0
  p.swipe(120, 0)
  p.render(None, signalling=True)
  assert not p.is_open() and p._views[1].drawn == 0


def test_it_draws_whichever_camera_has_a_picture(peek):
  p, _, _ = peek
  p.render(None, signalling=False)
  assert p._views[1].drawn == 0  # closed
  p.swipe(120, 0)
  p.render(None, signalling=False)
  assert p._views[1].drawn == 1
