import json
import threading
import types
import urllib.request

from openpilot.selfdrive.dashcam import usb_webcam as uw


def test_the_gadget_is_agnos_own_with_just_usb_networking():
  assert f"{uw.CONFIG}/usb_gadget/g1" == uw.GADGET  # set_adb.sh's: ADB and the webcam share it
  assert "functions/ncm.0" in uw.SETUP and "echo a600000.dwc3 > UDC" in uw.SETUP
  assert "pidof adbd" in uw.TEARDOWN  # never unbinds ADB's connection


def test_the_cable_network_gives_no_gateway_or_dns():
  s = uw.network_script("usb0")
  assert "ip addr replace 192.168.47.1/24 dev usb0" in s and "--interface=usb0" in s
  assert "--dhcp-option=3" in s and "--dhcp-option=6" in s and "--port=0" in s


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
  assert st["state"] == "ready" and st["viewers"] == 1 and st["url"] == "http://192.168.47.1:8090/cam.h264"
