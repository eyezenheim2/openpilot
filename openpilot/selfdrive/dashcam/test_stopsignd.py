import time
from pathlib import Path

import numpy as np

from openpilot.selfdrive.dashcam import stopsignd as s


def _out(box_px: float, cells=(100, 101), cls=s.STOP_CLASS, conf=0.9):
  out = np.zeros((3549, 85), np.float32)
  out[:, 2:4] = np.log(4.0)
  for i in cells:
    out[i, 2:4] = np.log(box_px / 8.0)  # stride-8 cells: box_px at the model's scale
    out[i, 4], out[i, 5 + cls] = conf, conf
  return out


def test_finds_a_close_stop_sign_once():
  found = s.find_stop_signs(_out(32), ratio=416 / 640, img_h=360)
  assert len(found) == 1
  score, (x0, y0, x1, y1) = found[0]
  assert round(score, 2) == 0.81 and abs((y1 - y0) - 32 / (416 / 640)) <= 2


def test_ignores_far_signs_other_classes_and_unsure_ones():
  assert s.find_stop_signs(_out(4), ratio=416 / 640, img_h=360) == []  # ~6 px tall: too far away
  assert s.find_stop_signs(_out(32, cls=0), ratio=416 / 640, img_h=360) == []  # a person
  assert s.find_stop_signs(_out(32, conf=0.6), ratio=416 / 640, img_h=360) == []  # 0.36 < MIN_SCORE


def test_payload_round_trip():
  assert not s.parse(s.payload([]))
  raw = s.payload([(0.876, (10, 20, 50, 80))])
  assert s.parse(raw) and raw == bytes((s.YOLO_VERSION, 1, 88, 15))
  assert not s.parse(bytes((2, 1)))  # another version


def test_confirm_needs_two_hits_close_together():
  c = s.Confirm()
  assert not c.update(True, 0.0)
  assert c.update(True, 0.25)
  assert not c.update(False, 0.5)
  assert not c.update(True, 5.0)  # the old hits expired


def test_read_frame_only_new_and_fresh(tmp_path: Path):
  f = tmp_path / 'f.jpg'
  f.write_bytes(b'jpeg')
  now = time.time()  # noqa: TID251
  jpeg, m = s.read_frame(f, 0, now)
  assert jpeg == b'jpeg'
  assert s.read_frame(f, m, now)[0] is None  # same frame
  assert s.read_frame(f, 0, now + 5)[0] is None  # stale
  assert s.read_frame(tmp_path / 'none.jpg', 0, now)[0] is None


class _Params:
  def __init__(self, **v):
    self.v = v

  def get_bool(self, k):
    return self.v.get(k, False)


def test_only_with_the_small_model():
  assert s.small_model(_Params())
  assert not s.small_model(_Params(ChestnutActive=True))
  assert not s.small_model(_Params(ChestnutLoading=True))


def test_stop_line_assist_takes_the_front_camera_stop_sign():
  from openpilot.selfdrive.controls.lib import stop_line_assist as sla

  class SM(dict):
    def __init__(self):
      super().__init__()
      self.logMonoTime = {sla.TSR_SERVICE: 0, sla.YOLO_SERVICE: 0}

  a = sla.StopLineAssist.__new__(sla.StopLineAssist)
  a.t, a.sign_seen_t, a.tsr_mono, a.yolo_mono = 10.0, -1e9, 0, 0
  sm = SM()
  sm[sla.YOLO_SERVICE] = s.payload([])
  sm.logMonoTime[sla.YOLO_SERVICE] = 1
  a._update_sign(sm)
  assert not a._sign_confirmed()
  sm[sla.YOLO_SERVICE] = s.payload([(0.9, (0, 0, 40, 40))])
  sm.logMonoTime[sla.YOLO_SERVICE] = 2
  a._update_sign(sm)
  assert a._sign_confirmed()
  assert sla.YOLO_VERSION == s.YOLO_VERSION and sla.YOLO_SERVICE == s.SERVICE


def test_with_yolo_on_the_cars_own_stop_signs_are_ignored():
  from openpilot.selfdrive.controls.lib import stop_line_assist as sla

  class SM(dict):
    def __init__(self):
      super().__init__()
      self.logMonoTime = {sla.TSR_SERVICE: 1, sla.YOLO_SERVICE: 0}

  a = sla.StopLineAssist.__new__(sla.StopLineAssist)
  a.t, a.sign_seen_t, a.tsr_mono, a.yolo_mono, a.yolo_only = 10.0, -1e9, 0, 0, True
  sm = SM()
  sm[sla.TSR_SERVICE] = bytes((sla.TSR_VERSION, sla.TSR_STOP))
  a._update_sign(sm)
  assert not a._sign_confirmed()
  a.yolo_only, a.tsr_mono = False, 0
  a._update_sign(sm)
  assert a._sign_confirmed()
