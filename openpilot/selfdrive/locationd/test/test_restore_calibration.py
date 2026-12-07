import os
import time

from openpilot.cereal import log
from openpilot.selfdrive.locationd import restore_calibration as rc


def cal(status, blocks, pitch=0.07):
  e = log.Event.new_message()
  e.init('extrinsicsCalibration')
  c = e.extrinsicsCalibration
  c.calStatus, c.validBlocks, c.rpyCalib, c.height = status, blocks, [0.0, pitch, -0.01], [1.2]
  return e.as_reader()


class P:
  def __init__(self):
    self.d = {}

  def put(self, k, v):
    self.d[k] = v

  def put_bool(self, k, v):
    self.d[k] = v


def drives(tmp_path, logs):
  """logs: {segment: [events]}, oldest first; the reader returns each segment's events."""
  for i, name in enumerate(logs):
    d = tmp_path / name
    d.mkdir()
    (d / "qlog.zst").write_bytes(b"x")
    t = time.time() - 1000 + i * 10  # noqa: TID251
    os.utime(d, (t, t))
  return lambda path: iter(logs[os.path.basename(os.path.dirname(path))])


def test_newest_finished_calibration(tmp_path):
  S = log.ExtrinsicsCalibration.Status
  reader = drives(tmp_path, {
    "0000000a--aa--0": [cal(S.calibrated, 40, 0.05)],                       # older, finished
    "0000000b--bb--0": [cal(S.calibrated, 20, 0.075), cal(S.calibrated, 30, 0.0754)],  # newest finished: its last one
    "0000000c--cc--0": [cal(S.uncalibrated, 3)],                             # newer, after a reset: not finished
  })
  p = P()
  found = rc.restore(p, root=str(tmp_path), reader=reader)
  assert found.segment == "0000000b--bb--0" and found.blocks == 30 and abs(found.rpy_deg[1] - 4.32) < 0.01
  assert p.d["OnroadCycleRequested"] is True
  with log.Event.from_bytes(p.d["CalibrationParams"]) as m:  # what calibrationd starts from
    assert m.extrinsicsCalibration.validBlocks == 30
  assert "pitch 4.3°" in found.summary()


def car_params(vin):
  e = log.Event.new_message()
  e.init('carParams')
  e.carParams.carVin, e.carParams.carFingerprint = vin, "HONDA_ACCORD_11G"
  return e.as_reader()


def test_only_this_cars_drives(tmp_path):
  S = log.ExtrinsicsCalibration.Status
  accord, civic = "1HGCY1F30RA000001", "2HGFE2F59RH000002"
  reader = drives(tmp_path, {
    "0000000a--aa--0": [car_params(accord), cal(S.calibrated, 40, 0.05)],
    "0000000b--bb--0": [car_params(civic), cal(S.calibrated, 30, 0.09)],  # newer, but the other car
  })
  found = rc.find_last_calibration(str(tmp_path), reader=reader, car="vin_" + accord)
  assert found.segment == "0000000a--aa--0"
  assert rc.find_last_calibration(str(tmp_path), reader=reader).segment == "0000000b--bb--0"  # no car: the newest


def test_nothing_to_restore(tmp_path):
  S = log.ExtrinsicsCalibration.Status
  reader = drives(tmp_path, {"0000000a--aa--0": [cal(S.uncalibrated, 4)], "0000000b--bb--0": [cal(S.calibrated, 5)]})
  p = P()
  assert rc.restore(p, root=str(tmp_path), reader=reader) is None and p.d == {}  # nothing saved, no restart
