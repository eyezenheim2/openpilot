"""Fingerprint update: automatic, no setting.

A dealer software update (or a replaced module) gives an ECU firmware openpilot's tables don't have. The car then
doesn't fingerprint and openpilot drops to dashcam mode ("Car Unrecognized"). This fixes that by itself, at the
drive's start, before dashcam mode ever takes hold:

  - every drive in a recognized car remembers that car's VIN and model (KnownCarPlatforms)
  - card comes up unrecognized (mock), but the VIN is one the comma already knows: the screen shows
    "updating fingerprint", the firmware the car just reported is added to that model's tables (only the ECUs that
    model has, only versions it doesn't have yet), and if the car now matches that model, and only that model, card
    starts as that car. The screen and the narrator say "Car recognized."
  - the added firmware is kept (LearnedFingerprints) and put into the tables at every start, so next drive the car
    is recognized straight away

A car it has never seen, or one without a readable VIN, stays in dashcam mode: it never guesses a model.

It gives the car time: a module that didn't answer at startup (the car started quickly, a module still waking up)
is the usual reason a match fails, so while one of the model's essential modules is missing it asks the car again,
waiting longer each time (FW_TIMEOUTS, WAIT_S apart), up to UPDATE_BUDGET_S. An unreadable VIN gets the same: asked
again with longer waits, when the comma knows any car at all. The popup counts the tries.
Both settings are backed up by sunnylink, so a reset keeps them.

FingerprintUpdate (the screen's popup and the narrator): {"id", "state": "updating" | "recognized" | "failed",
"label", "time", "attempt", "attempts"}.
"""
import time
from types import SimpleNamespace

KNOWN_PARAM = "KnownCarPlatforms"  # {VIN: platform}
LEARNED_PARAM = "LearnedFingerprints"  # {platform: [[ecu, address, subAddress or None, version hex, VIN], ...]}
NOTICE_PARAM = "FingerprintUpdate"
MAX_KNOWN = 10
MAX_LEARNED_PER_PLATFORM = 40
FW_TIMEOUTS = (0.3, 0.6, 1.0, 1.5)  # s each module gets to answer, on each ask after the first
VIN_TIMEOUTS = (0.5, 1.0)
WAIT_S = 1.0  # s between asks: a module still waking up gets a moment
UPDATE_BUDGET_S = 20.0  # s the whole update may take before it gives up (the drive's start waits on it)


def good_vin(vin: str | None) -> bool:
  from opendbc.car.vin import VIN_UNKNOWN, is_valid_vin
  return bool(vin) and vin != VIN_UNKNOWN and is_valid_vin(vin)


def label(platform: str) -> str:
  """HONDA_ACCORD_11G -> "Honda Accord 11G"."""
  return (platform or "this car").replace("_", " ").title()


def _sub(fw) -> int | None:
  return fw.subAddress if fw.subAddress != 0 else None


def _table_key(table: dict, address: int, sub: int | None):
  """The model's FW_VERSIONS key (ecu, address, subAddress) for this address, None when the model has no such ECU."""
  return next((k for k in table if k[1] == address and k[2] == sub), None)


def known_platform(params, vin: str) -> str | None:
  """The model this car was recognized as before: KnownCarPlatforms, else the last drive's CarParams if it's this car."""
  if not good_vin(vin):
    return None
  known = params.get(KNOWN_PARAM) or {}
  if isinstance(known, dict) and known.get(vin):
    return known[vin]
  raw = params.get("CarParamsPersistent")
  if raw:
    try:
      from opendbc.car.structs import car
      with car.CarParams.from_bytes(raw) as cp:
        if cp.carVin == vin and cp.brand != "mock" and cp.carFingerprint:
          return str(cp.carFingerprint)
    except Exception:
      pass
  return None


