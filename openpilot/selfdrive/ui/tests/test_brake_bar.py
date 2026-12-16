"""The brake bar: the stronger of the driver's pedal pressure and openpilot's braking, 0..1."""
import importlib.util
import sys
import types
from pathlib import Path


def _bar():
  rl = types.ModuleType('raylib_nb')
  rl.Color = lambda *c: c
  rl.Rectangle = object
  saved = sys.modules.get('raylib_nb')
  sys.modules['raylib_nb'] = rl
  try:
    spec = importlib.util.spec_from_file_location('brake_bar', Path(__file__).parents[1] / 'mici/onroad/brake_bar.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
  finally:
    if saved is None:
      sys.modules.pop('raylib_nb', None)
    else:
      sys.modules['raylib_nb'] = saved
  return mod


def test_nothing_when_not_braking():
  bb = _bar()
  assert bb.brake_fraction(-0.016, 0.5, True) == 0.0  # the pedal's resting value, openpilot speeding up
  assert bb.brake_fraction(0.0, -2.0, False) == 0.0  # openpilot not controlling the speed: its request isn't braking


def test_the_stronger_of_foot_and_openpilot():
  bb = _bar()
  assert abs(bb.brake_fraction(0.0, -1.75, True) - 0.5) < 1e-9
  assert abs(bb.brake_fraction(0.45, -0.35, True) - 0.5) < 1e-9
  assert bb.brake_fraction(2.0, -9.0, True) == 1.0  # never past full


def test_ai_only_ignores_the_foot():
  bb = _bar()  # the comma 3X's bar: openpilot's braking only
  assert bb.brake_fraction(0.9, 0.0, False, ai_only=True) == 0.0  # a firm press alone: nothing
  assert abs(bb.brake_fraction(0.9, -1.75, True, ai_only=True) - 0.5) < 1e-9  # openpilot's half, not the foot's full


def test_round_ends_and_colors():
  bb = _bar()
  assert bb.pill_half(0.0, 100, 6) == 0.0 and bb.pill_half(50, 100, 6) == 6  # a point at the very end, full height inside
  assert 0 < bb.pill_half(1.0, 100, 6) < bb.pill_half(3.0, 100, 6) < 6  # the round end grows toward the middle
  assert bb.pill_half(99.0, 100, 6) == bb.pill_half(1.0, 100, 6)  # both ends alike
  assert bb.color_at(0.0) == (60, 186, 84) and bb.color_at(1.0) == (255, 59, 48) and bb.color_at(0.5) == (255, 230, 0)
