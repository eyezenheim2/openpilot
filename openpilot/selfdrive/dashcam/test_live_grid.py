import time

import numpy as np

from openpilot.selfdrive.dashcam import live_grid, sentry_grid


class Buf:
  def __init__(self, w, h, stride, val):
    self.width, self.height, self.stride, self.uv_offset = w, h, stride, stride * h
    self.data = np.full(stride * h * 3 // 2, val, np.uint8)


class Cam:
  def __init__(self, buf):
    self.buf = buf

  def is_connected(self):
    return True

  def connect(self, blocking):
    return True

  def recv(self, timeout_ms=0):
    return self.buf


def cams():
  return {sentry_grid.ROAD: Cam(Buf(1928, 1208, 2048, 200)), sentry_grid.WIDE: Cam(Buf(1344, 760, 1408, 120)),
          sentry_grid.DRIVER: Cam(Buf(1344, 760, 1408, 60))}


def test_long_start_codes():
  assert live_grid.long_start_codes(b"\x00\x00\x01\x67ab\x00\x00\x01\x68c") == b"\x00\x00\x00\x01\x67ab\x00\x00\x00\x01\x68c"
  four = b"\x00\x00\x00\x01\x65xyz"
  assert live_grid.long_start_codes(four) == four


def test_encoder_makes_webrtc_h264():
  import av
  enc = live_grid.H264Encoder(av)
  grid, cg = sentry_grid.Grid(), sentry_grid.ConnectGrid(live_grid.WIDTH, live_grid.HEIGHT)
  for i, c in cams().items():
    grid.put(i, c.buf)
  aus = []
  for _ in range(25):
    aus += enc.encode(cg.compose(grid, []))
  assert aus and all(a.startswith(b"\x00\x00\x00\x01") for a in aus)
  first_nals = {a[4] & 0x1f for a in aus[:1]}
  assert 7 in first_nals  # starts with SPS: a browser can join right away
  keyframes = [k for k, a in enumerate(aus) if b"\x00\x00\x00\x01\x67" in a or (a[4] & 0x1f) == 7]
  assert len(keyframes) >= 3  # one a second (25 frames at 10 fps)
  dec = av.CodecContext.create('h264', 'r')
  frames = [f for a in aus for p in dec.parse(a) for f in dec.decode(p)]
  assert frames and (frames[0].width, frames[0].height) == (live_grid.WIDTH, live_grid.HEIGHT)


def test_live_grid_thread_runs_and_stops(tmp_path):
  import av
  g = live_grid.LiveGrid(cameras=cams, av=av, usb=list, clock=lambda: 1765100000.0)
  g.start()
  got = []
  t0 = time.monotonic()
  while len(got) < 5 and time.monotonic() - t0 < 10:
    got += g.frames()
    time.sleep(0.05)
  g.stop()
  time.sleep(0.3)
  assert len(got) >= 5 and g.error is None and not g.running


def test_home_only():
  class P:
    def __init__(self, v):
      self.v = v

    def get_bool(self, k):
      return self.v
  assert live_grid.home(P(True)) and not live_grid.home(P(False))
