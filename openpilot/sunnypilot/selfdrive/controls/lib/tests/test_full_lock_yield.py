from types import SimpleNamespace

from opendbc.car.honda.values import CAR
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.full_lock_yield import FullLockYield


def cs(angle=0., torque=0., mph=4., pressed=True):
  return SimpleNamespace(steeringAngleDeg=angle, steeringTorque=torque, vEgo=mph * CV.MPH_TO_MS, steeringPressed=pressed)


def make(fingerprint=CAR.HONDA_ACCORD_11G):
  return FullLockYield(SimpleNamespace(carFingerprint=fingerprint))


def test_yields_near_the_stop_both_ways():
  for side in (-1, 1):
    assert make().update(cs(angle=side * 400, torque=side * 2500))


def test_yields_on_a_hard_push():
  assert make().update(cs(angle=100, torque=-3600))


def test_ordinary_fast_turn_keeps_steering():
  assert not make().update(cs(angle=300, torque=3300, mph=7))


def test_not_at_road_speed():
  assert not make().update(cs(angle=5, torque=5000, mph=36))


def test_needs_the_driver():
  assert not make().update(cs(angle=400, torque=100, pressed=False))


def test_holds_until_the_wheel_comes_back():
  y = make()
  y.update(cs(angle=400, torque=2500))
  assert all(y.update(cs(angle=400, pressed=False)) for _ in range(200))  # letting go at full lock isn't coming back
  assert all(y.update(cs(angle=300)) for _ in range(25))
  assert not all(y.update(cs(angle=300)) for _ in range(10))


def test_released_when_driving_off():
  y = make()
  y.update(cs(angle=400, torque=2500))
  assert not y.update(cs(angle=20, torque=100, mph=13))


def test_other_cars_untouched():
  assert not make(CAR.HONDA_CIVIC).update(cs(angle=480, torque=6000))
