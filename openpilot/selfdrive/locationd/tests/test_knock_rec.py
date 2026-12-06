from openpilot.selfdrive.locationd.knock_rec import Taps
from openpilot.selfdrive.locationd.tests.test_knockd import RATE_HZ, _knocks


def _play(times, seconds=8.0, **kw):
  lines: list[str] = []
  taps = Taps(out=lines.append)
  accel = _knocks(times, **kw)
  for i in range(int(seconds * RATE_HZ)):
    t = i / RATE_HZ
    taps.update(t, *accel(t))
  return taps, lines


def test_a_double_knock_is_shown():
  taps, lines = _play([4.0, 4.3])
  assert len(taps.knocks) == 2 and len(taps.doubles) == 1
  assert any("DOUBLE KNOCK" in s for s in lines)
  assert "double knocks: 1" in taps.summary()


def test_knocks_too_far_apart_say_why():
  taps, lines = _play([4.0, 5.2])
  assert len(taps.knocks) == 2 and not taps.doubles
  assert any("one knock only" in s for s in lines), lines


def test_three_knocks_say_why():
  taps, lines = _play([4.0, 4.3, 4.6])
  assert not taps.doubles
  assert any("third knock" in s for s in lines), lines


def test_knocks_a_little_too_far_apart_say_how_far():
  taps, lines = _play([4.0, 4.9])
  assert not taps.doubles
  assert any("0.90 s apart" in s for s in lines), lines


def test_quiet_comma_prints_nothing():
  taps, lines = _play([])
  assert lines == [] and "knocks: 0" in taps.summary()


def test_a_light_tap_says_too_light():
  taps, lines = _play([4.0], size=0.18)
  assert not taps.knocks and taps.light == 1
  assert any("light tap" in s for s in lines), lines
