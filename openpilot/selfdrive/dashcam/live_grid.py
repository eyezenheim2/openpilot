"""comma connect's live view at home: the "road" camera shows every camera in one picture.

At home (HomeOnroadActive: smart camera mode, onroad at home; no car), connect's live view on ROAD (which asks the comma
for "wideRoad"; "road" too) takes its frames from here (webrtcd's track, system/webrtc/device/video.py) instead of the
camera's live encoder: the road, wide and driver cameras plus each recording USB camera (usb_share.py), laid out like the uploaded
sentry minutes (sentry_grid.ConnectGrid: 2 x 2, 3 x 2 or 4 x 2) at 1052 x 660, 10 fps, H.264 made here with PyAV.
CABIN (the driver camera), and anything on a real drive, stay comma's own.

Made for WebRTC: constrained baseline (what the live view offers), no B-frames, a keyframe every second with its
SPS / PPS, 4-byte start codes. About a third of a core while someone watches; nothing otherwise (the thread runs only
while the track uses it).
"""
import collections
import threading
import time

FPS = 10
WIDTH, HEIGHT = 1052, 660
CODEC = {'preset': 'ultrafast', 'tune': 'zerolatency', 'profile': 'baseline', 'crf': '28', 'maxrate': '1500k',
         'bufsize': '1500k', 'g': str(FPS), 'bf': '0', 'x264-params': f'keyint={FPS}:min-keyint={FPS}:repeat-headers=1'}


def home(params) -> bool:
  try:
    return params.get_bool("HomeOnroadActive")
  except Exception:
    return False


def long_start_codes(data: bytes) -> bytes:
  """Every NAL unit with a 4-byte start code (the live view's packetizer splits on 00 00 00 01)."""
  out, i, n = bytearray(), 0, len(data)
  while i < n:
    if data.startswith(b'\x00\x00\x00\x01', i):
      out += b'\x00\x00\x00\x01'
      i += 4
    elif data.startswith(b'\x00\x00\x01', i):
      out += b'\x00\x00\x00\x01'
      i += 3
    else:
      j = data.find(b'\x00\x00\x01', i)
      if j < 0:
        out += data[i:]
        break
      if j > i and data[j - 1] == 0:
        j -= 1  # the 4-byte start code's leading zero
      out += data[i:j]
      i = j
  return bytes(out)


class H264Encoder:
  """Grid frames (Y, U, V planes) -> H.264 access units for WebRTC."""
  def __init__(self, av, width: int = WIDTH, height: int = HEIGHT):
    from fractions import Fraction
    self.av = av
    self.ctx = av.CodecContext.create('libx264', 'w')
    self.ctx.width, self.ctx.height, self.ctx.pix_fmt = width, height, 'yuv420p'
    self.ctx.time_base = Fraction(1, FPS)
    self.ctx.framerate = Fraction(FPS, 1)
    self.ctx.options = dict(CODEC)
    self.ctx.thread_count = 1
    self.n = 0

  def encode(self, planes) -> list[bytes]:
    from openpilot.selfdrive.dashcam.sentry_grid import video_frame
    f = video_frame(self.av, planes)
    f.pts = self.n
    self.n += 1
    return [long_start_codes(bytes(p)) for p in self.ctx.encode(f)]


class LiveGrid:
  """A thread making the grid's H.264 while it's in use: start(), then frames() pops what's ready; stop() ends it."""
  def __init__(self, cameras=None, av=None, usb=None, clock=time.time):  # noqa: TID251  the clock square
    self.cameras_factory, self.av, self.usb, self.clock = cameras, av, usb, clock
    self.q: collections.deque[bytes] = collections.deque(maxlen=FPS * 2)
    self._stop = threading.Event()
    self._thread: threading.Thread | None = None
    self.error: str | None = None

  @property
  def running(self) -> bool:
    return self._thread is not None and self._thread.is_alive()

  def start(self) -> None:
    if self.running:
      return
    self._stop.clear()
    self._thread = threading.Thread(target=self._run, name="live_grid", daemon=True)
    self._thread.start()

  def stop(self) -> None:
    self._stop.set()

  def frames(self) -> list[bytes]:
    out = []
    while self.q:
      out.append(self.q.popleft())
    return out

  def _run(self) -> None:
    from openpilot.selfdrive.dashcam import sentry_grid, usb_share
    try:
      av = self.av
      if av is None:
        from openpilot.selfdrive.dashcam import small
        av = small._av()
      if self.cameras_factory is None:
        from openpilot.selfdrive.dashcam.sentry_rec import _cameras
        cams = _cameras()
      else:
        cams = self.cameras_factory()
      usb = self.usb or usb_share.fresh
      grid, connect = sentry_grid.Grid(), sentry_grid.ConnectGrid(WIDTH, HEIGHT)
      enc = H264Encoder(av)
    except Exception as e:  # no PyAV / libx264: the track goes back to the road camera
      self.error = str(e)
      return
    next_t, next_want = time.monotonic(), 0.0
    while not self._stop.is_set():
      t = time.monotonic()
      if t < next_t:
        time.sleep(next_t - t)
        continue
      next_t = max(next_t + 1 / FPS, t)
      if t >= next_want:
        usb_share.want()  # blindspotd: the USB cameras' frames, please
        next_want = t + 1.0
      for i, c in cams.items():
        try:
          if not c.is_connected() and not c.connect(False):
            continue
          buf = c.recv(timeout_ms=0)
          if buf is not None:
            grid.put(i, buf)
        except Exception:
          continue
      grid.clock(self.clock())
      try:
        for au in enc.encode(connect.compose(grid, usb())):
          self.q.append(au)
      except Exception as e:
        self.error = str(e)
        return
