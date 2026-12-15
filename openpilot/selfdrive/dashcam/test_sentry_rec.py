import os
import time
from pathlib import Path
from unittest import mock

from openpilot.selfdrive.dashcam import sentry_rec
from openpilot.selfdrive.dashcam.sentry_rec import AudioMinute, SentryStore, delete_oldest_if_older, is_home_sentry, minutes, sentry_root


class FakeParams:
  def __init__(self, **v):
    self.v = {"HomeOnroadActive": True, "SmartCameraMode": True, "BlindspotCamSentry": True, "SmartCameraView": 3, **v}

  def get_bool(self, k):
    return bool(self.v.get(k, False))

  def get(self, k, return_default=False):
    return self.v.get(k)


def segment(log_root: Path, name: str, files=("fcamera.hevc", "ecamera.hevc", "dcamera.hevc", "qcamera.ts", "rlog"), lock=False) -> Path:
  d = log_root / name
  d.mkdir(parents=True)
  for f in files:
    (d / f).write_bytes(f.encode())
  if lock:
    (d / "rlog.lock").write_bytes(b"")
  return d


def test_home_sentry_only_at_home_with_sentry_on_and_not_selfie():
  assert is_home_sentry(FakeParams())
  assert is_home_sentry(FakeParams(SmartCameraView=0))
  assert not is_home_sentry(FakeParams(HomeOnroadActive=False))  # driving: realdata as always
  assert not is_home_sentry(FakeParams(BlindspotCamSentry=False))
  assert not is_home_sentry(FakeParams(SmartCameraView=2))  # selfie view: its own continuous recording
  assert not is_home_sentry(FakeParams(SelfieCam=True))
  assert not is_home_sentry(FakeParams(SmartCameraSwitching=True))
  assert is_home_sentry(FakeParams(SmartCameraMode=False))  # sentry alone at home: all three cameras
  assert is_home_sentry(FakeParams(SmartCameraMode=False, SmartCameraView=2))  # the view only matters in smart camera mode
  assert not is_home_sentry(FakeParams(SmartCameraMode=False, BlindspotCamSentry=False))
  assert is_home_sentry(FakeParams(SmartCameraMode=False, CarSentryActive=True))  # in the car, car off, no USB camera


def test_sd_card_first(tmp_path):
  sd, internal = tmp_path / "sd", tmp_path / "internal"
  sd.mkdir()
  assert sentry_root(sd, internal) == internal  # not mounted
  with mock.patch.object(Path, "is_mount", return_value=True):
    assert sentry_root(sd, internal) == sd / "sentry"


def test_finished_minute_moves_to_camera_folders(tmp_path):
  log_root, root = tmp_path / "realdata", tmp_path / "sentry"
  d = segment(log_root, "0000001a--abcd--3")
  store = SentryStore(root, log_root)
  store.track(d.name, "sentry_2026-12-07_05-30-12")
  assert store.move_finished() == ["sentry_2026-12-07_05-30-12"]
  assert (root / "narrow" / "sentry_2026-12-07_05-30-12.hevc").read_bytes() == b"fcamera.hevc"
  assert (root / "wide" / "sentry_2026-12-07_05-30-12.hevc").read_bytes() == b"ecamera.hevc"
  assert (root / "dm" / "sentry_2026-12-07_05-30-12.hevc").read_bytes() == b"dcamera.hevc"
  assert not d.exists()  # the realdata minute is gone
  assert SentryStore(root, log_root).pending == {}


def test_one_camera_view_only_fills_its_folder(tmp_path):
  log_root, root = tmp_path / "realdata", tmp_path / "sentry"
  d = segment(log_root, "0000001a--abcd--0", files=("ecamera.hevc", "rlog"))
  store = SentryStore(root, log_root)
  store.track(d.name, "sentry_a")
  store.move_finished()
  assert (root / "wide" / "sentry_a.hevc").exists()
  assert not (root / "narrow").exists() and not (root / "dm").exists()


def test_open_minute_waits_and_survives_a_restart(tmp_path):
  log_root, root = tmp_path / "realdata", tmp_path / "sentry"
  d = segment(log_root, "0000001a--abcd--5", lock=True)
  store = SentryStore(root, log_root)
  store.track(d.name, "sentry_b")
  assert store.move_finished() == []
  assert d.exists()
  (d / "rlog.lock").unlink()
  assert SentryStore(root, log_root).move_finished() == ["sentry_b"]  # a new process picks it up
  assert (root / "narrow" / "sentry_b.hevc").exists()


