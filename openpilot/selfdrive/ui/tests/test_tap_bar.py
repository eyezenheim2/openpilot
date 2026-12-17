"""The comma 3X's tap bar (onroad/tap_bar.py): camera offset, steer ratio and speaker volume."""
import raylib_nb as rl

from openpilot.selfdrive.ui.onroad.tap_bar import TapBar, BAR_S, step_offset, RATIO_PAGE, VOLUME_PAGE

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

  def put_bool(self, key, value):
    self.values[key] = bool(value)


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
  assert step_offset(0.50, True) == 0.50 and step_offset(0.35, True) == 0.36
  assert step_offset(-0.50, False) == -0.50


def test_swipes_go_to_steer_ratio_and_speaker_volume_and_back():
  bar = TapBar()
  bar.open(0.0)
  assert not bar.swipe(1.0, -100, 0)  # too short here: the four's 80 px, twice as long
  assert bar.swipe(1.0, -200, 10) and bar.page == RATIO_PAGE
  assert bar.swipe(1.0, -200, 10) and bar.page == VOLUME_PAGE
  assert bar.swipe(1.0, -200, 0) and bar.page == VOLUME_PAGE  # the last screen
  assert bar.swipe(1.0, 200, 0) and bar.page == RATIO_PAGE
  assert bar.swipe(1.0, 200, 0) and bar.page == 0
  assert bar.swipe(1.0, 200, 0) and not bar.is_open(1.0)  # right from camera offset: closed


def test_steer_ratio_fixes_the_learned_one_then_steps_while_stopped():
  params = FakeParams()
  bar = TapBar()
  bar.open(0.0)
  bar.page = RATIO_PAGE
  assert bar.tap(1.0, RIGHT, VIEW, params, learned_ratio=15.34, v_ego=0.0) is None
  assert params.values == {"FixedSteerRatioBase": 15.3, "FixedSteerRatioEnabled": True, "FixedSteerRatio": 15.4}
  bar.tap(1.0, LEFT, VIEW, params, learned_ratio=15.34, v_ego=0.0)
  bar.tap(1.0, LEFT, VIEW, params, learned_ratio=15.34, v_ego=0.0)
  assert params.values["FixedSteerRatio"] == 15.2 and params.values["FixedSteerRatioBase"] == 15.3


def test_steer_ratio_not_while_moving_not_unlearned_and_not_past_its_range():
  params = FakeParams()
  bar = TapBar()
  bar.open(0.0)
  bar.page = RATIO_PAGE
  bar.tap(1.0, RIGHT, VIEW, params, learned_ratio=15.3, v_ego=10.0)
  assert params.values == {} and bar.note == "STOP TO CHANGE"
  bar.tap(1.0, RIGHT, VIEW, params, learned_ratio=0.0, v_ego=0.0)
  assert params.values == {} and bar.note == "NOT LEARNED YET"
  params = FakeParams(FixedSteerRatioEnabled=True, FixedSteerRatioBase=16.0, FixedSteerRatio=20.0)  # 125% of 16
  bar.tap(1.0, RIGHT, VIEW, params, learned_ratio=15.0, v_ego=0.0)
  assert params.values["FixedSteerRatio"] == 20.0 and bar.note == "12.0 TO 20.0"


def test_speaker_volume_steps_by_10_between_0_and_100():
  params = FakeParams(DriveNarrationVolume=80)
  bar = TapBar()
  bar.open(0.0)
  bar.page = VOLUME_PAGE
  bar.tap(1.0, RIGHT, VIEW, params)
  assert params.values["DriveNarrationVolume"] == 90
  bar.tap(1.0, RIGHT, VIEW, params)
  bar.tap(1.0, RIGHT, VIEW, params)
  assert params.values["DriveNarrationVolume"] == 100
  params.values["DriveNarrationVolume"] = 5
  bar.tap(1.0, LEFT, VIEW, params)
  assert params.values["DriveNarrationVolume"] == 0
  bar.tap(1.0, LEFT, VIEW, params)
  assert params.values["DriveNarrationVolume"] == 0


def test_up_and_down_swipes_are_not_its():
  bar = TapBar()
  bar.open(0.0)
  assert not bar.swipe(1.0, 50, 300)
  assert bar.page == 0 and bar.is_open(1.0)
