"""Sentry in the car with no USB camera: the comma's cameras take over right as the car turns off (car_sentry.py)."""
from openpilot.selfdrive.dashcam import car_sentry as cs


class FakeParams:
  def __init__(self, **v):
    self.v = {"BlindspotCamSentry": True, **v}

  def get_bool(self, k):
    return bool(self.v.get(k, False))

  def put_bool(self, k, val):
    self.v[k] = val


def drive_then_park(p, status=None, volts=12.6, off_s=10.0, dt=0.5):
  """Car on for 5 s, then off for off_s: what update() said each step with the car off."""
  s = cs.CarSentry(read=lambda: status, clock=lambda: 0.0)
  t, out = 0.0, []
  while t < 5.0:
    assert not s.update(p, True, 14.0, t)
    t += dt
  end = t + off_s
  while t < end:
    out.append(s.update(p, False, volts, t))
    t += dt
  return s, out


def test_no_usb_camera_the_comma_records_after_the_car_turns_off():
  s, out = drive_then_park(FakeParams())
  assert all(out)  # from the very first moment off: no offroad gap
  _, out = drive_then_park(FakeParams(BlindspotCamSentry=False))
  assert not any(out)


def test_a_usb_camera_does_it_instead():
  plugged = {'state': 'recording', 'time': 0.0, 'frames': 900, 'plugged': 1}
  _, out = drive_then_park(FakeParams(BlindspotCam=True), status=plugged)
  assert not any(out)
  none = dict(plugged, frames=0, plugged=0, state='reconnecting')
  _, out = drive_then_park(FakeParams(BlindspotCam=True), status=none)
  assert all(out)  # the recorder runs but nothing's plugged in
  _, out = drive_then_park(FakeParams(BlindspotCam=False), status=plugged)
  assert all(out)  # its switch is off: the camera isn't recording


def test_usb_status():
  assert not cs.usb_camera_recording(None, 10.0)
  assert cs.usb_camera_recording({'time': 9.0, 'plugged': 2}, 10.0)
  assert not cs.usb_camera_recording({'time': 1.0, 'plugged': 2}, 10.0)  # stale: the recorder isn't running
  assert not cs.usb_camera_recording({'time': 9.0, 'plugged': 1, 'state': 'done'}, 10.0)
  assert cs.usb_camera_recording({'time': 9.0, 'frames': 5}, 10.0)  # an older recorder


def test_stops_on_a_low_battery_and_stays_off_until_the_car_is_on():
  p = FakeParams()
  s, out = drive_then_park(p, volts=11.9, off_s=200.0)
  assert out[0] and not out[-1]
  assert p.v.get("BlindspotSentryStopped") and "battery" in s.stop_why
  assert not s.update(p, False, 12.8, 300.0)  # battery back up: still off
  p.v["BlindspotSentryStopped"] = False  # the next drive clears it (CLEAR_ON_ONROAD_TRANSITION)
  s.update(p, True, 14.0, 400.0)
  assert s.update(p, False, 12.6, 405.0)


def test_twelve_hours_and_switching_it_off():
  p = FakeParams()
  s, _ = drive_then_park(p)
  assert s.update(p, False, 12.6, 5.0 + cs.SENTRY_MAX_S - 10)
  assert not s.update(p, False, 12.6, 5.0 + cs.SENTRY_MAX_S + 1)
  p2 = FakeParams()
  s2, _ = drive_then_park(p2)
  p2.v["BlindspotCamSentry"] = False
  assert not s2.update(p2, False, 12.6, 100.0)
  assert not p2.v.get("BlindspotSentryStopped")  # switched off by hand: nothing to clear later
