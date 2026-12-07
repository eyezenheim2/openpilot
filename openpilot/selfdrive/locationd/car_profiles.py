#!/usr/bin/env python3
"""Car profiles: one comma in up to 3 cars, each keeps its own calibration and learned steering values.

The comma sits at a different angle in each car's mount, so a calibration learned in one car is wrong in another.
openpilot itself keeps only one: move the comma to another car and it has to relearn by driving (and paramsd /
torqued / lagd throw their learned values away when the model changes).

This saves them per car and switches them when the car changes:
  - each drive, as soon as the car is known (CarParams: its VIN, else its model), the current values are saved every
    SAVE_S under that car (CAR_KEYS: calibration, learned steer ratio / stiffness / offset, torque, steering delay, and
    the CarParams they were learned with)
  - at the start of a drive in a different car than last time: the comma's current values are left with the car they
    came from, and this car's own are put in (or, for a car it hasn't seen, none: it learns fresh rather than using
    another car's), then openpilot restarts its driving processes once (a few seconds, stopped and disengaged only) so
    they start from them
  - up to MAX_CARS cars, the one driven least recently dropped for a new one

/data/car_profiles/<car>/<param>.bin + info.json (name, VIN, when). Off at home (HomeOnroadActive): no car there.
  python3 -m openpilot.selfdrive.locationd.car_profiles list
"""
import json
import shutil
import signal
import time
from pathlib import Path

PROFILE_DIR = Path('/data/car_profiles')
ACTIVE = 'active'  # the car whose values are in params now
CAR_KEYS = ("CalibrationParams", "LiveParametersV2", "LiveTorqueParameters", "LiveDelay", "CarParamsPrevRoute")
MAX_CARS = 3
SAVE_S = 60.0
SETTLE_S = 5.0  # wait at most this long for "stopped and disengaged" before switching
STANDSTILL_V = 0.5  # m/s


def car_key(vin: str, fingerprint: str) -> str:
  """The car's VIN when the car gave one (17 characters, not all zeros), else its model: two of the same model without
  a VIN share a profile."""
  vin = (vin or "").strip().upper()
  if len(vin) == 17 and vin.isalnum() and set(vin) != {"0"}:
    return "vin_" + vin
  return "model_" + "".join(ch if ch.isalnum() else "_" for ch in (fingerprint or "unknown"))


def car_label(vin: str, fingerprint: str) -> str:
  vin = (vin or "").strip().upper()
  tail = f" …{vin[-6:]}" if len(vin) == 17 and set(vin) != {"0"} else ""
  return (fingerprint or "unknown car").replace("_", " ").title() + tail


