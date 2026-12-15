"""The learning circle's percent: rounded down, so 100% only once the model is ready for a review."""
import importlib.util
import sys
import types
from pathlib import Path

STUBS = ('raylib_nb', 'openpilot.system.ui.lib.application', 'openpilot.system.ui.lib.text_measure')


def _ring():
  rl = types.ModuleType('raylib_nb')
  rl.Color = lambda *c: c
  app = types.ModuleType(STUBS[1])
  app.FontWeight, app.gui_app = object, object
  tm = types.ModuleType(STUBS[2])
  tm.measure_text_cached = None
  saved = {k: sys.modules.get(k) for k in STUBS}
  sys.modules.update(dict(zip(STUBS, (rl, app, tm), strict=True)))
  try:
    spec = importlib.util.spec_from_file_location('learning_bar', Path(__file__).parents[1] / 'mici/onroad/learning_bar.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
  finally:
    for k, v in saved.items():
      if v is None:
        sys.modules.pop(k, None)
      else:
        sys.modules[k] = v
  return mod


def test_percent():
  ring = _ring()
  assert ring.percent({'fill': 0.0, 'ready': False}) == 0
  assert ring.percent({'fill': 0.5, 'ready': False}) == 50
  assert ring.percent({'fill': 0.999, 'ready': False}) == 99
  assert ring.percent({'fill': 1.0, 'ready': True}) == 100


def test_percent_from_stops():
  from openpilot.selfdrive.controls.lib import learning
  ring = _ring()
  stops = [{'model': 'M', 'kind': 'light'}] * 10 + [{'model': 'M', 'kind': 'sign'}] * 5
  assert ring.percent(learning.progress(stops, 'M')) == 50
