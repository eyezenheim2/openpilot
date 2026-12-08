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


def test_restore_by_hand_prefers_the_saved_car(tmp_path):
  from types import SimpleNamespace
  acc = cp.car_key(ACCORD, "HONDA_ACCORD_11G")
  params = P(CalibrationParams=cal_bytes())
  pr = cp.Profiles(params, tmp_path)
  pr.switch(acc)
  pr.save(acc, "Honda Accord 11G …000001", ACCORD)
  logs = lambda car: SimpleNamespace(event_bytes=b"from-logs", summary=lambda: "Dec 7: pitch 4.3°")  # noqa: E731
  assert pr.pick_restore(acc, logs=logs) == ("saved car", acc)  # its saved, finished one first
  params.d.pop("CalibrationParams")
  params.put_bool("CalibrationRelearn", True)
  desc = pr.apply_restore(pr.pick_restore(acc, logs=logs))
  assert "Honda Accord" in desc and params.get("CalibrationParams") == cal_bytes()
  assert params.get_bool("CalibrationRelearn") is False  # put back on purpose
  assert pr.pick_restore("vin_UNSAVED", logs=logs)[0] == "drive logs"  # no saved car: its logs
  assert pr.pick_restore("vin_UNSAVED", logs=lambda car: None) is None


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


def test_no_vin_this_start_is_still_the_same_car(tmp_path):
  """A start where the VIN read fails (all zeros) must not look like a new car: that cleared the calibration."""
  params = P(CalibrationParams=b"accord-cal")
  pr = cp.Profiles(params, tmp_path)
  key = pr.resolve(ACCORD, "HONDA_ACCORD_11G", "honda")
  pr.switch(key)
  pr.save(key, "Accord", ACCORD, "HONDA_ACCORD_11G")
  for vin in ("0" * 17, ""):
    again = pr.resolve(vin, "HONDA_ACCORD_11G", "honda")
    assert again == key
    assert pr.switch(again) is False and params.d["CalibrationParams"] == b"accord-cal"


def test_no_vin_matches_cars_saved_before_the_model_was_kept(tmp_path):
  params = P(CalibrationParams=b"accord-cal")
  pr = cp.Profiles(params, tmp_path)
  key = cp.car_key(ACCORD, "HONDA_ACCORD_11G")
  pr.switch(key)
  pr.save(key, cp.car_label(ACCORD, "HONDA_ACCORD_11G"), ACCORD)  # an older save: no model in info.json
  assert pr.resolve("0" * 17, "HONDA_ACCORD_11G", "honda") == key


def test_no_vin_picks_the_active_car_of_that_model(tmp_path):
  params = P(CalibrationParams=b"a")
  pr = cp.Profiles(params, tmp_path)
  other = "1HGCY1F30RA000009"
  for vin in (ACCORD, other):
    k = pr.resolve(vin, "HONDA_ACCORD_11G", "honda")
    pr.switch(k)
    pr.save(k, "Accord", vin, "HONDA_ACCORD_11G")
  assert pr.active() == "vin_" + other
  assert pr.resolve("", "HONDA_ACCORD_11G", "honda") == "vin_" + other


def test_dashcam_mode_leaves_calibration_alone(tmp_path):
  params = P(CalibrationParams=b"accord-cal")
  pr = cp.Profiles(params, tmp_path)
  key = pr.resolve(ACCORD, "HONDA_ACCORD_11G", "honda")
  pr.switch(key)
  pr.save(key, "Accord", ACCORD, "HONDA_ACCORD_11G")
  assert pr.resolve(ACCORD, "MOCK", "mock") is None
  assert pr.resolve("", "MOCK", "mock") is None
  assert params.d["CalibrationParams"] == b"accord-cal" and pr.active() == key


def test_a_model_never_seen_without_a_vin_is_a_new_car(tmp_path):
  params = P(CalibrationParams=b"accord-cal")
  pr = cp.Profiles(params, tmp_path)
  key = pr.resolve(ACCORD, "HONDA_ACCORD_11G", "honda")
  pr.switch(key)
  pr.save(key, "Accord", ACCORD, "HONDA_ACCORD_11G")
  assert pr.resolve("", "HONDA_CIVIC_2022", "honda") == "model_HONDA_CIVIC_2022"


def test_save_never_loses_a_finished_calibration(tmp_path):
  params = P(CalibrationParams=cal_bytes(), LiveTorqueParameters=b"torque")
  pr = cp.Profiles(params, tmp_path)
  key = cp.car_key(ACCORD, "HONDA_ACCORD_11G")
  pr.save(key, "Accord", ACCORD)
  good = (tmp_path / key / "CalibrationParams.bin").read_bytes()
  params.remove("CalibrationParams")  # reset / wiped: the minute's save must not throw the good one away
  pr.save(key, "Accord", ACCORD)
  assert (tmp_path / key / "CalibrationParams.bin").read_bytes() == good
  params.put("CalibrationParams", cal_bytes(False))  # relearning, not finished yet: still the good one
  pr.save(key, "Accord", ACCORD)
  assert (tmp_path / key / "CalibrationParams.bin").read_bytes() == good
  from openpilot.cereal import log
  e = log.Event.new_message()
  e.init('extrinsicsCalibration')
  e.extrinsicsCalibration.calStatus = log.ExtrinsicsCalibration.Status.calibrated
  e.extrinsicsCalibration.validBlocks = 50
  new = e.to_bytes()
  assert new != good and cp.calibrated(new)
  params.put("CalibrationParams", new)  # a new one finished: that's the one kept now
  pr.save(key, "Accord", ACCORD)
  assert (tmp_path / key / "CalibrationParams.bin").read_bytes() == new