def _ecu_name(ecu) -> str:
  """'fwdCamera' for a CarFw's ecu (capnp enum) or a table key's (int)."""
  if isinstance(ecu, int):
    from opendbc.car.fw_query_definitions import ECU_NAME
    return ECU_NAME.get(ecu, str(ecu))
  return str(ecu)


# ---- demo: film it without a dealer visit ----
# One shot, set over SSH; the next car start acts as if the known car's front camera had firmware openpilot has never
# seen: the real update runs (popups, chimes, the narrator), the car is recognized, nothing is saved.
#   "1": straight through   "retry": the camera's first answer is dropped too, so it shows "asking the car again"
# Stored as "<mode>@<unix time it was armed>". It counts only for a car start within DEMO_WINDOW_S of arming: the comma
# loses power with the car, so "restart the car" is a reboot too; any later restart finds it stale and it's off.
DEMO_PARAM = "FingerprintUpdateDemo"
DEMO_ECU = "fwdCamera"
DEMO_WINDOW_S = 600.0


def _wall_now() -> float:
  from datetime import UTC, datetime
  return datetime.now(UTC).timestamp()


def demo_value(mode: str, now: float | None = None) -> str:
  """What to store to arm the demo now."""
  return f"{mode}@{int(_wall_now() if now is None else now)}"


def demo_mode(value, now: float | None = None) -> str | None:
  """The mode when the stored value is armed and fresh; None when it's stale, from the future, or has no time."""
  if not value:
    return None
  value = value.decode() if isinstance(value, bytes) else str(value)
  mode, _, armed = value.strip().partition("@")
  try:
    age = (_wall_now() if now is None else now) - float(armed)
  except ValueError:
    return None
  return mode.strip().lower() or None if 0 <= age <= DEMO_WINDOW_S else None


class Demo:
  def __init__(self, mode: str, hidden: list):
    self.mode, self._hidden = mode, hidden

  @property
  def hide_answers(self) -> tuple:
    return (DEMO_ECU,) if self.mode == "retry" else ()

  def restore(self) -> None:
    """The tables as they were (the car's own version, learned again during the demo, is already in them)."""
    for lst, saved in self._hidden:
      lst[:] = saved + [v for v in lst if v not in saved]
    self._hidden = []


def demo_start(params) -> "Demo | None":
  """Read and clear FingerprintUpdateDemo; hide the front camera's known versions for the cars the comma knows."""
  value = params.get(DEMO_PARAM)
  if not value:
    return None
  params.remove(DEMO_PARAM)  # one shot, even if something below fails; a stale one is just cleared
  mode = demo_mode(value)
  if mode is None:
    return None
  from opendbc.car.fingerprints import FW_VERSIONS
  known = params.get(KNOWN_PARAM) or {}
  platforms = set(known.values()) if isinstance(known, dict) else set()
  raw = params.get("CarParamsPersistent")
  if raw:
    try:
      from opendbc.car.structs import car
      with car.CarParams.from_bytes(raw) as cp:
        if cp.brand != "mock":
          platforms.add(str(cp.carFingerprint))
    except Exception:
      pass
  hidden = []
  for platform in platforms:
    for key, lst in (FW_VERSIONS.get(platform) or {}).items():
      if _ecu_name(key[0]) == DEMO_ECU:
        hidden.append((lst, list(lst)))
        lst.clear()
  return Demo(mode, hidden) if hidden else None


def knows_any_car(params) -> bool:
  known = params.get(KNOWN_PARAM)
  if isinstance(known, dict) and known:
    return True
  raw = params.get("CarParamsPersistent")
  if raw:
    try:
      from opendbc.car.structs import car
      with car.CarParams.from_bytes(raw) as cp:
        return cp.brand != "mock" and good_vin(cp.carVin)
    except Exception:
      pass
  return False