def test_sd_card_minute_and_fallback_when_the_card_is_gone(tmp_path):
  log_root, root, sd = tmp_path / "realdata", tmp_path / "sentry", tmp_path / "sd" / "sentry"
  store = SentryStore(root, log_root)
  store.track(segment(log_root, "0000001a--abcd--1").name, "sentry_sd", sd)
  store.move_finished()
  assert (sd / "narrow" / "sentry_sd.hevc").exists() and not (root / "narrow").exists()
  gone = tmp_path / "pulled"
  gone.write_bytes(b"")  # a file where the folder should be: making it fails like a pulled card
  store.track(segment(log_root, "0000001a--abcd--2").name, "sentry_x", gone / "sentry")
  store.move_finished()
  assert (root / "narrow" / "sentry_x.hevc").exists()


def test_old_pending_format_still_loads(tmp_path):
  root = tmp_path / "sentry"
  root.mkdir()
  (root / sentry_rec.PENDING).write_text('{"0000001a--abcd--1": "sentry_old"}')
  assert SentryStore(root, tmp_path).pending == {"0000001a--abcd--1": ["sentry_old", str(root)]}


def test_audio_minute(tmp_path):
  a = AudioMinute(tmp_path, "sentry_c")
  a.add(b"\x01\x00" * 1600)
  a.close()
  assert (tmp_path / "audio" / "sentry_c.wav").stat().st_size == 44 + 3200
  empty = AudioMinute(tmp_path, "sentry_d")
  empty.close()
  assert not (tmp_path / "audio" / "sentry_d.wav").exists()  # no mic: no empty file


def test_deleter_frees_oldest_minute_across_folders(tmp_path):
  now = time.time()  # noqa: TID251  file times are wall clock
  for folder, name, age in (("narrow", "sentry_1", 300), ("audio", "sentry_1", 300), ("wide", "sentry_2", 100)):
    (tmp_path / folder).mkdir(exist_ok=True)
    f = tmp_path / folder / f"{name}.x"
    f.write_bytes(b"x")
    t = now - age
    os.utime(f, (t, t))
  assert [n for _, n in minutes(tmp_path)] == ["sentry_1", "sentry_2"]
  assert delete_oldest_if_older(now - 1000, tmp_path) is None  # a drive is older: that goes first
  assert delete_oldest_if_older(None, tmp_path) == "sentry_1"
  assert not (tmp_path / "narrow" / "sentry_1.x").exists() and not (tmp_path / "audio" / "sentry_1.x").exists()
  assert delete_oldest_if_older(now, tmp_path) == "sentry_2"
  assert delete_oldest_if_older(None, tmp_path) is None


def test_connect_video_becomes_the_minutes_qcamera(tmp_path):
  log_root, root = tmp_path / "realdata", tmp_path / "sentry"
  d = segment(log_root, "0000001a--abcd--7", files=("qlog", "rlog"), lock=True)
  store = SentryStore(root, log_root)
  store.track(d.name, "sentry_e")
  assert (d / sentry_rec.HOLD).exists()  # the uploader leaves it alone until it's done
  assert sentry_rec.is_sentry_folder(d)
  ts = store.connect_ts(d.name)
  ts.parent.mkdir(parents=True)
  ts.write_bytes(b"three cameras")
  assert store.move_finished() == []  # loggerd still writing
  (d / "rlog.lock").unlink()
  assert store.move_finished(busy={d.name}) == []  # this still writing the video
  assert store.move_finished() == ["sentry_e"]
  assert sorted(f.name for f in d.iterdir()) == ["qcamera.ts", "qlog"]  # no rlog, no hold
  assert (d / "qcamera.ts").read_bytes() == b"three cameras"
  assert os.getxattr(d / "qcamera.ts", "user.overlay") == b"1"  # connect_overlay doesn't redraw it
  assert not ts.exists()


def test_hold_lock_is_not_loggerd_writing(tmp_path):
  d = segment(tmp_path, "0000001a--abcd--8", files=("qlog",))
  (d / sentry_rec.HOLD).touch()
  assert not sentry_rec.is_open(d)
  (d / "qlog.lock").touch()
  assert sentry_rec.is_open(d)


