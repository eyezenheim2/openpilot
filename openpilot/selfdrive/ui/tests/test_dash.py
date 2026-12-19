"""The comma four's car dashboard screen (mici/onroad/dash.py): what it shows, not how it looks."""
import pytest

from openpilot.selfdrive.ui.mici.onroad import dash


def test_the_brake_percent_rides_on_the_marker():
  for frac in (0.3, 0.5, 0.8):
    x, y, w, h = dash.brake_pill(frac, 40, 23, 536, 240)
    assert x + w / 2 == pytest.approx(536 * frac)
  for frac in (0.15, 1.0):  # at the ends it stays on the screen
    x, y, w, h = dash.brake_pill(frac, 46, 23, 536, 240)
    assert x >= 0 and x + w <= 536
  assert y >= 213 and y + h <= 240  # under the speed limit sign and the follow distance percent


def test_the_car_ahead():
  assert dash.lead_text(True, 15.0, -5.0, False) == ("49", "ft ahead", True)
  assert dash.lead_text(True, 15.0, -0.2, True) == ("15", "m ahead", False)
  assert dash.lead_text(False, 0.0, 0.0, False) == ("--", "clear", False)


def test_one_warning_at_a_time_worst_first():
  assert dash.warning(60.0, 14.1, 0.6, False) is None
  assert dash.warning(60.0, None, 0.0, False) is None  # nothing known yet isn't a problem
  assert dash.warning(60.0, 14.1, 0.1, True) == "LOW FUEL"
  assert dash.warning(60.0, 11.7, 0.1, True) == "WEAK CAR BATTERY"
  assert dash.warning(90.0, 11.7, 0.1, True) == "COMMA IS HOT"


def test_a_lost_connection_is_said_for_a_moment():
  o = dash.Offline()
  assert not o.update(True, 100.0) and not o.update(True, 110.0)
  assert o.update(True, 121.0) and not o.update(True, 131.0)
  assert not o.update(False, 132.0) and not o.update(True, 133.0)  # it starts over


def test_the_panels_fit_the_screen():
  for x, y, w, h in (dash.LEFT, dash.RIGHT):
    assert x >= 0 and x + w <= 536 and y >= 0 and y + h <= 222  # the brake bar's marker starts at 222
  assert dash.LEFT[0] + dash.LEFT[2] <= dash.CAM_X <= dash.MID_X and dash.MID_X + dash.MID_W <= dash.RIGHT[0]