def missing_essential(car_fw, platform: str, fw_versions: dict, brand: str) -> list[str]:
  """The model's essential modules that didn't answer (asking again may help); empty when they all did."""
  from opendbc.car.fw_query_definitions import ECU_NAME, ESSENTIAL_ECUS
  from opendbc.car.fw_versions import FW_QUERY_CONFIGS
  config = FW_QUERY_CONFIGS[brand]
  answered = {(fw.address, _sub(fw)) for fw in car_fw if fw.brand == brand and not fw.logging}
  out = []
  for ecu, address, sub in (fw_versions.get(platform) or {}):
    if ecu in ESSENTIAL_ECUS and platform not in config.non_essential_ecus.get(ecu, []) and (address, sub) not in answered:
      out.append(ECU_NAME.get(ecu, str(ecu)))
  return out


def merge(car_fw: list, more: list) -> list:
  """car_fw plus the answers in more it doesn't have yet (same module, same version)."""
  have = {(f.brand, f.address, _sub(f), bytes(f.fwVersion)) for f in car_fw}
  out = list(car_fw)
  for f in more:
    k = (f.brand, f.address, _sub(f), bytes(f.fwVersion))
    if k not in have:
      have.add(k)
      out.append(f)
  return out


def remember(params, CP) -> None:
  """A recognized car: keep its VIN -> model (the newest first, up to MAX_KNOWN)."""
  if CP.brand == "mock" or not good_vin(CP.carVin):
    return
  known = params.get(KNOWN_PARAM) or {}
  if not isinstance(known, dict):
    known = {}
  platform = str(CP.carFingerprint)
  if known.get(CP.carVin) == platform and next(iter(known), None) == CP.carVin:
    return
  known.pop(CP.carVin, None)
  known = {CP.carVin: platform, **dict(list(known.items())[:MAX_KNOWN - 1])}
  params.put(KNOWN_PARAM, known)


def new_entries(car_fw, platform: str, vin: str, fw_versions: dict, brand: str) -> list[list]:
  """The firmware this car reported that the model's table doesn't have, for ECUs the model has (its brand's
  answers only, no logging-only ECUs)."""
  table = fw_versions.get(platform) or {}
  out, seen = [], set()
  for fw in car_fw:
    if fw.brand != brand or fw.logging:
      continue
    key = _table_key(table, fw.address, _sub(fw))
    version = bytes(fw.fwVersion)
    if key is None or version in table[key] or (key, version) in seen:
      continue
    seen.add((key, version))
    out.append([str(fw.ecu), int(fw.address), _sub(fw), version.hex(), vin])
  return out


def apply(learned: dict, fw_versions: dict) -> list[tuple[list, bytes]]:
  """Put learned firmware into the tables (in place: opendbc's fingerprint and fw_versions tables share these lists).
  Returns what was added, so it can be taken back out."""
  added = []
  for platform, entries in (learned or {}).items():
    table = fw_versions.get(platform)
    if not table:
      continue
    for entry in entries:
      try:
        _ecu, address, sub, version_hex = entry[:4]
        key = _table_key(table, int(address), None if sub is None else int(sub))
        version = bytes.fromhex(version_hex)
      except (ValueError, TypeError):
        continue
      if key is not None and version not in table[key]:
        table[key].append(version)
        added.append((table[key], version))
  return added


def undo(added: list[tuple[list, bytes]]) -> None:
  for lst, version in added:
    if version in lst:
      lst.remove(version)


def load_learned(params) -> int:
  """At card's start: the firmware learned on earlier drives into the tables."""
  from opendbc.car.fingerprints import FW_VERSIONS
  learned = params.get(LEARNED_PARAM)
  return len(apply(learned if isinstance(learned, dict) else {}, FW_VERSIONS))


def _notice(params, nid: str, state: str, name: str, attempt: int = 1, attempts: int = 1) -> None:
  params.put(NOTICE_PARAM, {"id": nid, "state": state, "label": name, "time": time.monotonic(),
                            "attempt": attempt, "attempts": attempts})


