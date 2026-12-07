import json
import threading
import types
import urllib.request

from openpilot.selfdrive.dashcam import webcam as uw


def test_the_address_shown():
  assert uw.stream_url("192.168.12.170") == "http://192.168.12.170:8090/cam.h264"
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
