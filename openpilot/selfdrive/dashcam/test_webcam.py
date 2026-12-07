import json
import threading
import types
import urllib.request

from openpilot.selfdrive.dashcam import webcam as uw


def test_the_address_shown():
  assert uw.stream_url("192.168.1.50") == "http://192.168.1.50:8090/cam.h264"
  assert uw.stream_url(None).startswith("http://<comma IP>")


def test_frames_start_at_a_keyframe():
  def msg(flags, data):
    ed = types.SimpleNamespace(idx=types.SimpleNamespace(flags=flags), header=b"H" if flags else b"", data=data)
    return types.SimpleNamespace(which=lambda: "livestreamCabinEncodeData", livestreamCabinEncodeData=ed)
  q = [msg(0, b"p0"), msg(uw.KEYFRAME, b"k1"), msg(0, b"p2")]
  asked = []
  st = uw.Stream(lambda: None, lambda: asked.append(1), recv=lambda sock: q.pop(0) if q else None)
  out = []
  for chunk in st.chunks(should_stop=lambda: len(out) >= 2):
    out.append(chunk)
  assert out == [b"Hk1", b"p2"] and asked  # the P-frame before the first keyframe is dropped; a keyframe asked for


def test_the_http_stream_and_help_page():
  class FakeStream:
    def chunks(self):
      yield b"\x00\x00\x00\x01abc"
  viewers = []
  srv = uw.Server(("127.0.0.1", 0), uw.make_handler(FakeStream, viewers))
  threading.Thread(target=srv.serve_forever, daemon=True).start()
  port = srv.server_address[1]
  try:
    assert urllib.request.urlopen(f"http://127.0.0.1:{port}{uw.PATH}", timeout=5).read() == b"\x00\x00\x00\x01abc"
    assert b"OBS" in urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read()
  finally:
    srv.shutdown()


def test_status_for_the_screen(tmp_path, monkeypatch):
  monkeypatch.setattr(uw, "STATUS", str(tmp_path / "s.json"))
  uw.write_status("ready", 1)
  st = json.loads((tmp_path / "s.json").read_text())
  assert st["state"] == "ready" and st["viewers"] == 1 and st["url"].endswith(":8090/cam.h264")


def test_the_watchdog_restarts_a_silent_stream_then_gives_up():
  restarts = []
  d = uw.Watchdog(0.0, restart=lambda: restarts.append(1))
  assert d.update(1.0, 20) == "ok" and d.update(5.0, 0) == "ok"  # under 5 s without frames: fine
  assert d.update(6.5, 0) == "restarting" and len(restarts) == 1
  assert d.update(10.0, 0) == "restarting" and len(restarts) == 1  # not again so soon
  assert d.update(12.0, 30) == "ok" and d.restarts == 0  # frames again: all good
  d2 = uw.Watchdog(0.0, restart=lambda: restarts.append(2))
  t = 6.0
  states = []
  for _ in range(10):
    states.append(d2.update(t, 0))
    t += 16.0
  assert states[-1] == "stuck" and restarts.count(2) == uw.MAX_RESTARTS


def test_the_mic_stream_is_a_wav_with_no_end():
  import struct
  import types
  h = uw.wav_header()
  assert h[:4] == b"RIFF" and h[8:12] == b"WAVE" and len(h) == 44
  assert struct.unpack("<IHHIIHH", h[16:36]) == (16, 1, 1, 16000, 32000, 2, 16)  # PCM, mono, 16 kHz, 16-bit
  q = [types.SimpleNamespace(rawAudioData=types.SimpleNamespace(data=b"\x01\x00" * 4))]
  out = []
  for c in uw.mic_chunks(None, lambda s: q.pop(0) if q else None, should_stop=lambda: len(out) >= 2):
    out.append(c)
  assert out == [h, b"\x01\x00" * 4]


def test_the_mic_is_served_too():
  viewers = []
  srv = uw.Server(("127.0.0.1", 0), uw.make_handler(lambda: None, viewers, lambda: iter([uw.wav_header(), b"ab"])))
  threading.Thread(target=srv.serve_forever, daemon=True).start()
  try:
    body = urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}{uw.MIC_PATH}", timeout=5).read()
    assert body[:4] == b"RIFF" and body.endswith(b"ab")
  finally:
    srv.shutdown()
