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

Auto restore calibration (AutoRestoreCalibration): at a drive's start with no finished calibration for this car (a
reset, a wipe), it puts the car's own back by itself: its saved profile when that one's calibrated, else the newest
finished calibration in this car's drive logs (restore_calibration.py), then the usual one restart. Not after "reset
calibration" was pressed (CalibrationRelearn): then it relearns, and the flag clears once it's calibrated again.

A reset (reflash, reinstall) erases /data, so after each save every car is also packed (pack(), zlib JSON) into:
  - the CarProfiles setting, marked BACKUP: sunnylink's backup keeps it, and restoring that backup brings it back
  - /mnt/external_realdata/car_profiles.bin when the SD card is in (a reset doesn't touch the card)
With /data/car_profiles empty, the drive's start puts them back (recover(): the SD card first, else the setting) and
then this car's values go in as on any car change.
  python3 -m openpilot.selfdrive.locationd.car_profiles list
"""
import base64
import json
import shutil
import zlib
import signal
import time
from pathlib import Path

PROFILE_DIR = Path('/data/car_profiles')
ACTIVE = 'active'  # the car whose values are in params now
CAR_KEYS = ("CalibrationParams", "LiveParametersV2", "LiveTorqueParameters", "LiveDelay", "CarParamsPrevRoute")
MAX_CARS = 3
BUNDLE_PARAM = "CarProfiles"  # every car, packed: sunnylink backs it up
SD_BUNDLE = Path('/mnt/external_realdata/car_profiles.bin')  # every car, packed, on the SD card
RESTORE_NOTICE = "CalibrationRestoreNotice"  # auto restore's steps -> the screen's popup (calibration_notice.py)
RESTORED = "_restored"  # active after recover(): the values in params aren't any car's (the reset cleared them)
SAVE_S = 60.0
SETTLE_S = 5.0  # wait at most this long for "stopped and disengaged" before switching
STANDSTILL_V = 0.5  # m/s


def calibrated(blob) -> bool:
  """A saved CalibrationParams (an extrinsicsCalibration event) that's finished."""
  if not blob:
    return False
  try:
    from openpilot.cereal import log
    with log.Event.from_bytes(blob if isinstance(blob, bytes) else str(blob).encode('latin1')) as m:
      return m.extrinsicsCalibration.calStatus == log.ExtrinsicsCalibration.Status.calibrated
  except Exception:
    return False


def car_key(vin: str, fingerprint: str) -> str:
  """The car's VIN when the car gave one (17 characters, not all zeros), else its model: two of the same model without
  a VIN share a profile."""
  vin = (vin or "").strip().upper()
  if len(vin) == 17 and vin.isalnum() and set(vin) != {"0"}:
    return "vin_" + vin
  return "model_" + "".join(ch if ch.isalnum() else "_" for ch in (fingerprint or "unknown"))


def has_vin(vin: str) -> bool:
  vin = (vin or "").strip().upper()
  return len(vin) == 17 and vin.isalnum() and set(vin) != {"0"}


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
      dirs = [d for d in self.root.iterdir() if d.is_dir() and not d.name.endswith(('.new', '.old'))]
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

  def pack(self) -> bytes:
    """Every car (and which is active), as one small blob."""
    cars = {}
    for info in self.cars():
      d = self.root / info['key']
      cars[info['key']] = {'info': {k: info[k] for k in ('label', 'vin', 'model', 'driven') if k in info},
                           'files': {f.stem: base64.b64encode(f.read_bytes()).decode() for f in d.glob('*.bin')}}
    return zlib.compress(json.dumps({'v': 1, 'active': self.active(), 'cars': cars}).encode(), 9)

  def unpack(self, blob: bytes) -> int:
    """Puts back the cars from pack(). Returns how many."""
    data = json.loads(zlib.decompress(blob))
    n = 0
    for key, car in data.get('cars', {}).items():
      if not key or '/' in key or key.startswith('.'):
        continue
      d = self.root / key
      d.mkdir(parents=True, exist_ok=True)
      for name, b64 in car.get('files', {}).items():
        if name in CAR_KEYS:
          (d / f"{name}.bin").write_bytes(base64.b64decode(b64))
      (d / 'info.json').write_text(json.dumps(car.get('info', {})))
      n += 1
    return n

  def export(self, sd_path: Path = SD_BUNDLE) -> None:
    """The packed cars into the backed-up setting, and onto the SD card when it's in."""
    blob = self.pack()
    self.params.put(BUNDLE_PARAM, blob)
    try:
      if sd_path.parent.is_mount():
        tmp = sd_path.with_suffix('.tmp')
        tmp.write_bytes(blob)
        tmp.replace(sd_path)
    except OSError:
      pass

  def recover(self, sd_path: Path = SD_BUNDLE) -> str | None:
    """After a reset (no cars in /data/car_profiles): the cars back from the SD card, else from the setting (sunnylink's
    restore). Returns where from, or None (nothing to recover, or not needed)."""
    if self.cars():
      return None
    for where, read in (("sd card", lambda: sd_path.read_bytes()), ("sunnylink backup", lambda: self.params.get(BUNDLE_PARAM))):
      try:
        blob = read()
        if blob and self.unpack(blob if isinstance(blob, bytes) else str(blob).encode('latin1')):
          self._set_active(RESTORED)  # the values in params now are nobody's: the next switch puts this car's in
          return where
      except (OSError, ValueError, zlib.error):
        continue
    return None

  def newest(self) -> float:
    """When any car's values were last saved (0: none)."""
    try:
      return max((f.stat().st_mtime for f in self.root.glob('*/*.bin') if not f.parent.name.endswith(('.new', '.old'))),
                 default=0.0)
    except OSError:
      return 0.0

  def sync_sd(self, sd_path: Path = SD_BUNDLE) -> str | None:
    """The SD card, as soon as it's in (car_profiles_sd.py, parked or driving): every car copied onto it when it has
    none or an older copy; or, after a reset (no cars here), the card's back here. Returns what it did, or None."""
    try:
      if not sd_path.parent.is_mount():
        return None
      card = sd_path.stat().st_mtime if sd_path.exists() else 0.0
    except OSError:
      return None
    if not self.cars():
      return "recovered from the sd card" if card and self.recover(sd_path) else None
    if card >= self.newest():
      return None
    tmp = sd_path.with_suffix('.tmp')
    try:
      tmp.write_bytes(self.pack())
      tmp.replace(sd_path)
      return "copied to the sd card"
    except OSError:
      return None

  def resolve(self, vin: str, fingerprint: str, brand: str = "") -> str | None:
    """Which saved car this is, careful not to mistake the same car for a new one (that would clear its calibration):
      - unrecognized (dashcam mode, brand "mock"): None, it can't tell: leave the values alone and save nothing
      - a real VIN: that car
      - no VIN this start (the VIN read failed, all zeros): the saved car of the same model, the active one first;
        only a model the comma has never saved counts as a new car"""
    if brand == "mock" or not fingerprint or str(fingerprint).upper() == "MOCK":
      return None
    if has_vin(vin):
      return car_key(vin, fingerprint)
    fp = str(fingerprint)
    same = [c['key'] for c in self.cars() if c.get('model') == fp or (not c.get('model') and
            (c['key'] == car_key("", fp) or str(c.get('label', '')).startswith(car_label("", fp))))]
    active = self.active()
    if active in same:
      return active
    return same[0] if same else car_key("", fp)

  def info(self, key: str) -> dict:
    return next((c for c in self.cars() if c['key'] == key), {})

  def save(self, key: str, label: str, vin: str = "", model: str = "") -> int:
    """The current values in params into this car's profile (written beside, then swapped in). Returns how many."""
    d = self.root / key
    tmp = self.root / (key + '.new')
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    n = 0
    for k in CAR_KEYS:
      v = self.params.get(k)
      if k == "CalibrationParams" and not calibrated(v):
        # never trade this car's finished calibration for a cleared or unfinished one (a reset, a wipe): keep the
        # saved one until a new one has finished; auto restore and "restore calibration" can still put it back
        saved = d / f"{k}.bin"
        if saved.is_file() and calibrated(saved.read_bytes()):
          v = saved.read_bytes()
      if v:
        (tmp / f"{k}.bin").write_bytes(v if isinstance(v, bytes) else str(v).encode())
        n += 1
    info = {'label': label, 'vin': vin, 'driven': time.time()}  # noqa: TID251
    if model:
      info['model'] = model
    (tmp / 'info.json').write_text(json.dumps(info))
    old = self.root / (key + '.old')
    shutil.rmtree(old, ignore_errors=True)
    if d.exists():
      d.rename(old)
    tmp.rename(d)
    shutil.rmtree(old, ignore_errors=True)
    self._prune(keep=key)
    try:
      self.export()
    except Exception:
      pass  # the backup copies are extras: the save itself is done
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

  def pick_restore(self, key: str | None, logs=None):
    """What restoring car `key`'s calibration would put back: ("saved car", key) when its saved one is finished, else
    ("drive logs", Found) from this car's drive logs (restore_calibration.py), else None. Reads only."""
    if key:
      f = self.root / key / "CalibrationParams.bin"
      if f.exists() and calibrated(f.read_bytes()):
        return ("saved car", key)
    if logs is None:
      from openpilot.selfdrive.locationd.restore_calibration import find_last_calibration as logs
    found = logs(car=key)
    return ("drive logs", found) if found is not None else None

  def apply_restore(self, choice) -> str:
    """Puts pick_restore()'s choice in. Returns a short description for the screen."""
    src, what = choice
    if src == "saved car":
      self.load(what)
      info = next((c for c in self.cars() if c['key'] == what), {})
      desc = f"{info.get('label', 'this car')}: its saved calibration"
    else:
      self.params.put("CalibrationParams", what.event_bytes)
      desc = what.summary() if hasattr(what, "summary") else "from the drive logs"
    self.params.put_bool("CalibrationRelearn", False)  # put back on purpose: auto restore may act again
    return desc

  def auto_restore(self, key: str, logs=None, on_step=None) -> str | None:
    """Auto restore calibration, for car `key` at a drive's start: when it's on, not relearning after a reset, and the
    comma has no finished calibration: the car's saved one (if finished), else from this car's drive logs. Returns where
    it came from, or None (nothing to do or nothing found). on_step(state, source) is told each step for the screen:
    "looking", then "found" (with where) or "none"."""
    p = self.params
    if not p.get_bool("AutoRestoreCalibration") or p.get_bool("CalibrationRelearn") or calibrated(p.get("CalibrationParams")):
      return None
    step = on_step or (lambda *_: None)
    step("looking", "")
    choice = self.pick_restore(key, logs)
    if choice is None:
      step("none", "")
      return None
    step("found", choice[0])
    self.apply_restore(choice)
    return choice[0]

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
  profiles = Profiles(params)
  if (src := profiles.recover()) is not None:
    cloudlog.event("car_profiles: recovered after a reset", source=src, cars=len(profiles.cars()))
  model = str(CP.carFingerprint)
  key = profiles.resolve(CP.carVin, model, str(CP.brand))
  if key is None:  # dashcam mode: not sure which car, so don't switch, don't save (it'd clear or mislabel calibration)
    cloudlog.warning(f"car_profiles: car not recognized ({model}): calibration left as is this drive")
    while not stop:
      time.sleep(1)
    return
  saved = profiles.info(key)
  if has_vin(CP.carVin):
    label, vin = car_label(CP.carVin, model), CP.carVin
  else:  # no VIN this start: keep the saved car's name and VIN
    label, vin = saved.get('label') or car_label("", model), saved.get('vin', "")

  def ready() -> bool:
    """Stopped and disengaged (a restart is fine), within SETTLE_S."""
    sm = messaging.SubMaster(['carState', 'selfdriveState'])
    t_end = time.monotonic() + SETTLE_S
    while time.monotonic() < t_end and not stop:
      sm.update(100)
      if sm.seen['carState'] and abs(sm['carState'].vEgo) < STANDSTILL_V and not sm['selfdriveState'].enabled:
        return True
    return False

  if profiles.active() != key:
    if ready():
      new_car = profiles.active() is not None and not (profiles.root / key).is_dir()
      if profiles.switch(key):
        if new_car:
          params.put("CarProfileNotice", label)  # the screen says: new car, calibration reset, drive a few minutes
        cloudlog.event("car_profiles: switched", car=label, key=key, known=(profiles.root / key).is_dir())
        params.put_bool("OnroadCycleRequested", True)
        return  # the restart starts this again, with this car active
    else:
      cloudlog.warning(f"car_profiles: {label} isn't stopped and disengaged: switching next drive")
      return  # keep the other car's values unsaved under this car

  # auto restore calibration: this car has no finished calibration right now (a reset, a wipe): its own back
  if params.get_bool("AutoRestoreCalibration") and not calibrated(params.get("CalibrationParams")) and ready():
    nid = f"{time.time():.3f}"  # noqa: TID251

    def notice(state: str, source: str = "") -> None:
      """The screen's popup (calibration_notice.py): looking, backup found, restored / no backup."""
      try:
        params.put(RESTORE_NOTICE, {"id": nid, "state": state, "source": source, "label": label})
      except Exception:
        pass  # only the popup: the restore goes on

    if (src := profiles.auto_restore(key, on_step=notice)) is not None:
      notice("restored", src)
      cloudlog.event("car_profiles: calibration restored automatically", car=label, source=src)
      params.put_bool("OnroadCycleRequested", True)
      return

  next_save = time.monotonic() + SAVE_S
  while not stop:
    time.sleep(1)
    if time.monotonic() >= next_save:
      next_save = time.monotonic() + SAVE_S
      if profiles.active() != key:
        continue  # not this car's values any more: don't save them as this car's
      if params.get_bool("CalibrationRelearn") and calibrated(params.get("CalibrationParams")):
        params.put_bool("CalibrationRelearn", False)  # relearned after a reset: auto restore may act again
      try:
        profiles.save(key, label, vin, model)
      except OSError:
        cloudlog.exception("car_profiles: save failed")
  try:
    if profiles.active() == key:
      profiles.save(key, label, vin, model)  # the drive's end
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
