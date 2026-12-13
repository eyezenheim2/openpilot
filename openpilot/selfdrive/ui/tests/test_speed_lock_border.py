"""The speed lock border (mici/onroad/speed_lock_border.py): fades in and out, dims behind a close car, hides."""
import importlib.util
import sys
from pathlib import Path
import types
from unittest.mock import MagicMock


class _Lead:
  def __init__(self, status=False, d_rel=0.0):
    self.status, self.dRel = status, d_rel


def _border(status='engaged', on=True):
  rl = MagicMock()
  rl.Rectangle = lambda x, y, w, h: types.SimpleNamespace(x=x, y=y, width=w, height=h)
  rl.Color = lambda *c: c
  ui = types.ModuleType('openpilot.selfdrive.ui.ui_state')

  class UIStatus:
    DISENGAGED, ENGAGED = 'disengaged', 'engaged'
  state = types.SimpleNamespace(status=status, params=MagicMock(), sm={})
  state.params.get_bool.return_value = on
  ui.ui_state, ui.UIStatus = state, UIStatus
  name = 'openpilot.selfdrive.ui.mici.onroad.speed_lock_border'
  saved = {k: sys.modules.get(k) for k in ('raylib_nb', 'openpilot.selfdrive.ui.ui_state')}
  sys.modules.update({'raylib_nb': rl, 'openpilot.selfdrive.ui.ui_state': ui})
  try:  # straight from the file: the onroad package itself pulls in the whole UI
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / 'mici/onroad/speed_lock_border.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
  finally:  # only the stand-ins go back: everything else imported stays loaded
    for k, v in saved.items():
      if v is None:
        sys.modules.pop(k, None)
      else:
        sys.modules[k] = v
  b = mod.SpeedLockBorder()
  return b, state, mod


def _set(state, mph, lead=None):
  lead = lead or _Lead()
  state.sm = {'carState': types.SimpleNamespace(vEgo=mph / 2.23694), 'radarState': types.SimpleNamespace(leadOne=lead)}


def _run(b, kph, seconds, t0, hidden=False):
  b._watch.update = lambda: (kph, [])
  t, a = t0, 0.0
  for _ in range(round(seconds / 0.05)):
    t += 0.05
    a = b._update(t, hidden)
  return t, a


def test_fades_in_dims_and_fades_out():
  b, state, mod = _border()
  _set(state, 65)
  b._last = 0.0
  t, a = _run(b, 104.6, mod.FADE_IN_S + 0.1, 0.0)
  assert a == 1.0  # locked: purple, faded in
  _set(state, 50, _Lead(True, 30.0))
  t, a = _run(b, 104.6, 1.0, t)
  assert abs(a - 0.4) < 1e-6  # a close car holding you under the locked speed: dimmer
  _set(state, 65)
  t, a = _run(b, None, mod.FADE_OUT_S / 2, t)
  assert 0.0 < a < 1.0  # the lock ended: fading out, not gone at once
  t, a = _run(b, None, mod.FADE_OUT_S, t)
  assert a == 0.0


def test_hidden_under_alerts_disengaged_or_switched_off():
  for kw, hidden in (({}, True), ({'status': 'disengaged'}, False), ({'on': False}, False)):
    b, state, mod = _border(**kw)
    _set(state, 65)
    b._last = 0.0
    assert _run(b, 104.6, 1.0, 0.0, hidden)[1] == 0.0