def try_update(params, CI, refingerprint, ask=None, sleep=time.sleep, clock=time.monotonic, save: bool = True,
               hide_answers: tuple = ()) -> object | None:
  """card came up unrecognized: learn this car's new firmware if it's a car the comma knows. refingerprint(cached)
  runs get_car again on the firmware already read (no new query). ask (optional) asks the car again:
  ask.vin(timeout) -> VIN, ask.fw(brand, timeout) -> firmware list. Returns the new CarInterface, else None.
  The demo: save=False keeps nothing; hide_answers drops those modules' first answers (so it asks again)."""
  from opendbc.car.fingerprints import FW_VERSIONS
  from opendbc.car.fw_versions import MODEL_TO_BRAND, match_fw_to_car
  from openpilot.common.swaglog import cloudlog

  start = clock()
  CP = CI.CP
  vin = CP.carVin
  if not good_vin(vin) and ask is not None and knows_any_car(params):
    for timeout in VIN_TIMEOUTS:  # the VIN didn't come back: ask again, longer
      sleep(WAIT_S)
      try:
        vin = ask.vin(timeout)
      except Exception:
        cloudlog.exception("fingerprint update: VIN ask failed")
      if good_vin(vin):
        cloudlog.event("fingerprint update: VIN read on a second ask")
        break
  platform = known_platform(params, vin)
  if platform is None or platform not in FW_VERSIONS or platform not in MODEL_TO_BRAND:
    return None
  brand = MODEL_TO_BRAND[platform]
  car_fw = [f for f in CP.carFw if _ecu_name(f.ecu) not in hide_answers]
  nid, name = f"{time.monotonic_ns()}", label(platform)
  attempts = 1 + (len(FW_TIMEOUTS) if ask is not None else 0)
  _notice(params, nid, "updating", name, 1, attempts)
  cloudlog.event("fingerprint update: car unrecognized, known VIN", platform=platform)

  attempt, entries, added = 1, [], []
  while True:
    entries = new_entries(car_fw, platform, vin, FW_VERSIONS, brand)
    added = apply({platform: entries}, FW_VERSIONS)
    _exact, candidates = match_fw_to_car(car_fw, vin, log=False)
    if candidates == {platform}:
      break
    undo(added)
    missing = missing_essential(car_fw, platform, FW_VERSIONS, brand)
    cloudlog.event("fingerprint update: no match yet", platform=platform, attempt=attempt, missing=missing,
                   candidates=sorted(candidates), new=len(entries))
    # asking again only helps when a module didn't answer, and only while there's time left
    if ask is None or not missing or attempt >= attempts or clock() - start + WAIT_S > UPDATE_BUDGET_S:
      _notice(params, nid, "failed", name, attempt, attempts)
      return None
    attempt += 1
    _notice(params, nid, "updating", name, attempt, attempts)
    sleep(WAIT_S)
    try:
      car_fw = merge(car_fw, ask.fw(brand, FW_TIMEOUTS[attempt - 2]))
    except Exception:
      cloudlog.exception("fingerprint update: firmware ask failed")

  try:
    new_CI = refingerprint(SimpleNamespace(brand=brand, carFw=car_fw, carVin=vin))
  except Exception:
    cloudlog.exception("fingerprint update: refingerprint failed")
    new_CI = None
  if new_CI is None or new_CI.CP.carFingerprint != platform:
    undo(added)
    _notice(params, nid, "failed", name, attempt, attempts)
    return None

  if entries and save:
    learned = params.get(LEARNED_PARAM) or {}
    if not isinstance(learned, dict):
      learned = {}
    old = learned.get(platform, [])
    have = {(e[1], e[2], e[3]) for e in old}
    learned[platform] = (old + [e for e in entries if (e[1], e[2], e[3]) not in have])[-MAX_LEARNED_PER_PLATFORM:]
    params.put(LEARNED_PARAM, learned)
  _notice(params, nid, "recognized", name, attempt, attempts)
  cloudlog.event("fingerprint update: recognized", platform=platform, attempt=attempt, new=[e[:4] for e in entries])
  return new_CI
