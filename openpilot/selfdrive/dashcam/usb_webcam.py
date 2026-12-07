#!/usr/bin/env python3
"""USB webcam (UsbWebcam, at home): the driver camera to a computer over the USB-C cable.

AGNOS's kernel has no USB camera (UVC) gadget, but it has USB networking (NCM), the same one its ADB setup uses
(/usr/comma/set_adb.sh). So plugged into a computer, the comma shows up as a USB network adapter; this gives the
computer an address (dnsmasq), and streams the driver camera as H.264 (the hardware encoder's live stream,
livestreamCabinEncodeData, made by stream_encoderd) at:

  http://192.168.47.1:8090/cam.h264

OBS opens it (Media Source, input format h264) and its Virtual Camera makes it a webcam for Zoom, Teams, etc.
Only the cable's network is served (nothing on Wi-Fi). Run by the manager only at home with UsbWebcam on; on exit
it unbinds the gadget again (unless ADB is using it).
"""
import json
import signal
import socketserver
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler

CONFIG = "/config"
GADGET = f"{CONFIG}/usb_gadget/g1"  # set_adb.sh's gadget, so ADB and this share it
UDC = "a600000.dwc3"
ADDRESS = "192.168.47.1"
PREFIX = 24
DHCP_RANGE = "192.168.47.10,192.168.47.20,255.255.255.0,12h"
PORT = 8090
PATH = "/cam.h264"
SERVICE = "livestreamCabinEncodeData"
KEYFRAME = 0x8  # V4L2_BUF_FLAG_KEYFRAME (system/webrtc/device/video.py)
DNSMASQ_PID = "/dev/shm/usb_webcam_dnsmasq.pid"
STATUS = "/dev/shm/usb_webcam.json"

SETUP = f"""
set -e
mountpoint -q {CONFIG} || {{ mkdir -p {CONFIG}; mount -t configfs none {CONFIG}; }}
mkdir -p {GADGET}/strings/0x409 {GADGET}/configs/c.1/strings/0x409 {GADGET}/functions/ncm.0
cd {GADGET}
echo 0x04D8 > idVendor
echo 0x1234 > idProduct
sed -e 's/^.*androidboot.serialno=//' -e 's/ .*$//' /proc/cmdline > strings/0x409/serialnumber
echo comma.ai > strings/0x409/manufacturer
echo "comma webcam" > strings/0x409/product
echo 250 > configs/c.1/MaxPower
[ -e configs/c.1/ncm.0 ] || ln -s functions/ncm.0 configs/c.1/
if [ -z "$(cat UDC)" ]; then
  [ -e configs/c.1/ffs.adb ] && [ -z "$(pidof adbd)" ] && rm -f configs/c.1/ffs.adb  # adb's half, with no adbd: off
  echo {UDC} > UDC
fi
cat functions/ncm.0/ifname
"""

TEARDOWN = f"""
[ -f {DNSMASQ_PID} ] && kill "$(cat {DNSMASQ_PID})" 2>/dev/null; rm -f {DNSMASQ_PID}
if [ -d {GADGET} ] && [ -n "$(cat {GADGET}/UDC)" ] && [ -z "$(pidof adbd)" ]; then echo "" > {GADGET}/UDC; fi
"""


def sudo_sh(script: str, run=subprocess.run) -> subprocess.CompletedProcess:
  return run(["sudo", "-n", "bash", "-c", script], capture_output=True, text=True, timeout=20)


def network_script(ifname: str) -> str:
  """The cable's address on the comma, and dnsmasq handing the computer one: no gateway, no DNS (the computer keeps
  its own internet; only the comma is reached this way)."""
  return f"""
ip link set {ifname} up
ip addr replace {ADDRESS}/{PREFIX} dev {ifname}
[ -f {DNSMASQ_PID} ] && kill "$(cat {DNSMASQ_PID})" 2>/dev/null
dnsmasq --interface={ifname} --bind-interfaces --except-interface=lo --port=0 --no-resolv --no-hosts \\
  --dhcp-range={DHCP_RANGE} --dhcp-option=3 --dhcp-option=6 --dhcp-authoritative \\
  --dhcp-leasefile=/dev/shm/usb_webcam.leases --pid-file={DNSMASQ_PID}
"""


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
                f"http://{ADDRESS}:{PORT}{PATH}, Input Format h264; then Start Virtual Camera.\n").encode()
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
      json.dump({"t": time.monotonic(), "state": state, "url": f"http://{ADDRESS}:{PORT}{PATH}", "viewers": viewers}, f)
  except OSError:
    pass


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  params = Params()
  stop = threading.Event()
  signal.signal(signal.SIGTERM, lambda *_: stop.set())

  r = sudo_sh(SETUP)
  ifname = (r.stdout.strip().splitlines() or [""])[-1]
  if r.returncode != 0 or not ifname:
    cloudlog.error(f"usb_webcam: gadget setup failed: {r.stderr.strip()[-300:]}")
    write_status("error")
    stop.wait(5)
    return
  n = sudo_sh(network_script(ifname))
  if n.returncode != 0:
    cloudlog.error(f"usb_webcam: network setup failed: {n.stderr.strip()[-300:]}")
  cloudlog.event("usb_webcam: ready", ifname=ifname, url=f"http://{ADDRESS}:{PORT}{PATH}")

  viewers: list = []
  def new_stream():
    return Stream(lambda: messaging.sub_sock(SERVICE, conflate=False),
                  lambda: params.put_bool("LivestreamRequestKeyframe", True))
  server = None
  for _ in range(30):  # the address may take a moment to come up
    try:
      server = Server((ADDRESS, PORT), make_handler(new_stream, viewers))
      break
    except OSError:
      if stop.wait(1.0):
        break
  try:
    if server is not None:
      threading.Thread(target=server.serve_forever, daemon=True).start()
    while not stop.is_set():
      write_status("ready" if server is not None else "error", len(viewers))
      stop.wait(1.0)
  except KeyboardInterrupt:
    pass
  finally:
    if server is not None:
      server.shutdown()
    sudo_sh(TEARDOWN)
    write_status("off")


if __name__ == "__main__":
  main()
