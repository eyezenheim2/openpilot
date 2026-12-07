#!/usr/bin/env python3
"""Webcam (Webcam, at home): the driver camera streamed over Wi-Fi to a computer on the same network.

The comma serves the driver camera as H.264 (the hardware encoder's live stream, livestreamCabinEncodeData, made by
stream_encoderd), so it adds almost no load:

  http://<the comma's Wi-Fi address>:8090/cam.h264

OBS opens it (Media Source, input format h264) and its Virtual Camera makes it a webcam for Zoom, Teams, etc. The
screen shows the address. Anyone on the same Wi-Fi can open it while it's on. Run by the manager only at home with
Webcam on.
"""
import json
import signal
import socket
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler

PORT = 8090
PATH = "/cam.h264"
SERVICE = "livestreamCabinEncodeData"
KEYFRAME = 0x8  # V4L2_BUF_FLAG_KEYFRAME (system/webrtc/device/video.py)
STATUS = "/dev/shm/webcam.json"


def local_ip() -> str | None:
  """The comma's address on the Wi-Fi (the one its traffic would leave by; nothing is sent)."""
  try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
      s.connect(("10.255.255.255", 1))
      ip = s.getsockname()[0]
      return None if ip.startswith("127.") else ip
  except OSError:
    return None


def stream_url(ip: str | None) -> str:
  return f"http://{ip or '<comma IP>'}:{PORT}{PATH}"


def frame_bytes(header: bytes, data: bytes) -> bytes:
  """One encoded frame as an H.264 byte stream (the header has the SPS/PPS on keyframes, as webrtc sends it)."""
  return bytes(header) + bytes(data)


class Stream:
  """Per viewer: the hardware encoder's frames from the first keyframe on."""
  def __init__(self, sock_factory, request_keyframe=lambda: None, recv=None):
    self.sock = sock_factory()
    self.request_keyframe = request_keyframe
    self.recv = recv  # messaging.recv_one_or_none (tests pass their own)
    self.started = False

  def chunks(self, should_stop=lambda: False):
    if self.recv is None:
      import openpilot.cereal.messaging as messaging
      self.recv = messaging.recv_one_or_none
    self.request_keyframe()
    asked = time.monotonic()
    while not should_stop():
      msg = self.recv(self.sock)
      if msg is None:
        time.sleep(0.005)
        if not self.started and time.monotonic() - asked > 2.0:  # no keyframe yet: ask again
          self.request_keyframe()
          asked = time.monotonic()
        continue
      ed = getattr(msg, msg.which())
      if not self.started:
        if not (ed.idx.flags & KEYFRAME):
          continue
        self.started = True
      yield frame_bytes(ed.header, ed.data)


def make_handler(new_stream, viewers: list):
  class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
      pass

    def do_GET(self):
      if self.path.split("?")[0] == "/":
        body = ("comma webcam: the driver camera.\nOBS: Media Source, uncheck Local File, Input " +
                f"{stream_url(local_ip())}, Input Format h264; then Start Virtual Camera.\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return
      if self.path.split("?")[0] != PATH:
        self.send_error(404)
        return
      self.send_response(200)
      self.send_header("Content-Type", "video/h264")
      self.send_header("Cache-Control", "no-cache")
      self.end_headers()
      viewers.append(self.client_address[0])
      try:
        for chunk in new_stream().chunks():
          self.wfile.write(chunk)
      except (BrokenPipeError, ConnectionResetError, OSError):
        pass
      finally:
        viewers.remove(self.client_address[0])
  return Handler


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
  daemon_threads = True
  allow_reuse_address = True


def write_status(state: str, viewers: int = 0) -> None:
  try:
    with open(STATUS, "w") as f:
      json.dump({"t": time.monotonic(), "state": state, "url": stream_url(local_ip()), "viewers": viewers}, f)
  except OSError:
    pass


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  params = Params()
  stop = threading.Event()
  signal.signal(signal.SIGTERM, lambda *_: stop.set())

  viewers: list = []
  def new_stream():
    return Stream(lambda: messaging.sub_sock(SERVICE, conflate=False),
                  lambda: params.put_bool("LivestreamRequestKeyframe", True))
  server = None
  while server is None and not stop.is_set():
    try:
      server = Server(("0.0.0.0", PORT), make_handler(new_stream, viewers))
    except OSError as e:
      cloudlog.warning(f"webcam: port {PORT} busy: {e}")
      write_status("error")
      stop.wait(2.0)
  if server is None:
    return
  cloudlog.event("webcam: ready", url=stream_url(local_ip()))
  threading.Thread(target=server.serve_forever, daemon=True).start()
  try:
    while not stop.is_set():
      write_status("ready" if local_ip() else "no_wifi", len(viewers))
      stop.wait(1.0)
  except KeyboardInterrupt:
    pass
  finally:
    server.shutdown()
    write_status("off")


if __name__ == "__main__":
  main()
