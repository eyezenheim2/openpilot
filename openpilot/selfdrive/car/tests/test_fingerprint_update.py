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


def drop(fw, ecu_name):
  return [f for f in fw if str(f.ecu) != ecu_name]


class Asker:
  """The car on a second ask: answers with the full firmware (the slow module woke up)."""
  def __init__(self, fw, vin=VIN, wake_on=1):
    self.fw_full, self.vin_value, self.wake_on, self.fw_calls, self.vin_calls = fw, vin, wake_on, [], []

  def fw(self, brand, timeout):
    self.fw_calls.append(timeout)
    return self.fw_full if len(self.fw_calls) >= self.wake_on else []

  def vin(self, timeout):
    self.vin_calls.append(timeout)
    return self.vin_value


def essential_names():
  from opendbc.car.fw_query_definitions import ECU_NAME, ESSENTIAL_ECUS
  return [ECU_NAME[k[0]] for k in FW_VERSIONS[PLATFORM] if k[0] in ESSENTIAL_ECUS]


def test_slow_module_asked_again():
  slow = essential_names()[-1]
  p = FakeParams(KnownCarPlatforms={VIN: str(PLATFORM)})
  asker = Asker(car_fw(True), wake_on=2)
  new = fu.try_update(p, mock_CI(drop(car_fw(True), slow)), refingerprint, ask=asker, sleep=lambda s: None)
  assert new is not None and new.CP.carFingerprint == PLATFORM
  assert asker.fw_calls == list(fu.FW_TIMEOUTS[:2])  # longer each time
  assert p.d["FingerprintUpdate"]["state"] == "recognized" and p.d["FingerprintUpdate"]["attempt"] == 3


def test_module_never_answers_gives_up():
  slow = essential_names()[-1]
  p = FakeParams(KnownCarPlatforms={VIN: str(PLATFORM)})
  asker = Asker(drop(car_fw(True), slow))
  assert fu.try_update(p, mock_CI(drop(car_fw(True), slow)), refingerprint, ask=asker, sleep=lambda s: None) is None
  assert len(asker.fw_calls) == len(fu.FW_TIMEOUTS)
  assert p.d["FingerprintUpdate"]["state"] == "failed"
  assert all(b"NEW-DEALER-FW\x00" not in v for v in FW_VERSIONS[PLATFORM].values())


def test_all_answered_no_pointless_asks():
  p = FakeParams(KnownCarPlatforms={VIN: str(PLATFORM)})
  asker = Asker(car_fw(True))
  assert fu.try_update(p, mock_CI(car_fw(True)), refingerprint, ask=asker, sleep=lambda s: None) is not None
  assert asker.fw_calls == []


def test_time_budget():
  slow = essential_names()[-1]
  p = FakeParams(KnownCarPlatforms={VIN: str(PLATFORM)})
  t = [0.0]
  asker = Asker(drop(car_fw(True), slow))
  fu.try_update(p, mock_CI(drop(car_fw(True), slow)), refingerprint, ask=asker,
                sleep=lambda s: t.__setitem__(0, t[0] + s + 8.0), clock=lambda: t[0])
  assert len(asker.fw_calls) < len(fu.FW_TIMEOUTS)


def test_vin_asked_again():
  p = FakeParams(KnownCarPlatforms={VIN: str(PLATFORM)})
  asker = Asker(car_fw(True))
  new = fu.try_update(p, mock_CI(car_fw(True), vin="0" * 17), refingerprint, ask=asker, sleep=lambda s: None)
  assert new is not None and asker.vin_calls == [fu.VIN_TIMEOUTS[0]]


def test_vin_not_asked_when_no_car_known():
  asker = Asker(car_fw(True))
  assert fu.try_update(FakeParams(), mock_CI(car_fw(True), vin="0" * 17), refingerprint, ask=asker, sleep=lambda s: None) is None
  assert asker.vin_calls == []


class DemoParams(FakeParams):
  def remove(self, k):
    self.d.pop(k, None)


def run_demo(mode, fw):
  p = DemoParams(KnownCarPlatforms={VIN: str(PLATFORM)}, FingerprintUpdateDemo=fu.demo_value(mode))
  before = {k: list(v) for k, v in FW_VERSIONS[PLATFORM].items()}
  demo = fu.demo_start(p)
  assert demo is not None and "FingerprintUpdateDemo" not in p.d  # one shot
  _, cands = match_fw_to_car(fw, VIN, log=False)
  assert cands == set()  # unrecognized, as after a dealer update
  asker = Asker(fw)
  try:
    new = fu.try_update(p, mock_CI(fw), refingerprint, ask=asker, sleep=lambda s: None, save=False,
                        hide_answers=demo.hide_answers)
  finally:
    demo.restore()
  assert {k: sorted(v) for k, v in FW_VERSIONS[PLATFORM].items()} == {k: sorted(v) for k, v in before.items()}
  assert "LearnedFingerprints" not in p.d
  return new, p, asker


def test_demo_straight_through():
  new, p, asker = run_demo("1", car_fw(False))
  assert new.CP.carFingerprint == PLATFORM and p.d["FingerprintUpdate"]["state"] == "recognized"
  assert asker.fw_calls == []


def test_demo_retry_asks_again():
  new, p, asker = run_demo("retry", car_fw(False))
  assert new.CP.carFingerprint == PLATFORM and p.d["FingerprintUpdate"]["attempt"] == 2
  assert asker.fw_calls == [fu.FW_TIMEOUTS[0]]


def test_no_demo():
  assert fu.demo_start(DemoParams()) is None


def test_demo_window():
  assert fu.demo_mode(fu.demo_value("retry", now=1000), now=1000 + 60) == "retry"
  assert fu.demo_mode(fu.demo_value("1", now=1000), now=1000 + fu.DEMO_WINDOW_S + 1) is None  # a later restart: off
  assert fu.demo_mode(fu.demo_value("1", now=1000), now=900) is None  # clock went back: off
  assert fu.demo_mode("retry", now=1000) is None  # no time: off


def test_stale_demo_cleared_and_off():
  p = DemoParams(KnownCarPlatforms={VIN: str(PLATFORM)}, FingerprintUpdateDemo="retry@1")
  assert fu.demo_start(p) is None and "FingerprintUpdateDemo" not in p.d
  assert all(len(v) for v in FW_VERSIONS[PLATFORM].values())  # nothing hidden
