"""Sentry mode in the car with no blind-spot camera: the comma's own cameras keep recording after the car turns off.

Sentry Mode (BlindspotCamSentry) used to record only the USB blind-spot camera, and only with that camera's Record
switch on, so without an external camera it did nothing. Now, when the car turns off with Sentry on and no USB camera
recording, hardwared keeps the comma onroad the way it does at home (HomeOnroadActive, with CarSentryActive set): the
driving processes stay off and sentry_rec.py records the road, wide and driver cameras low-res, a file a minute, to
/data/media/0/sentry (or the SD card). It goes straight from driving to sentry, with no offroad moment in between, so
the car interface isn't restarted (and doesn't query a car that's going to sleep).

It stops, like the blind-spot camera's sentry, when the car battery stays below SENTRY_MIN_VOLTAGE for SENTRY_LOW_S or
after SENTRY_MAX_S with the car off (BlindspotSentryStopped, cleared the next time the car is on), when Sentry is
switched off, or when the car turns back on (a short offroad cycle, then a normal drive).
"""
import json
import time

STATUS_PATH = '/dev/shm/blindspot_status.json'  # blindspotd's status (uvc_grab.write_status)
STATUS_FRESH_S = 5.0
CHECK_EVERY = 1.0  # s between reads of the switches while the car is on
ACTIVE_PARAM = "CarSentryActive"

SENTRY_MIN_VOLTAGE = 12.2  # V: sentry mode stops below this for SENTRY_LOW_S. Was 11.9, just above the comma's own
                           # low-battery shutdown (11.8 V, power_monitoring.py): it ran the Accord Hybrid's 12 V battery
                           # down to 11.8 V, near empty, and a hybrid with a flat 12 V battery won't go READY. 12.2 V
                           # keeps about half the charge. A resting battery with the comma and hub on reads ~12.0 V, so
                           # sentry now runs mainly while the battery is well charged (after a drive), not for hours.
SENTRY_LOW_S = 60.0
SENTRY_RECOVER_V = 0.05  # V above the cutoff the smoothed voltage must climb before a low-battery timer resets
SENTRY_VOLTAGE_TAU = 30.0  # s: the battery reading bounces ~0.15 V with the load; the cutoff goes by this smoothed value
SENTRY_MAX_S = 12 * 3600  # sentry mode stops after this long with the car off


class VoltageFilter:
  """Smoothed car battery voltage: a single reading above the cutoff no longer restarts the low-battery timer."""
  def __init__(self, tau: float = SENTRY_VOLTAGE_TAU):
    self.tau = tau
    self.v: float | None = None
    self.t: float | None = None

  def update(self, volts: float, now: float) -> float:
    if self.v is None or self.t is None:
      self.v = volts
    else:
      a = min(1.0, max(0.0, now - self.t) / self.tau)
      self.v += a * (volts - self.v)
    self.t = now
    return self.v


def update_low_since(low_since: float | None, smooth: float, now: float) -> float | None:
  """When the smoothed voltage went below the cutoff; it has to recover by SENTRY_RECOVER_V to count as back up."""
  if smooth < SENTRY_MIN_VOLTAGE:
    return low_since if low_since is not None else now
  if low_since is not None and smooth < SENTRY_MIN_VOLTAGE + SENTRY_RECOVER_V:
    return low_since
  return None



def usb_camera_recording(status: dict | None, now: float) -> bool:
  """blindspotd has a USB camera plugged in (from its status, written every half second): sentry is its job."""
  if not status or now - float(status.get('time', 0)) > STATUS_FRESH_S or status.get('state') in ('done', 'failed'):
    return False
  if 'plugged' in status:
    return bool(status['plugged'])
  return bool(status.get('cams') or status.get('frames'))  # an older blindspotd


def read_status(path: str = STATUS_PATH) -> dict | None:
  try:
    with open(path) as f:
      return json.load(f)
  except (OSError, ValueError):
    return None


class CarSentry:
  """hardwared's side: update() each pandaStates frame says whether to stay onroad for sentry with the car off."""
  def __init__(self, read=read_status, clock=time.monotonic):
    self.read, self.clock = read, clock
    self.ready = False  # with the car on: would sentry take over when it turns off
    self.active = False
    self.next_check = 0.0
    self.off_since: float | None = None
    self.low_since: float | None = None
    self.volts = VoltageFilter()
    self.stop_why: str | None = None

  def update(self, params, ignition: bool, volts: float | None, now: float) -> bool:
    if ignition:
      self.active, self.off_since, self.low_since, self.stop_why = False, None, None, None
      self.volts = VoltageFilter()
      if now >= self.next_check:
        self.next_check = now + CHECK_EVERY
        usb_cam = params.get_bool("BlindspotCam") and usb_camera_recording(self.read(), self.clock())
        self.ready = (params.get_bool("BlindspotCamSentry") and not params.get_bool("BlindspotSentryStopped") and
                      not usb_cam)
      return False

    if not self.active:
      if not self.ready:
        return False  # only right as the car turns off: no restart of the car interface on a sleeping car
      self.ready, self.active, self.off_since = False, True, now
      self.next_check = now

    if volts is not None:
      self.low_since = update_low_since(self.low_since, self.volts.update(volts, now), now)
    if self.low_since is not None and now - self.low_since >= SENTRY_LOW_S:
      self.stop_why = f"car battery below {SENTRY_MIN_VOLTAGE:.1f} V"
    elif now - self.off_since >= SENTRY_MAX_S:
      self.stop_why = f"{SENTRY_MAX_S / 3600:.0f} hours with the car off"
    elif now >= self.next_check:
      self.next_check = now + CHECK_EVERY
      if not params.get_bool("BlindspotCamSentry"):
        self.stop_why = "switched off"
      elif params.get_bool("BlindspotSentryStopped"):
        self.stop_why = "stopped by the blind-spot camera's recorder"
    if self.stop_why:
      self.active = False
      if self.stop_why != "switched off":
        params.put_bool("BlindspotSentryStopped", True)  # cleared the next time the car is on
    return self.active
