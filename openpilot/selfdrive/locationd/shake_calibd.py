#!/usr/bin/env python3
"""Shake to reset calibration: while the car is off, shaking the comma by hand resets its calibration, like Settings
-> Device -> reset calibration, and shows a message on the home screen.

Out of the car (on a wall socket: no harness), the slightest movement, like picking it up, first shows a hint to
shake it; a shake then replaces it with the reset message. The hint goes after HINT_S without movement.

Bookmarks first: with bookmarked drives whose full logs aren't up yet (system/loggerd/bookmarks.py), out of the car
the hint is "Shake to send bookmarks" instead, and the first shake asks the uploader to send them (not a calibration
reset). From then on shakes reset calibration again; "Sending bookmarks" stays up until they're all sent.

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
MOVE_G = 0.12  # g from the slow average: picked up (resting: noise, a fan, a bump of the table stay under it) ...
MOVE_N = 4  # ... in this many readings ...
MOVE_WINDOW_S = 0.5  # ... within this long
SETTLE_S = 3.0  # s after starting before anything counts (the sensor and the slow average settle)
HINT_S = 120.0  # s the hint stays after the last movement
OUT_OF_CAR_S = 5.0  # s without a panda's state, or with no harness connected: on a wall socket
RATE_HZ = 50.0
ALERT = "Offroad_CalibrationReset"
HINT = "Offroad_ShakeToRecalibrate"
HINT_BOOKMARKS = "Offroad_ShakeToSendBookmarks"
SENDING = "Offroad_BookmarksSending"
BOOKMARKS_EVERY_S = 5.0  # how often the bookmarks waiting are counted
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
    self.dev = 0.0  # g from the slow average, the last reading
    self._t0: float | None = None
    self._moves: deque[float] = deque()
    self.moved = False  # picked up: MOVE_N readings of MOVE_G within MOVE_WINDOW_S

  def update(self, t: float, ax: float, ay: float, az: float) -> bool:
    """One reading (m/s^2) at time t (s): True when it completes a shake."""
    a = (ax, ay, az)
    if not 0.5 * G < math.sqrt(ax * ax + ay * ay + az * az) < 3.0 * G:
      return False  # not a real reading (the sensor not ready: zeros)
    if self._t0 is None:
      self._t0 = t
    if self._lp is None or self._t is None:
      self._lp = list(a)
    else:
      k = min(1.0, max(0.0, t - self._t) / LP_S)
      self._lp = [lp + (v - lp) * k for lp, v in zip(self._lp, a, strict=True)]
    self._t = t
    dev = self.dev = math.sqrt(sum((v - lp) ** 2 for v, lp in zip(a, self._lp, strict=True))) / G
    if t - self._t0 < SETTLE_S:
      return False
    if dev >= MOVE_G:
      self._moves.append(t)
    while self._moves and t - self._moves[0] > MOVE_WINDOW_S:
      self._moves.popleft()
    self.moved = len(self._moves) >= MOVE_N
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


def _alert(key: str, show: bool, extra: str | None = None) -> None:
  from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
  set_offroad_alert(key, show, extra)


def reset_calibration(params: Params) -> None:
  for k in RESET_PARAMS:
    params.remove(k)
  params.put_bool("OnroadCycleRequested", True)
  _alert(HINT, False)
  _alert(ALERT, True)


class Hint:
  """The out-of-the-car hint: shown on movement, gone HINT_S after the last one, or when it's back in the car. key: which
  hint (to recalibrate, or to send bookmarks with extra = how many)."""
  def __init__(self, show=_alert):
    self._show = show
    self.shown = False
    self.key: str | None = None
    self._extra: str | None = None
    self._last_move = -1e9

  def update(self, t: float, moved: bool, out_of_car: bool, just_reset: bool, key: str = HINT,
             extra: str | None = None) -> None:
    if moved:
      self._last_move = t
    want = out_of_car and not just_reset and t - self._last_move < HINT_S
    if self.shown and (not want or key != self.key):
      self._show(self.key, False)
      self.shown = False
    if want and (not self.shown or extra != self._extra):
      self._show(key, True, extra) if extra is not None else self._show(key, True)
      self.shown, self.key, self._extra = True, key, extra

  def hide(self) -> None:
    if self.shown:
      self._show(self.key, False)
    self.shown = False


class Bookmarks:
  """Bookmarks waiting to go up, and the shake that sends them (see the top)."""
  def __init__(self, params, pending=None, show=_alert):
    from openpilot.system.loggerd import bookmarks
    self._bm = bookmarks
    self._params = params
    self._pending = pending or bookmarks.pending
    self._show = show
    self.waiting: list[str] = []
    self.sending = False
    self._shown_sending: str | None = None
    self._checked = -1e9

  def update(self, t: float) -> None:
    if t - self._checked < BOOKMARKS_EVERY_S:
      return
    self._checked = t
    self.waiting = self._pending()
    self.sending = self._params.get_bool(self._bm.SEND_PARAM)
    if self.sending and not self.waiting:  # all up: back to calibration
      self._params.put_bool(self._bm.SEND_PARAM, False)
      self.sending = False
    left = str(len(self.waiting)) if self.sending else None
    if left != self._shown_sending:
      self._show(SENDING, left is not None, left) if left is not None else self._show(SENDING, False)
      self._shown_sending = left

  @property
  def to_send(self) -> bool:
    """A shake now would send them (they're waiting and not asked for yet)."""
    return bool(self.waiting) and not self.sending

  def send(self, t: float) -> None:
    self._params.put_bool(self._bm.SEND_PARAM, True)
    self._checked = -1e9
    self.update(t)


def out_of_car(sm, now: float, last_panda: list[float]) -> bool:
  """On a wall socket: no panda's state for OUT_OF_CAR_S, or none of them has a harness connected."""
  if sm.updated['pandaStates'] and len(sm['pandaStates']):
    last_panda[0] = now
    return all(str(ps.harnessStatus) == 'notConnected' for ps in sm['pandaStates'])
  return now - last_panda[0] > OUT_OF_CAR_S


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
  import openpilot.cereal.messaging as messaging
  sm = messaging.SubMaster(['pandaStates'])
  det, hint, marks = ShakeDetector(), Hint(), Bookmarks(params)
  checked, enabled, outside = -1e9, True, False
  last_panda, last_reset = [time.monotonic()], -1e9
  while True:
    now = time.monotonic()
    if now - checked > 5.0:
      checked, enabled = now, params.get_bool(SETTING)
    try:
      sm.update(0)
      outside = out_of_car(sm, now, last_panda)
      marks.update(now)
      if enabled:
        if det.update(now, *read_accel(sensor)):
          if outside and marks.to_send:  # bookmarks first: this shake sends them
            cloudlog.event("shake_calibd: shaken, sending bookmarks", n=len(marks.waiting))
            hint.hide()
            marks.send(now)
          else:
            cloudlog.event("shake_calibd: shaken, calibration reset")
            hint.hide()
            reset_calibration(params)
          last_reset = now
        bm = outside and marks.to_send
        hint.update(now, det.moved, outside, now - last_reset < COOLDOWN_S, HINT_BOOKMARKS if bm else HINT,
                    str(len(marks.waiting)) if bm else None)
      elif hint.shown:
        hint.hide()
    except Exception as e:
      cloudlog.warning(f"shake_calibd: {e}")
      time.sleep(1.0)
    time.sleep(1.0 / RATE_HZ)


if __name__ == "__main__":
  main()