class Profiles:
  def __init__(self, params, root: Path = PROFILE_DIR):
    self.params, self.root = params, root

  def active(self) -> str | None:
    try:
      return (self.root / ACTIVE).read_text().strip() or None
    except OSError:
      return None

  def _set_active(self, key: str) -> None:
    self.root.mkdir(parents=True, exist_ok=True)
    tmp = self.root / (ACTIVE + '.tmp')
    tmp.write_text(key)
    tmp.replace(self.root / ACTIVE)

  def cars(self) -> list[dict]:
    """Saved cars, most recently driven first."""
    out = []
    try:
      dirs = [d for d in self.root.iterdir() if d.is_dir()]
    except OSError:
      return out
    for d in dirs:
      try:
        info = json.loads((d / 'info.json').read_text())
      except (OSError, ValueError):
        info = {}
      info.setdefault('label', d.name)
      info['key'] = d.name
      info['has'] = sorted(p.stem for p in d.glob('*.bin'))
      out.append(info)
    return sorted(out, key=lambda i: i.get('driven', 0), reverse=True)

  def save(self, key: str, label: str, vin: str = "") -> int:
    """The current values in params into this car's profile (written beside, then swapped in). Returns how many."""
    d = self.root / key
    tmp = self.root / (key + '.new')
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    n = 0
    for k in CAR_KEYS:
      v = self.params.get(k)
      if v:
        (tmp / f"{k}.bin").write_bytes(v if isinstance(v, bytes) else str(v).encode())
        n += 1
    (tmp / 'info.json').write_text(json.dumps({'label': label, 'vin': vin, 'driven': time.time()}))  # noqa: TID251
    old = self.root / (key + '.old')
    shutil.rmtree(old, ignore_errors=True)
    if d.exists():
      d.rename(old)
    tmp.rename(d)
    shutil.rmtree(old, ignore_errors=True)
    self._prune(keep=key)
    return n

  def load(self, key: str) -> int:
    """This car's saved values into params (any it doesn't have removed). Returns how many were put in."""
    d = self.root / key
    n = 0
    for k in CAR_KEYS:
      f = d / f"{k}.bin"
      if f.exists():
        self.params.put(k, f.read_bytes())
        n += 1
      else:
        self.params.remove(k)
    return n

  def switch(self, key: str) -> bool:
    """At the start of a drive in car `key`: put its values in if it isn't the car they're from. True if they changed
    (openpilot's driving processes then need a restart to use them)."""
    current = self.active()
    if current == key:
      return False
    if current is None:  # the first drive with car profiles: the values in params now are this car's (keep them)
      self._set_active(key)
      return False
    known = (self.root / key).is_dir()
    if known:
      self.load(key)
    else:
      for k in CAR_KEYS:  # a new car: learn it fresh, not with another car's calibration
        self.params.remove(k)
    self._set_active(key)
    return True

  def _prune(self, keep: str) -> None:
    cars = self.cars()
    for info in cars[MAX_CARS:]:
      if info['key'] != keep:
        shutil.rmtree(self.root / info['key'], ignore_errors=True)


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from opendbc.car.structs import car
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog

  stop = []
  signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
  signal.signal(signal.SIGINT, lambda *_: stop.append(1))  # the manager stops it with SIGINT: still save at the end
  params = Params()
  if params.get_bool("HomeOnroadActive"):
    while not stop:  # no car at home
      time.sleep(1)
    return
  CP = messaging.log_from_bytes(params.get("CarParams", block=True), car.CarParams)
  if CP.notCar:
    return
  key, label, vin = car_key(CP.carVin, CP.carFingerprint), car_label(CP.carVin, CP.carFingerprint), CP.carVin
  profiles = Profiles(params)

  if profiles.active() != key:
    sm = messaging.SubMaster(['carState', 'selfdriveState'])
    t_end = time.monotonic() + SETTLE_S
    ready = False
    while time.monotonic() < t_end and not stop:
      sm.update(100)
      if sm.seen['carState'] and abs(sm['carState'].vEgo) < STANDSTILL_V and not sm['selfdriveState'].enabled:
        ready = True
        break
    if ready:
      if profiles.switch(key):
        cloudlog.event("car_profiles: switched", car=label, key=key, known=(profiles.root / key).is_dir())
        params.put_bool("OnroadCycleRequested", True)
        return  # the restart starts this again, with this car active
    else:
      cloudlog.warning(f"car_profiles: {label} isn't stopped and disengaged: switching next drive")
      return  # keep the other car's values unsaved under this car

  next_save = time.monotonic() + SAVE_S
  while not stop:
    time.sleep(1)
    if time.monotonic() >= next_save:
      next_save = time.monotonic() + SAVE_S
      try:
        profiles.save(key, label, vin)
      except OSError:
        cloudlog.exception("car_profiles: save failed")
  try:
    profiles.save(key, label, vin)  # the drive's end
  except OSError:
    pass


def list_cars() -> None:
  from openpilot.common.params import Params
  p = Profiles(Params())
  active = p.active()
  cars = p.cars()
  if not cars:
    print("no cars saved yet (one is saved a minute into each drive)")
  for i in cars:
    when = time.strftime('%b %-d %-I:%M %p', time.localtime(i.get('driven', 0)))
    print(f"{'*' if i['key'] == active else ' '} {i['label']:40s} last driven {when}   saved: {', '.join(i['has']) or 'nothing'}")


if __name__ == "__main__":
  import sys
  list_cars() if sys.argv[1:2] == ["list"] else main()
