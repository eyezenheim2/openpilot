from openpilot.selfdrive.locationd import car_profiles as cp


class P:
  def __init__(self, **d):
    self.d = dict(d)

  def get_bool(self, k):
    return bool(self.d.get(k))

  def put_bool(self, k, v):
    self.d[k] = v

  def get(self, k):
    return self.d.get(k)

  def put(self, k, v):
    self.d[k] = v

  def remove(self, k):
    self.d.pop(k, None)


ACCORD, CIVIC, CRV = "1HGCY1F30RA000001", "2HGFE2F59RH000002", "7FARS3H80RE000003"


def drive(profiles, params, vin, model):
  """One drive: switch at the start, save during it. True if openpilot needed a restart."""
  key = cp.car_key(vin, model)
  changed = profiles.switch(key)
  return changed, key


def test_car_key_vin_else_model():
  assert cp.car_key(ACCORD, "HONDA_ACCORD_11G") == "vin_" + ACCORD
  assert cp.car_key("0" * 17, "HONDA_ACCORD_11G") == "model_HONDA_ACCORD_11G"
  assert cp.car_key("", "HONDA CIVIC 2022") == "model_HONDA_CIVIC_2022"
  assert cp.car_label(ACCORD, "HONDA_ACCORD_11G") == "Honda Accord 11G …000001"


def test_three_cars_each_keep_their_own(tmp_path):
  params = P(CalibrationParams=b"accord-cal", LiveTorqueParameters=b"accord-torque")
  pr = cp.Profiles(params, tmp_path)
  # the first drive with profiles, in the Accord: its values stay (no restart)
  changed, accord = drive(pr, params, ACCORD, "HONDA_ACCORD_11G")
  assert not changed and params.d["CalibrationParams"] == b"accord-cal"
  pr.save(accord, "Accord", ACCORD)
  # into the Civic, never seen: starts fresh (not with the Accord's), restart
  changed, civic = drive(pr, params, CIVIC, "HONDA_CIVIC_2022")
  assert changed and "CalibrationParams" not in params.d and "LiveTorqueParameters" not in params.d
  params.put("CalibrationParams", b"civic-cal")  # it learns
  pr.save(civic, "Civic", CIVIC)
  # back to the Accord: its own come back
  changed, _ = drive(pr, params, ACCORD, "HONDA_ACCORD_11G")
  assert changed and params.d["CalibrationParams"] == b"accord-cal" and params.d["LiveTorqueParameters"] == b"accord-torque"
  # the Accord again: nothing to change
  assert drive(pr, params, ACCORD, "HONDA_ACCORD_11G")[0] is False
  # the Civic again: its own
  drive(pr, params, CIVIC, "HONDA_CIVIC_2022")
  assert params.d["CalibrationParams"] == b"civic-cal"


def test_keeps_three_cars(tmp_path):
  params = P()
  pr = cp.Profiles(params, tmp_path)
  for i, vin in enumerate([ACCORD, CIVIC, CRV, "5FNYF6H59RB000004"]):
    pr.switch(cp.car_key(vin, "X"))
    params.put("CalibrationParams", f"cal{i}".encode())
    pr.save(cp.car_key(vin, "X"), f"car{i}", vin)
  keys = [c["key"] for c in pr.cars()]
  assert len(keys) == 3 and "vin_" + ACCORD not in keys  # the least recently driven one went


def test_survives_a_reset(tmp_path):
  ACC = cp.car_key(ACCORD, "HONDA_ACCORD_11G")
  CIV = cp.car_key(CIVIC, "HONDA_CIVIC_2022")
  sd = tmp_path / "sd" / "car_profiles.bin"
  sd.parent.mkdir()
  params = P(CalibrationParams=b"accord-cal")
  pr = cp.Profiles(params, tmp_path / "data")
  pr.switch(ACC)
  pr.save(ACC, "Accord", ACCORD)
  pr.switch(CIV)
  params.put("CalibrationParams", b"civic-cal")
  pr.save(CIV, "Civic", CIVIC)
  sd.write_bytes(params.get(cp.BUNDLE_PARAM))  # what export() writes when the card is mounted
  bundle = params.get(cp.BUNDLE_PARAM)

  # the reset: /data erased, sunnylink's restore puts the backed-up setting back
  for source, fresh_params, sd_path in (("sunnylink backup", P(**{cp.BUNDLE_PARAM: bundle}), tmp_path / "none.bin"),
                                        ("sd card", P(), sd)):
    pr2 = cp.Profiles(fresh_params, tmp_path / f"data-after-{source[:2]}")
    assert pr2.recover(sd_path) == source
    assert {c["key"] for c in pr2.cars()} == {ACC, CIV}
    assert pr2.switch(ACC)  # the first drive after the reset: the Accord's own calibration goes in, restart
    assert fresh_params.get("CalibrationParams") == b"accord-cal"
    assert pr2.recover(sd_path) is None  # only when /data/car_profiles is empty


