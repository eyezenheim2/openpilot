from types import SimpleNamespace

import pytest

from opendbc.car.fingerprints import FW_VERSIONS
from opendbc.car.fw_versions import VERSIONS, match_fw_to_car
from opendbc.car.honda.values import CAR
from opendbc.car.structs import CarParams
from openpilot.selfdrive.car import fingerprint_update as fu

PLATFORM = CAR.HONDA_ACCORD_11G
VIN = "1HGCY1F30SA000001"  # made up
OTHER_VIN = "1HGCY1F30SA000002"


class FakeParams:
  def __init__(self, **kw):
    self.d = dict(kw)

  def get(self, k, **_):
    return self.d.get(k)

  def put(self, k, v):
    self.d[k] = v


@pytest.fixture(autouse=True)
def restore_tables():
  saved = {k: list(v) for k, v in FW_VERSIONS[PLATFORM].items()}
  yield
  for k, v in saved.items():
    FW_VERSIONS[PLATFORM][k][:] = v


def car_fw(changed: bool):
  """The Accord's firmware as the car reports it: one version of each ECU; the first one new when changed."""
  out = []
  for i, ((ecu, addr, sub), versions) in enumerate(FW_VERSIONS[PLATFORM].items()):
    version = b"NEW-DEALER-FW\x00" if changed and i == 0 else versions[0]
    out.append(CarParams.CarFw.new_message(ecu=ecu, fwVersion=version, address=addr, subAddress=sub or 0, brand="honda"))
  return out


def mock_CI(fw, vin=VIN):
  return SimpleNamespace(CP=SimpleNamespace(brand="mock", carVin=vin, carFw=fw, carFingerprint="MOCK"))


def refingerprint(cached):
  _, cands = match_fw_to_car(cached.carFw, cached.carVin, log=False)
  fp = next(iter(cands)) if len(cands) == 1 else "MOCK"
  return SimpleNamespace(CP=SimpleNamespace(carFingerprint=fp, brand=cached.brand, carVin=cached.carVin))


def test_tables_shared():
  key = next(iter(FW_VERSIONS[PLATFORM]))
  assert FW_VERSIONS[PLATFORM][key] is VERSIONS["honda"][PLATFORM][key]


def test_changed_firmware_unrecognized_until_learned():
  assert match_fw_to_car(car_fw(False), VIN, log=False)[1] == {PLATFORM}
  assert PLATFORM not in match_fw_to_car(car_fw(True), VIN, log=False, allow_fuzzy=False)[1]


def test_known_car_learns_and_is_recognized():
  p = FakeParams(KnownCarPlatforms={VIN: str(PLATFORM)})
  new = fu.try_update(p, mock_CI(car_fw(True)), refingerprint)
  assert new is not None and new.CP.carFingerprint == PLATFORM
  assert p.d["FingerprintUpdate"]["state"] == "recognized"
  learned = p.d["LearnedFingerprints"][str(PLATFORM)]
  assert len(learned) == 1 and bytes.fromhex(learned[0][3]) == b"NEW-DEALER-FW\x00"


def test_learned_firmware_loads_next_drive():
  p = FakeParams(KnownCarPlatforms={VIN: str(PLATFORM)})
  fu.try_update(p, mock_CI(car_fw(True)), refingerprint)
  learned = p.d["LearnedFingerprints"]
  key = next(iter(FW_VERSIONS[PLATFORM]))
  FW_VERSIONS[PLATFORM][key].remove(b"NEW-DEALER-FW\x00")  # a fresh start: tables as shipped
  assert fu.load_learned(FakeParams(LearnedFingerprints=learned)) == 1
  assert match_fw_to_car(car_fw(True), VIN, log=False)[1] == {PLATFORM}
  assert fu.load_learned(FakeParams(LearnedFingerprints=learned)) == 0  # never twice


def test_unknown_car_stays_dashcam():
  p = FakeParams(KnownCarPlatforms={OTHER_VIN: str(PLATFORM)})
  assert fu.try_update(p, mock_CI(car_fw(True)), refingerprint) is None
  assert "FingerprintUpdate" not in p.d and "LearnedFingerprints" not in p.d


def test_no_vin_stays_dashcam():
  p = FakeParams(KnownCarPlatforms={"0" * 17: str(PLATFORM)})
  assert fu.try_update(p, mock_CI(car_fw(True), vin="0" * 17), refingerprint) is None


def test_other_brand_answers_dont_count():
  p = FakeParams(KnownCarPlatforms={VIN: str(PLATFORM)})
  fw = car_fw(True)
  for f in fw:
    f.brand = "toyota"
  assert fu.try_update(p, mock_CI(fw), refingerprint) is None
  assert p.d["FingerprintUpdate"]["state"] == "failed"
  assert all(b"NEW-DEALER-FW\x00" not in v for v in FW_VERSIONS[PLATFORM].values())  # taken back out


def test_refingerprint_failure_undoes():
  p = FakeParams(KnownCarPlatforms={VIN: str(PLATFORM)})
  assert fu.try_update(p, mock_CI(car_fw(True)), lambda cached: None) is None
  assert all(b"NEW-DEALER-FW\x00" not in v for v in FW_VERSIONS[PLATFORM].values())
  assert "LearnedFingerprints" not in p.d


def test_remember():
  p = FakeParams()
  fu.remember(p, SimpleNamespace(brand="honda", carVin=VIN, carFingerprint=PLATFORM))
  fu.remember(p, SimpleNamespace(brand="mock", carVin=OTHER_VIN, carFingerprint="MOCK"))
  assert p.d["KnownCarPlatforms"] == {VIN: str(PLATFORM)}
  assert fu.known_platform(p, VIN) == PLATFORM
  assert fu.known_platform(p, OTHER_VIN) is None


def test_label():
  assert fu.label("HONDA_ACCORD_11G") == "Honda Accord 11G"
