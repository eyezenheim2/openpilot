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
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler

PORT = 8090
PATH = "/cam.h264"
MIC_PATH = "/mic.wav"
MIC_SERVICE = "rawAudioData"  # micd: 16 kHz mono int16 (the built-in mic while the webcam is on)
MIC_RATE = 16000
SERVICE = "livestreamCabinEncodeData"
KEYFRAME = 0x8  # V4L2_BUF_FLAG_KEYFRAME (system/webrtc/device/video.py)
STATUS = "/dev/shm/webcam.json"
STALL_S = 5.0  # no frame from the live encoder this long: it's restarted
RESTART_GAP_S = 15.0  # at least this long between restarts
MAX_RESTARTS = 3  # then the screen says to reboot (the camera itself is stuck)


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


def wav_header(rate: int = MIC_RATE) -> bytes:
  """A WAV header for a stream with no end (the sizes set to the most there can be): players start right away."""
  import struct
  big = 0xFFFFFFFF
  return (b"RIFF" + struct.pack("<I", big) + b"WAVE" + b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) +
          b"data" + struct.pack("<I", big - 36))


def mic_chunks(sock, recv, should_stop=lambda: False):
  """The mic's sound as it comes (rawAudioData blocks), after the WAV header."""
  yield wav_header()
  while not should_stop():
    msg = recv(sock)
    if msg is None:
      time.sleep(0.005)
      continue
    yield bytes(msg.rawAudioData.data)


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


def make_handler(new_stream, viewers: list, new_mic=None):
  class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
      pass

    def do_GET(self):
      if self.path.split("?")[0] == "/":
        body = ("comma webcam: the driver camera.\nOBS: Media Source, uncheck Local File, Input " +
                f"{stream_url(local_ip())}, Input Format h264; then Start Virtual Camera.\n" +
                f"The comma's mic: another Media Source, Input {stream_url(local_ip())[:-len(PATH)]}{MIC_PATH}.\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return
      if self.path.split("?")[0] == MIC_PATH and new_mic is not None:
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
          for chunk in new_mic():
            self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
          pass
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


class Watchdog:
  """Notices when the live encoder sends no frames (it started before the camera was ready, as once after many onroad
  cycles) and restarts it: the manager starts it again by itself. After MAX_RESTARTS without frames, gives up."""
  def __init__(self, now: float, restart=None):
    self.last_frame = now
    self.last_restart = now
    self.restarts = 0
    self.restart = restart or (lambda: subprocess.run(["pkill", "-f", "encoderd --stream"], check=False))

  def update(self, now: float, frames: int) -> str:
    """Frames seen since the last call -> "ok", "restarting" or "stuck"."""
    if frames:
      self.last_frame, self.restarts = now, 0
      return "ok"
    if now - self.last_frame < STALL_S:
      return "ok"
    if self.restarts >= MAX_RESTARTS:
      return "stuck"
    if now - self.last_restart >= RESTART_GAP_S or self.restarts == 0:
      self.restart()
      self.restarts += 1
      self.last_restart = now
    return "restarting"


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
      server = Server(("0.0.0.0", PORT), make_handler(new_stream, viewers,
                                                      lambda: mic_chunks(messaging.sub_sock(MIC_SERVICE, conflate=False),
                                                                         messaging.recv_one_or_none)))
    except OSError as e:
      cloudlog.warning(f"webcam: port {PORT} busy: {e}")
      write_status("error")
      stop.wait(2.0)
  if server is None:
    return
  cloudlog.event("webcam: ready", url=stream_url(local_ip()))
  threading.Thread(target=server.serve_forever, daemon=True).start()
  watch_sock = messaging.sub_sock(SERVICE, conflate=False)
  dog = Watchdog(time.monotonic())
  try:
    while not stop.is_set():
      video = dog.update(time.monotonic(), len(messaging.drain_sock_raw(watch_sock)))
      if video == "restarting" and dog.restarts == 1:
        cloudlog.warning("webcam: no frames from the live encoder, restarting it")
      if not local_ip():
        state = "no_wifi"
      elif video == "stuck":
        state = "no_video"
      else:
        state = "ready" if video == "ok" else "restarting"
      write_status(state, len(viewers))
      stop.wait(1.0)
  except KeyboardInterrupt:
    pass
  finally:
    server.shutdown()
    write_status("off")


if __name__ == "__main__":
  main()
