# ruff: noqa: TID251  wall clock on purpose: file times and recording names
import json
import os
import time
import wave

from openpilot.selfdrive.dashcam import selfie_rec


def test_the_sound_goes_into_a_wav_with_a_note(tmp_path):
  r = selfie_rec.WavRecording(tmp_path, 1796616000.0)
  r.add(b"\x01\x00" * 1600)
  r.finish(1796616010.0)
  with wave.open(str(r.wav_path)) as w:
    assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (16000, 1, 1600)
  assert json.loads(r.note_path.read_text()) == {"start": 1796616000.0, "stop": 1796616010.0}
  assert r.name.startswith("selfie_")


def _seg(root, route, n, mtime):
  d = root / f"{route}--{n}"
  d.mkdir(parents=True)
  f = d / "dcamera.hevc"
  f.write_bytes(b"x")
  os.utime(f, (mtime, mtime))


def test_the_driver_camera_minutes_of_the_recording_in_order(tmp_path):
  now = time.time()
  _seg(tmp_path, "000000aa--old", 0, now - 3600)  # an earlier drive: not it
  for n in (1, 0, 2):
    _seg(tmp_path, "000000bb--new", n, now + 60 * n)
  got = selfie_rec.segments_for(now, now + 150, tmp_path)
  assert [p.parent.name for p in got] == ["000000bb--new--0", "000000bb--new--1", "000000bb--new--2"]
  assert selfie_rec.segments_for(now, now + 10, tmp_path / "none") == []


def test_a_finished_recording_becomes_an_mp4_and_its_wav_goes(tmp_path, monkeypatch):
  r = selfie_rec.WavRecording(tmp_path / "selfie", time.time())
  r.add(b"\x00\x00" * 160)
  r.finish(time.time() + 5)
  _seg(tmp_path / "logs", "000000cc--r", 0, time.time())
  calls = []
  def fake_mux(videos, wav, out, av=None):
    calls.append((videos, wav))
    out.write_bytes(b"mp4")
    return True
  monkeypatch.setattr(selfie_rec, "mux", fake_mux)
  made = selfie_rec.finish_pending(tmp_path / "selfie", tmp_path / "logs")
  assert len(made) == 1 and made[0].suffix == ".mp4" and len(calls[0][0]) == 1
  assert not r.wav_path.exists() and not r.note_path.exists()


def test_still_recording_or_failed_keeps_the_wav(tmp_path, monkeypatch):
  r = selfie_rec.WavRecording(tmp_path, time.time())  # no stop yet
  monkeypatch.setattr(selfie_rec, "mux", lambda *a, **k: False)
  assert selfie_rec.finish_pending(tmp_path, tmp_path) == [] and r.wav_path.exists()
  r.finish(time.time())
  assert selfie_rec.finish_pending(tmp_path, tmp_path) == [] and r.wav_path.exists() and r.note_path.exists()