def test_video_minute_avi_and_ts(tmp_path):
  import av
  import numpy as np
  from openpilot.selfdrive.dashcam import sentry_grid
  from openpilot.selfdrive.dashcam.avi import read_avi

  class Buf:
    def __init__(self, w, h, stride, val):
      self.width, self.height, self.stride, self.uv_offset = w, h, stride, stride * h
      self.data = np.full(stride * h * 3 // 2, val, np.uint8)

  grid = sentry_grid.Grid()
  ts = tmp_path / "seg.ts"
  v = sentry_rec.VideoMinute(tmp_path, "sentry_f", ts, av)
  for n in range(12):
    grid.put(sentry_grid.ROAD, Buf(1928, 1208, 2048, 200))
    grid.put(sentry_grid.WIDE, Buf(1344, 760, 1408, 120))
    grid.put(sentry_grid.DRIVER, Buf(1344, 760, 1408, 60))
    grid.clock(1765100000 + n / 10)
    v.add(grid, n / sentry_grid.FPS)
  v.close()
  (w, h, _), frames = read_avi(tmp_path / "video" / "sentry_f.avi")
  assert (w, h) == (sentry_grid.W, sentry_grid.H) and len(list(frames)) == 12
  with av.open(str(ts)) as c:
    s = c.streams.video[0]
    assert (s.codec_context.width, s.codec_context.height) == (526, 330)
    assert sum(1 for _ in c.decode(s)) == 12


def test_grid_keeps_each_camera_in_its_square():
  import numpy as np
  from openpilot.selfdrive.dashcam import sentry_grid as g
  assert g.fit(1928, 1208) == (522, 328, 0, 0)
  fw, fh, x, y = g.fit(1344, 760)
  assert (fw, fh) == (524, 296) and (x, y) == (0, 16)  # wider: bars above and below
  grid = g.Grid()

  class Buf:
    width, height, stride, uv_offset = 1928, 1208, 2048, 2048 * 1208
    data = np.full(2048 * 1208 * 3 // 2, 180, np.uint8)
  grid.put(g.WIDE, Buf())
  x0, y0 = g.SPOTS[g.WIDE]
  assert grid.y[y0 + 200, x0 + 300] == 180
  assert grid.y[200, 300] == g.BLACK_Y  # the road square is still empty
  assert grid.yuv420p().shape == (g.H * 3 // 2, g.W)


def test_connect_layout_fits_every_count():
  from openpilot.selfdrive.dashcam import sentry_grid as g
  assert g.connect_layout(4)[:2] == (2, 2)
  assert g.connect_layout(6)[:2] == (3, 2)
  assert g.connect_layout(8)[:2] == (4, 2)
  for n in (4, 6, 8):
    cols, rows, w, h = g.connect_layout(n)
    assert cols * w + (cols - 1) * g.CONNECT_GAP <= g.QCAM_W and rows * h + (rows - 1) * g.CONNECT_GAP <= g.QCAM_H
    assert w % 2 == 0 and h % 2 == 0


def test_usb_share_only_while_wanted(tmp_path):
  from openpilot.selfdrive.dashcam import usb_share
  want = tmp_path / "want"
  assert not usb_share.wanted(want)
  usb_share.want(want)
  assert usb_share.wanted(want)
  assert not usb_share.wanted(want, now=time.time() + 10)  # noqa: TID251  sentry stopped asking
  usb_share.share("rear", b"jpeg", tmp_path)
  usb_share.share(None, b"jpeg", tmp_path)  # a single unnamed camera
  usb_share.share("left", b"jpeg", tmp_path)
  assert [n for n, _, _ in usb_share.fresh(tmp_path)] == ["left", "rear", "usb"]
  assert usb_share.fresh(tmp_path, now=time.time() + 10) == []  # noqa: TID251  unplugged: left out


def test_connect_video_has_the_usb_cameras(tmp_path):
  from PIL import Image
  from openpilot.selfdrive.dashcam import sentry_grid as g, usb_share
  for role, color in (("left", (255, 0, 0)), ("right", (0, 255, 0)), ("rear", (0, 0, 255))):
    Image.new("RGB", (1280, 720), color).save(usb_share.frame_path(role, tmp_path), "JPEG")
  usb = usb_share.fresh(tmp_path)
  cg = g.ConnectGrid()
  y, u, v = cg.compose(g.Grid(), usb)
  assert y.shape == (g.QCAM_H, g.QCAM_W) and u.shape == v.shape == (g.QCAM_H // 2, g.QCAM_W // 2)
  cols, rows, w, h = g.connect_layout(6)
  x, y = 0 * (w + g.CONNECT_GAP), 1 * (h + g.CONNECT_GAP)  # the 4th square: left, red
  assert cg.v[(y + h // 2) // 2, (x + w // 2) // 2] > 200  # red: high Cr
  assert len(cg.usb) == 3
  cg.compose(g.Grid(), usb[:1])  # cameras come and go: the layout follows
  assert g.connect_layout(4)[:2] == (2, 2)
