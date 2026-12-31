"""The right side camera's blind spot: when a car counts, and when it warns."""
from pathlib import Path

import numpy as np

from openpilot.selfdrive.dashcam import sided

MPH = 1 / sided.MS_TO_MPH


def test_a_car_counts_at_once_and_holds_through_a_miss():
  p = sided.Presence()
  assert not p.update(0.0, False)
  assert p.update(0.2, True)  # night_cars has followed it for a while already
  assert p.update(1.0, False)  # a missed picture or a few
  assert not p.update(1.3, False)  # gone past HOLD_S


def test_no_yolo():
  # taken out Dec 31 2026: no model file, no onnxruntime, nothing that waits for the small model
  code = Path(sided.__file__).read_text(encoding='utf-8').split('"""', 2)[2].lower()
  assert not [w for w in ('yolo', 'onnx', 'detector', 'small_model', 'pedestrians') if w in code]


def test_blinker_with_a_car_warns_once_per_signal():
  b = sided.BlinkerWarn()
  assert not b.update(0.0, False, True, 40 * MPH)  # no car
  assert b.update(0.5, True, True, 40 * MPH)
  assert not b.update(1.0, True, True, 40 * MPH)  # same signal
  assert not b.update(1.2, True, False, 40 * MPH)  # the blinker's off phase
  assert not b.update(1.5, True, True, 40 * MPH)  # still the same signal
  b.update(2.0, False, False, 40 * MPH)
  b.update(4.5, False, False, 40 * MPH)  # off long enough
  assert b.update(5.0, True, True, 40 * MPH)  # a new signal


def test_no_blinker_warning_when_slow():
  b = sided.BlinkerWarn()
  assert not b.update(0.0, True, True, 8 * MPH)  # parking lots, turns at lights
  assert b.update(1.0, True, True, 13 * MPH)  # Dec 15 2026: the 10:45 merge right was at 13-16 mph


def test_no_warning_without_the_blinker():
  b = sided.BlinkerWarn()
  assert not b.update(0.0, True, False, 40 * MPH)


def test_it_stays_night_while_headlights_light_up_the_picture():
  n = sided.Night()
  dark, bright = np.zeros((90, 160, 3), np.uint8), np.full((90, 160, 3), 90, np.uint8)
  assert not n.update(0.0, bright)
  assert n.update(1.0, dark)
  assert n.update(5.0, bright)  # a car right beside
  assert not n.update(1.1 + sided.NIGHT_HOLD_S, bright)