def test_nothing_to_recover(tmp_path):
  pr = cp.Profiles(P(), tmp_path / "data")
  assert pr.recover(tmp_path / "none.bin") is None and pr.active() is None


def test_choices_and_restoring_a_car_by_hand(tmp_path):
  params = P(CalibrationParams=b"accord-cal")
  pr = cp.Profiles(params, tmp_path)
  acc, civ = cp.car_key(ACCORD, "HONDA_ACCORD_11G"), cp.car_key(CIVIC, "HONDA_CIVIC_2022")
  pr.switch(acc)
  pr.save(acc, "Honda Accord 11G …000001", ACCORD)
  pr.switch(civ)
  params.put("CalibrationParams", b"civic-cal")
  pr.save(civ, "Honda Civic 2022 …000002", CIVIC)
  assert [label for label, _ in pr.choices()] == ["Honda Civic 2022 …000002", "Honda Accord 11G …000001"]  # newest first
  assert pr.restore_car(acc) > 0 and params.get("CalibrationParams") == b"accord-cal" and pr.active() == acc
  assert pr.restore_car("vin_NOTSAVED") == 0


def test_onto_the_card_as_soon_as_its_in(tmp_path, monkeypatch):
  import os
  from pathlib import Path
  card = tmp_path / "card"
  card.mkdir()
  sd = card / "car_profiles.bin"
  mounted = {"yes": False}
  real_is_mount = Path.is_mount
  monkeypatch.setattr(Path, "is_mount", lambda self: mounted["yes"] if self == card else real_is_mount(self))
  params = P(CalibrationParams=b"accord-cal")
  pr = cp.Profiles(params, tmp_path / "data")
  acc = cp.car_key(ACCORD, "HONDA_ACCORD_11G")
  pr.switch(acc)
  pr.save(acc, "Accord", ACCORD)
  sd.unlink(missing_ok=True)
  assert pr.sync_sd(sd) is None and not sd.exists()  # no card: nothing
  mounted["yes"] = True
  assert pr.sync_sd(sd) == "copied to the sd card" and sd.exists()  # the card goes in: copied
  assert pr.sync_sd(sd) is None  # already up to date
  os.utime(sd, (1, 1))  # an older copy on the card
  assert pr.sync_sd(sd) == "copied to the sd card"
  # a reset: no cars on the comma, the card's copy comes back right away
  pr2 = cp.Profiles(P(), tmp_path / "data-reset")
  assert pr2.sync_sd(sd) == "recovered from the sd card" and pr2.cars()[0]["key"] == acc


def cal_bytes(done=True):
  from openpilot.cereal import log
  e = log.Event.new_message()
  e.init('extrinsicsCalibration')
  e.extrinsicsCalibration.calStatus = log.ExtrinsicsCalibration.Status.calibrated if done else log.ExtrinsicsCalibration.Status.uncalibrated
  e.extrinsicsCalibration.validBlocks = 30 if done else 2
  return e.to_bytes()


def test_auto_restore(tmp_path):
  from types import SimpleNamespace
  acc = cp.car_key(ACCORD, "HONDA_ACCORD_11G")
  good = cal_bytes()
  params = P(CalibrationParams=good)
  pr = cp.Profiles(params, tmp_path)
  pr.switch(acc)
  pr.save(acc, "Accord", ACCORD)
  no_logs = lambda car: None  # noqa: E731

  params.d.pop("CalibrationParams")  # a reset / a wipe
  assert pr.auto_restore(acc, logs=no_logs) is None  # the toggle's off: nothing
  params.put_bool("AutoRestoreCalibration", True)
  assert pr.auto_restore(acc, logs=no_logs) == "saved car" and params.get("CalibrationParams") == good
  assert pr.auto_restore(acc, logs=no_logs) is None  # calibrated now: nothing to do

  # reset calibration pressed: it relearns, auto restore stays out of it
  params.d.pop("CalibrationParams")
  params.put_bool("CalibrationRelearn", True)
  assert pr.auto_restore(acc, logs=no_logs) is None and params.get("CalibrationParams") is None
  params.put_bool("CalibrationRelearn", False)

  # no saved car (or its saved one unfinished): the drive logs, for this car
  civ = cp.car_key(CIVIC, "HONDA_CIVIC_2022")
  asked = []
  logs = lambda car: asked.append(car) or SimpleNamespace(event_bytes=b"from-logs")  # noqa: E731
  assert pr.auto_restore(civ, logs=logs) == "drive logs" and params.get("CalibrationParams") == b"from-logs"
  assert asked == [civ]


def test_calibrated():
  assert cp.calibrated(cal_bytes()) and not cp.calibrated(cal_bytes(False))
  assert not cp.calibrated(None) and not cp.calibrated(b"junk")
