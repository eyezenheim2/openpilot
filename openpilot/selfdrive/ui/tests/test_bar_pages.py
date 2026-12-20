"""The tap bar's two screens: camera offset, speaker volume; a left swipe to the next, a right swipe back."""
import importlib.util
import sys
import types
from pathlib import Path


def _pages():
  rl = types.ModuleType('raylib_nb')
  rl.Color = lambda *c: c
  rl.Rectangle = object
  saved = sys.modules.get('raylib_nb')
  sys.modules['raylib_nb'] = rl
  try:
    spec = importlib.util.spec_from_file_location('bar_pages', Path(__file__).parents[1] / 'mici/onroad/bar_pages.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
  finally:
    if saved is None:
      sys.modules.pop('raylib_nb', None)
    else:
      sys.modules['raylib_nb'] = saved
  return mod


class _Params(dict):
  def get(self, k, return_default=False):
    return super().get(k)

  def put(self, k, v):
    self[k] = v


def test_left_swipes_go_forward_right_swipes_back():
  bp = _pages()
  assert bp.PAGES == ("CAMERA OFFSET", "SPEAKER VOLUME")
  assert bp.swipe(0, -120, 10) == 1  # camera offset -> speaker volume
  assert bp.swipe(1, -120, 10) == 1  # the last
  assert bp.swipe(1, 120, 10) == 0
  assert bp.swipe(0, 120, 10) == -1  # back past camera offset: close the bar


def test_taps_and_up_down_swipes_are_not_page_swipes():
  bp = _pages()
  assert bp.swipe(0, -20, 0) is None  # a tap
  assert bp.swipe(0, -100, 150) is None  # more up/down than sideways
  assert bp.swipe(1, 100, -120) is None


def test_volume_steps_within_its_range():
  bp = _pages()
  p = _Params()
  assert bp.volume_now(p) == bp.VOLUME_DEFAULT  # unset
  assert bp.step_volume(p, up=True) == 90 and p['DriveNarrationVolume'] == 90
  for _ in range(5):
    bp.step_volume(p, up=True)
  assert p['DriveNarrationVolume'] == 100
  for _ in range(15):
    bp.step_volume(p, up=False)
  assert p['DriveNarrationVolume'] == 10  # never silent: a tap on the speed mutes her
  p['DriveNarrationVolume'] = 'junk'
  assert bp.volume_now(p) == bp.VOLUME_DEFAULT
