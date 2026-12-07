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
  assert not is_home_sentry(FakeParams(SmartCameraMode=False))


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
