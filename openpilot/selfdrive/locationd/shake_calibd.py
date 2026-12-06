#!/usr/bin/env python3
"""Shake to reset calibration: while the car is off, shaking the comma by hand resets its calibration, like Settings
-> Device -> reset calibration, and shows a message on the home screen.

Runs only offroad (sensord owns the IMU onroad): reads the accelerometer itself at ~50 Hz over I2C. A shake is
SHAKE_PEAKS swings of at least SHAKE_G away from the slow average (gravity) within SHAKE_WINDOW_S: a door slam or someone getting in
rings once or twice and stays well under it. Turn it off with the ShakeCalibReset setting (Settings -> Developer).
"""
import math
import time
from collections import deque

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

G = 9.81
SHAKE_G = 0.7  # g: a swing counts at this far from the slow average (gravity, however the comma is tilted)
LP_S = 0.5  # s: that slow average's time constant
SHAKE_PEAKS = 6  # swings ...
SHAKE_WINDOW_S = 2.0  # ... within this long
PEAK_GAP_S = 0.08  # s: one swing per peak (a peak's samples above the line count once)
COOLDOWN_S = 30.0  # s after a reset before another
RATE_HZ = 50.0
ALERT = "Offroad_CalibrationReset"
SETTING = "ShakeCalibReset"
RESET_PARAMS = ("CalibrationParams", "LiveTorqueParameters", "LiveParametersV2", "LiveDelay")  # as the settings button


class ShakeDetector:
  def __init__(self):
    self._peaks: deque[float] = deque()
    self._above = False
    self._last_peak = -1e9
    self._last_shake = -1e9
    self._lp: list[float] | None = None
    self._t: float | None = None

  def update(self, t: float, ax: float, ay: float, az: float) -> bool:
    """One reading (m/s^2) at time t (s): True when it completes a shake."""
    a = (ax, ay, az)
    if self._lp is None or self._t is None:
      self._lp = list(a)
    else:
      k = min(1.0, max(0.0, t - self._t) / LP_S)
      self._lp = [lp + (v - lp) * k for lp, v in zip(self._lp, a, strict=True)]
    self._t = t
    dev = math.sqrt(sum((v - lp) ** 2 for v, lp in zip(a, self._lp, strict=True))) / G
    above = dev >= SHAKE_G
    if above and not self._above and t - self._last_peak >= PEAK_GAP_S:
      self._peaks.append(t)
      self._last_peak = t
    self._above = above
    while self._peaks and t - self._peaks[0] > SHAKE_WINDOW_S:
      self._peaks.popleft()
    if len(self._peaks) >= SHAKE_PEAKS and t - self._last_shake >= COOLDOWN_S:
      self._peaks.clear()
      self._last_shake = t
      return True
    return False


def reset_calibration(params: Params) -> None:
  for k in RESET_PARAMS:
    params.remove(k)
  params.put_bool("OnroadCycleRequested", True)
  from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
  set_offroad_alert(ALERT, True)


def read_accel(sensor) -> tuple[float, float, float]:
  scale = G * 2.0 / (1 << 15)
  b = sensor.read(sensor.LSM6DS3_ACCEL_I2C_REG_OUTX_L_XL, 6)
  return (sensor.parse_16bit(b[0], b[1]) * scale, sensor.parse_16bit(b[2], b[3]) * scale,
          sensor.parse_16bit(b[4], b[5]) * scale)


def main() -> None:
  params = Params()
  from openpilot.system.sensord.sensors.lsm6ds3_accel import LSM6DS3_Accel
  try:
    sensor = LSM6DS3_Accel(1)
    sensor.init()
  except Exception as e:
    cloudlog.warning(f"shake_calibd: no accelerometer: {e}")
    return
  det = ShakeDetector()
  checked, enabled = -1e9, True
  while True:
    now = time.monotonic()
    if now - checked > 5.0:
      checked, enabled = now, params.get_bool(SETTING)
    if enabled:
      try:
        if det.update(now, *read_accel(sensor)):
          cloudlog.event("shake_calibd: shaken, calibration reset")
          reset_calibration(params)
      except Exception as e:
        cloudlog.warning(f"shake_calibd: {e}")
        time.sleep(1.0)
    time.sleep(1.0 / RATE_HZ)


if __name__ == "__main__":
  main()
