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
Both settings are backed up by sunnylink, so a reset keeps them.

FingerprintUpdate (the screen's popup and the narrator): {"id", "state": "updating" | "recognized" | "failed",
"label", "time"}.
"""
import time
from types import SimpleNamespace

KNOWN_PARAM = "KnownCarPlatforms"  # {VIN: platform}
LEARNED_PARAM = "LearnedFingerprints"  # {platform: [[ecu, address, subAddress or None, version hex, VIN], ...]}
NOTICE_PARAM = "FingerprintUpdate"
MAX_KNOWN = 10
MAX_LEARNED_PER_PLATFORM = 40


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


def _notice(params, nid: str, state: str, name: str) -> None:
  params.put(NOTICE_PARAM, {"id": nid, "state": state, "label": name, "time": time.monotonic()})


def try_update(params, CI, refingerprint) -> object | None:
  """card came up unrecognized: learn this car's new firmware if it's a car the comma knows. refingerprint(cached)
  runs get_car again on the firmware already read (no new query). Returns the new CarInterface, else None."""
  from opendbc.car.fingerprints import FW_VERSIONS
  from opendbc.car.fw_versions import MODEL_TO_BRAND, match_fw_to_car
  from openpilot.common.swaglog import cloudlog

  CP = CI.CP
  vin = CP.carVin
  platform = known_platform(params, vin)
  if platform is None or platform not in FW_VERSIONS or platform not in MODEL_TO_BRAND:
    return None
  brand = MODEL_TO_BRAND[platform]
  car_fw = list(CP.carFw)
  nid, name = f"{time.monotonic_ns()}", label(platform)
  _notice(params, nid, "updating", name)
  cloudlog.event("fingerprint update: car unrecognized, known VIN", platform=platform)

  entries = new_entries(car_fw, platform, vin, FW_VERSIONS, brand)
  added = apply({platform: entries}, FW_VERSIONS)
  _exact, candidates = match_fw_to_car(car_fw, vin, log=False)
  if candidates != {platform}:
    undo(added)
    _notice(params, nid, "failed", name)
    cloudlog.event("fingerprint update: no match", platform=platform, candidates=sorted(candidates), new=len(entries))
    return None

  try:
    new_CI = refingerprint(SimpleNamespace(brand=brand, carFw=car_fw, carVin=vin))
  except Exception:
    cloudlog.exception("fingerprint update: refingerprint failed")
    new_CI = None
  if new_CI is None or new_CI.CP.carFingerprint != platform:
    undo(added)
    _notice(params, nid, "failed", name)
    return None

  if entries:
    learned = params.get(LEARNED_PARAM) or {}
    if not isinstance(learned, dict):
      learned = {}
    old = learned.get(platform, [])
    have = {(e[1], e[2], e[3]) for e in old}
    learned[platform] = (old + [e for e in entries if (e[1], e[2], e[3]) not in have])[-MAX_LEARNED_PER_PLATFORM:]
    params.put(LEARNED_PARAM, learned)
  _notice(params, nid, "recognized", name)
  cloudlog.event("fingerprint update: recognized", platform=platform, new=[e[:4] for e in entries])
  return new_CI
