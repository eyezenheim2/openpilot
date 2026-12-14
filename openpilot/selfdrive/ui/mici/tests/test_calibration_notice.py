from openpilot.selfdrive.ui.mici import calibration_notice as cn


def test_popup_steps():
  n = cn.Notice()
  assert n.step(None, 0.0) == ("", None)
  info = {"id": "1", "state": "looking", "label": "Honda Accord 11G"}
  assert n.step(info, 0.0) == ("open", cn.LOOKING)
  # the restore finished at once: every step still shows, each for its minimum
  done = {"id": "1", "state": "restored", "source": "saved car", "label": "Honda Accord 11G"}
  assert n.step(done, 0.5) == ("", None)
  action, txt = n.step(done, cn.STEP_MIN_S)
  assert action == "set" and txt[0] == "backup found" and "saved for this car" in txt[1]
  action, txt = n.step(done, 2 * cn.STEP_MIN_S)
  assert action == "set" and txt[0] == "calibrated" and txt[1].startswith("Honda Accord 11G")
  assert n.step(done, 2 * cn.STEP_MIN_S + 1) == ("", None)
  assert n.step(done, 2 * cn.STEP_MIN_S + cn.DONE_S) == ("close", None)
  assert n.step(done, 100.0) == ("", None)  # once per restore


def test_popup_drive_logs():
  n = cn.Notice()
  n.step({"id": "2", "state": "found", "source": "drive logs"}, 0.0)
  action, txt = n.step({"id": "2", "state": "found", "source": "drive logs"}, cn.STEP_MIN_S)
  assert action == "set" and "drive logs" in txt[1]


def test_popup_no_backup():
  n = cn.Notice()
  n.step({"id": "3", "state": "none"}, 0.0)
  action, txt = n.step({"id": "3", "state": "none"}, cn.STEP_MIN_S)
  assert action == "set" and txt[0] == "no backup"
  assert n.step({"id": "3", "state": "none"}, cn.STEP_MIN_S + cn.NONE_S)[0] == "close"


def test_text_fits_the_card():
  for state in ("looking", "found", "restored", "none"):
    for src in ("saved car", "drive logs"):
      _, desc = cn.text(state, src, "Honda Accord 11G …A12345")
      assert all(len(line) <= 21 for line in desc.split("\n")), desc


def test_auto_restore_tells_each_step(tmp_path):
  from openpilot.selfdrive.locationd import car_profiles as cp

  class P(dict):
    def get_bool(self, k):
      return bool(self.get(k))

    def put_bool(self, k, v):
      self[k] = v

    def put(self, k, v):
      self[k] = v

    def remove(self, k):
      self.pop(k, None)

  class Found:
    event_bytes = b"x"

    def summary(self):
      return "from the drive logs"

  steps = []
  p = P(AutoRestoreCalibration=True)
  src = cp.Profiles(p, tmp_path).auto_restore("vin_X", logs=lambda car: Found(), on_step=lambda *a: steps.append(a))
  assert src == "drive logs" and steps == [("looking", ""), ("found", "drive logs")]
  assert p["CalibrationParams"] == b"x"

  steps.clear()
  p = P(AutoRestoreCalibration=True)
  assert cp.Profiles(p, tmp_path).auto_restore("vin_Y", logs=lambda car: None, on_step=lambda *a: steps.append(a)) is None
  assert steps == [("looking", ""), ("none", "")]

  steps.clear()
  assert cp.Profiles(P(), tmp_path).auto_restore("vin_Y", logs=lambda car: Found(), on_step=lambda *a: steps.append(a)) is None
  assert steps == []  # toggle off: no popup
