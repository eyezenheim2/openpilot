"""The tap bar's three screens: camera offset, damping, centering; a left swipe to the next, a right swipe back."""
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
  assert bp.swipe(0, -120, 10) == 1  # camera offset -> damping
  assert bp.swipe(1, -120, 10) == 2  # damping -> centering
  assert bp.swipe(2, -120, 10) == 2  # centering is the last
  assert bp.swipe(2, 120, 10) == 1
  assert bp.swipe(1, 120, 10) == 0
  assert bp.swipe(0, 120, 10) == -1  # back past camera offset: close the bar


def test_taps_and_up_down_swipes_are_not_page_swipes():
  bp = _pages()
  assert bp.swipe(0, -20, 0) is None  # a tap
  assert bp.swipe(0, -100, 150) is None  # more up/down than sideways
  assert bp.swipe(1, 100, -120) is None


def test_trims_step_within_their_range():
  bp = _pages()
  p = _Params()
  assert bp.trim_index(p, 1) == bp.TRIM_DEFAULT  # unset: 100%
  bp.step_trim(p, 1, up=True)
  assert p['PlantedDamping'] == 3
  for _ in range(5):
    bp.step_trim(p, 1, up=True)
  assert p['PlantedDamping'] == len(bp.TRIMS) - 1
  bp.step_trim(p, 2, up=False)
  assert p['PlantedCentering'] == 1 and 'PlantedCentering' in p
  for _ in range(5):
    bp.step_trim(p, 2, up=False)
  assert p['PlantedCentering'] == 0
  p['PlantedDamping'] = 'junk'
  assert bp.trim_index(p, 1) == bp.TRIM_DEFAULT
