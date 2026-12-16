"""The comma 3X's tap bar (onroad/tap_bar.py): the comma four's camera offset / damping / centering bar."""
import raylib_nb as rl

from openpilot.selfdrive.ui.onroad.tap_bar import TapBar, BAR_S, step_offset

VIEW = rl.Rectangle(30, 30, 2100, 1020)
LEFT, RIGHT = 400.0, 1800.0


class FakeParams:
  def __init__(self, **values):
    self.values = dict(values)

  def get(self, key, return_default=False):
    return self.values.get(key)

  def put(self, key, value):
    self.values[key] = value

  def get_bool(self, key):
    return bool(self.values.get(key))


def test_a_tap_opens_it_for_a_while():
  bar = TapBar()
  assert not bar.is_open(10.0)
  bar.open(10.0)
  assert bar.is_open(10.0 + BAR_S - 0.1)
  assert not bar.is_open(10.0 + BAR_S)


def test_taps_step_the_camera_offset_and_keep_it_open():
  params = FakeParams(CameraOffset=0.04)
  bar = TapBar()
  bar.open(0.0)
  assert bar.tap(4.0, RIGHT, VIEW, params) == 0.05
  assert params.values["CameraOffset"] == 0.05
  assert bar.is_open(4.0 + BAR_S - 0.1)
  assert bar.tap(4.0, LEFT, VIEW, params) == 0.04


def test_the_offset_stops_at_its_ends():
  assert step_offset(0.35, True) == 0.35
  assert step_offset(-0.35, False) == -0.35


def test_swipes_go_to_damping_and_centering_and_back():
  params = FakeParams(PlantedDamping=2, PlantedCentering=2)
  bar = TapBar()
  bar.open(0.0)
  assert not bar.swipe(1.0, -100, 0)  # too short here: the four's 80 px, twice as long
  assert bar.swipe(1.0, -200, 10) and bar.page == 1
  assert bar.tap(1.0, RIGHT, VIEW, params) is None and params.values["PlantedDamping"] == 3
  assert bar.swipe(1.0, -200, 10) and bar.page == 2
  bar.tap(1.0, LEFT, VIEW, params)
  assert params.values["PlantedCentering"] == 1
  assert bar.swipe(1.0, -200, 0) and bar.page == 2  # the last screen
  assert bar.swipe(1.0, 200, 0) and bar.page == 1
  assert bar.swipe(1.0, 200, 0) and bar.page == 0
  assert bar.swipe(1.0, 200, 0) and not bar.is_open(1.0)  # right from camera offset: closed


def test_up_and_down_swipes_are_not_its():
  bar = TapBar()
  bar.open(0.0)
  assert not bar.swipe(1.0, 50, 300)
  assert bar.page == 0 and bar.is_open(1.0)
