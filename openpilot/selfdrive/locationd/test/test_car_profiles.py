from openpilot.selfdrive.locationd import car_profiles as cp


class P:
  def __init__(self, **d):
    self.d = dict(d)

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
