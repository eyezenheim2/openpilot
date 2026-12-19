from types import SimpleNamespace

import numpy as np

from openpilot.selfdrive.ui.mici.onroad.top_view import LINE, TopView
from openpilot.selfdrive.ui.mici.onroad.model_renderer import LANE_LINE_COLORS
from openpilot.selfdrive.ui.ui_state import UIStatus


def view(spread, curve=0.0):
  v = TopView.__new__(TopView)
  v._lane_spread = spread
  xs = np.linspace(0, 100, 33)
  v._path = np.column_stack((xs, curve * xs ** 2)).astype(np.float32)
  return v


def test_lanes_spread_from_our_path():
  v = view(1.5, curve=0.001)
  line = np.column_stack((v._path[:, 0], v._path[:, 1] + 1.8)).astype(np.float32)
  out = v._spread_line(line)
  assert np.allclose(out[:, 1] - v._path[:, 1], 2.7, atol=1e-3) and np.allclose(out[:, 0], line[:, 0])
  assert abs(v._spread(50.0, 2.5) - 2.5) < 1e-3  # on our path: stays there


def test_a_car_stays_on_its_side_of_the_line():
  v = view(1.35)
  assert v._spread(20.0, 1.7) < v._spread(20.0, 1.8) < v._spread(20.0, 1.9)
  assert view(1.0)._spread(20.0, 3.6) == 3.6  # the comma four: where it really is


def test_nothing_to_spread_without_a_path():
  v = view(1.35)
  v._path = np.zeros((0, 2), np.float32)
  assert v._spread(10.0, 1.8) == 1.8 and v._spread_line(np.zeros((0, 2), np.float32)).shape == (0, 2)


def test_lines_thicken_with_confidence():
  v = TopView.__new__(TopView)
  v._comma_lines = True
  widths = [v._line_half(p) for p in (0.0, 0.3, 0.7, 1.0)]
  assert widths == sorted(widths) and widths[-1] > 2 * widths[1] and v._line_half(1.2) == widths[-1]
  v._comma_lines = False
  assert v._line_half(0.2) == v._line_half(1.0)


def colored(status, torque=0.0, comma_lines=True):
  v = TopView.__new__(TopView)
  v._comma_lines = comma_lines
  v._status = SimpleNamespace(color=lambda colors: colors[status])
  v._torque = SimpleNamespace(x=torque)
  return v


def test_our_lines_are_green_when_engaged():
  green = (0, 255, 64)
  v = colored(UIStatus.ENGAGED)
  assert v._line_color(True, True) == v._line_color(True, False) == green and v._line_color(False, True) == LINE  # outer ones aren't
  for status in (UIStatus.DISENGAGED, UIStatus.OVERRIDE):
    c = LANE_LINE_COLORS[status]
    assert colored(status)._line_color(True, True) == (c.r, c.g, c.b) != green
  assert colored(UIStatus.ENGAGED, comma_lines=False)._line_color(True, True) == LINE  # the comma four's top view: as it was


def test_steering_hard_turns_the_outside_line_orange():
  v = colored(UIStatus.ENGAGED, torque=0.9)  # positive here: steering right, so the left line
  r, g, b = v._line_color(True, True)
  assert r > 240 and 100 < g < 130 and b < 15 and v._line_color(True, False) == (0, 255, 64)
