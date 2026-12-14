"""The two borders (mici/onroad/speed_lock_border.py): the speed lock's outside (fades in and out, dims behind a close
car, hides), openpilot's state inside (always)."""
import importlib.util
import sys
from pathlib import Path
import types
from unittest.mock import MagicMock

from openpilot.cereal import log


def _border(status='engaged', on=True):
  rl = MagicMock()
  rl.Rectangle = lambda x, y, w, h: types.SimpleNamespace(x=x, y=y, width=w, height=h)
  rl.Color = lambda *c: c
  ui = types.ModuleType('openpilot.selfdrive.ui.ui_state')

  class UIStatus:
    DISENGAGED, ENGAGED, OVERRIDE = 'disengaged', 'engaged', 'override'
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


def _set(state, mph, lead_d=None):
  """carState and radarState as the comma sends them (the real message format: a wrong field name fails here too)."""
  cs = log.Event.new_message().init('carState')
  cs.vEgo = mph / 2.23694
  rs = log.Event.new_message().init('radarState')
  if lead_d is not None:
    rs.leadOne.present, rs.leadOne.dRel = True, lead_d
  state.sm = {'carState': cs, 'radarState': rs}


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
  _set(state, 50, 30.0)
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


def test_draws_and_an_error_never_reaches_the_screen():
  b, state, mod = _border()
  _set(state, 65)
  b._last = 0.0
  b._watch.update = lambda: (104.6, [])
  rect = mod.rl.Rectangle(144, 0, 928, 480)
  for _ in range(30):
    b.render(rect)
  assert mod.rl.draw_rectangle_rounded_lines_ex.call_count > 0 and not b._broken
  state.sm = {}  # anything going wrong inside (here: no messages at all)
  b.render(rect)  # doesn't raise ...
  assert b._broken
  calls = mod.rl.draw_rectangle_rounded_lines_ex.call_count
  b.render(rect)
  assert mod.rl.draw_rectangle_rounded_lines_ex.call_count == calls  # ... and the border stays off


def _colors(mod):
  """The colors drawn in the last render, outside in."""
  return [c.args[4] for c in mod.rl.draw_rectangle_rounded_lines_ex.call_args_list]


def test_two_borders_purple_outside_the_state_inside():
  b, state, mod = _border()
  _set(state, 65)
  b._last = 0.0
  rect = mod.rl.Rectangle(72, 0, 464, 240)
  b._watch.update = lambda: (104.6, [])
  b._alpha = 1.0  # faded in (the fade itself: test_fades_in_dims_and_fades_out)
  mod.rl.draw_rectangle_rounded_lines_ex.reset_mock()
  b.render(rect)
  black, purple, inside = _colors(mod)
  assert purple == (*mod.PURPLE, 255) and inside == (*mod.STATE_COLORS['ENGAGED'], 255)
  # the outside ring is outside the inside one, with a gap
  bands = [c.args for c in mod.rl.draw_rectangle_rounded_lines_ex.call_args_list]
  assert mod.OUTER[1] < mod.INNER[0] and bands[1][0].x < bands[2][0].x
  # no lock: the inside one still shows openpilot's state, in the same place (the outside is black)
  b._watch.update = lambda: (None, [])
  b._next_watch, b._alpha = 0.0, 0.0  # faded out
  mod.rl.draw_rectangle_rounded_lines_ex.reset_mock()
  b.render(rect)
  assert _colors(mod) == [mod.rl.BLACK, (*mod.STATE_COLORS['ENGAGED'], 255)]
  # each state its stock color; anything unknown: disengaged
  for status, name in (('disengaged', 'DISENGAGED'), ('override', 'OVERRIDE'), ('engaged', 'ENGAGED'), ('?', 'DISENGAGED')):
    assert mod.state_color(status) == mod.STATE_COLORS[name]
