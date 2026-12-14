"""The tap bar: camera offset, damping and centering rows; a row's left half steps it down, the right half up."""
import importlib.util
import sys
import types
from pathlib import Path


def _bar():
  rl = types.ModuleType('raylib_nb')
  rl.Color = lambda *c: c
  rl.Rectangle = lambda x, y, w, h: types.SimpleNamespace(x=x, y=y, width=w, height=h)
  saved = sys.modules.get('raylib_nb')
  sys.modules['raylib_nb'] = rl
  try:
    spec = importlib.util.spec_from_file_location('offset_bar', Path(__file__).parents[1] / 'mici/onroad/offset_bar.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
  finally:
    if saved is None:
      sys.modules.pop('raylib_nb', None)
    else:
      sys.modules['raylib_nb'] = saved
  return mod, rl.Rectangle(0, 0, 536, 240)


class _Params(dict):
  def get(self, k, return_default=False):
    return super().get(k, 0.0 if return_default else None)

  def put(self, k, v):
    self[k] = v


def _y(ob, rect, row):
  top, height = ob.bar_rect(rect)
  return top + (row + 0.5) * height / ob.ROWS


def test_each_row_steps_its_own_setting():
  ob, rect = _bar()
  p = _Params(CameraOffset=0.02)
  assert ob.tap(p, rect, 500, _y(ob, rect, 0)) == 0.03 and p['CameraOffset'] == 0.03  # right half: up
  assert ob.tap(p, rect, 30, _y(ob, rect, 0)) == 0.02
  assert ob.tap(p, rect, 500, _y(ob, rect, 1)) is None and p['PlantedDamping'] == 3  # 100% -> 150%
  ob.tap(p, rect, 30, _y(ob, rect, 2))
  assert p['PlantedCentering'] == 1 and p['CameraOffset'] == 0.02  # 100% -> 75%, offset untouched


def test_limits():
  ob, rect = _bar()
  p = _Params(CameraOffset=0.35, PlantedDamping=4, PlantedCentering=0)
  ob.tap(p, rect, 500, _y(ob, rect, 0))
  ob.tap(p, rect, 500, _y(ob, rect, 1))
  ob.tap(p, rect, 30, _y(ob, rect, 2))
  assert (p['CameraOffset'], p['PlantedDamping'], p['PlantedCentering']) == (0.35, 4, 0)
  assert ob.row_at(rect, -50) == 0 and ob.row_at(rect, 999) == ob.ROWS - 1  # taps above or below the bar: the nearest row
  assert ob.trim_index(_Params(PlantedDamping='junk'), 'PlantedDamping') == ob.TRIM_DEFAULT
