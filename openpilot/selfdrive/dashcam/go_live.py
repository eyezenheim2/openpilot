#!/usr/bin/env python3
"""Go live on YouTube straight from the comma: walking around (on a power bank) or parked, never on a drive.

On with GoLive ("Hey comma, go live", or sunnylink), only while the comma is onroad at home (HomeOnroadActive: no
car harness, no ignition; GoLive itself turns that on, like smart camera mode). Off again after a reboot.
The stream key: YouTubeStreamKey (YouTube Studio -> Go live -> Stream -> Stream key), set over SSH:

  python3 -c "from openpilot.common.params import Params; Params().put('YouTubeStreamKey', 'xxxx-xxxx-xxxx-xxxx-xxxx')"

What viewers see (GoLiveLayout, "Hey comma, forward view / grid view / selfie view"):
  0 forward: the road camera full frame, you (the driver camera) in the bottom right corner (the IRL look)
  1 grid:    every camera side by side, the USB ones too (sentry_grid.ConnectGrid), like comma connect
  2 selfie:  just the driver camera
1280 x 720, 20 fps, H.264 about 2.5 Mbps (keyframe every 2 s) + the mic as AAC 48 kHz (the USB-C mic, else the comma's),
silence when there's none. ~1.1 GB an hour of the phone's data. If the connection drops it tries again (2 s, 4 s, ...
up to 30 s). The screen's red light shows LIVE (selfdrive/ui/rec_light.py). /dev/shm/golive_status.json: its state.
"""
import json
import os
import signal
import time
from fractions import Fraction
from pathlib import Path

import numpy as np

PARAM, KEY_PARAM, LAYOUT_PARAM = "GoLive", "YouTubeStreamKey", "GoLiveLayout"
INGEST = "rtmp://a.rtmp.youtube.com/live2/"
W, H, FPS = 1280, 720, 20
VIDEO_BITRATE, AUDIO_BITRATE, AUDIO_RATE, MIC_RATE = 2_500_000, 128_000, 48_000, 16_000
CODEC = {'preset': 'ultrafast', 'tune': 'zerolatency', 'maxrate': '2500k', 'bufsize': '5000k', 'g': str(FPS * 2),
         'keyint_min': str(FPS * 2)}
FORWARD, GRID, SELFIE = 0, 1, 2
LAYOUTS = {FORWARD: "forward", GRID: "grid", SELFIE: "selfie"}
INSET_W, INSET_H, INSET_PAD = 352, 220, 16  # you, in the forward view's corner
STATUS = Path('/dev/shm/golive_status.json')
RETRY_S = (2, 4, 8, 15, 30)
MIC_PAD_S = 0.3  # no mic for this long: silence fills in (YouTube wants the sound to keep going)


def stream_url(key: str | None) -> str | None:
  key = (key or "").strip()
  if not key:
    return None
  return key if key.startswith(("rtmp://", "rtmps://")) else INGEST + key


class Frame:
  """One 1280 x 720 picture, video-level YUV 4:2:0, built from camerad's buffers (sentry_grid.Shrinker)."""
  def __init__(self, w: int = W, h: int = H):
    from openpilot.selfdrive.dashcam import sentry_grid as g
    self.g, self.w, self.h = g, w, h
    self.y = np.full((h, w), g.BLACK_Y, np.uint8)
    self.u = np.full((h // 2, w // 2), g.GREY_C, np.uint8)
    self.v = np.full((h // 2, w // 2), g.GREY_C, np.uint8)
    self.shrinkers: dict = {}

  def clear(self, x=0, y=0, w=None, h=None) -> None:
    w, h = w or self.w, h or self.h
    self.y[y:y + h, x:x + w] = self.g.BLACK_Y
    self.u[y // 2:(y + h) // 2, x // 2:(x + w) // 2] = self.g.GREY_C
    self.v[y // 2:(y + h) // 2, x // 2:(x + w) // 2] = self.g.GREY_C

  def place(self, buf, x: int, y: int, tw: int, th: int) -> None:
    """buf (a VisionBuf) fitted in the tw x th box at x, y."""
    key = (buf.width, buf.height, buf.stride, buf.uv_offset, tw, th)
    s = self.shrinkers.get(key)
    if s is None:
      s = self.shrinkers[key] = self.g.Shrinker(buf.width, buf.height, buf.stride, buf.uv_offset, tw, th)
    py, pu, pv = s(buf.data)
    x, y = x + s.x, y + s.y
    self.y[y:y + py.shape[0], x:x + py.shape[1]] = py
    self.u[y // 2:y // 2 + pu.shape[0], x // 2:x // 2 + pu.shape[1]] = pu
    self.v[y // 2:y // 2 + pv.shape[0], x // 2:x // 2 + pv.shape[1]] = pv

  def planes(self):
    return self.y, self.u, self.v


class Composer:
  """The picture for each layout from the newest frames: {sentry_grid.ROAD/WIDE/DRIVER: VisionBuf}."""
  def __init__(self):
    from openpilot.selfdrive.dashcam import sentry_grid as g
    self.g = g
    self.frame = Frame()
    self.grid, self.connect = g.Grid("LIVE"), g.ConnectGrid(W, H)
    self.layout = None

  def compose(self, layout: int, bufs: dict, usb: list, now_wall: float):
    g, f = self.g, self.frame
    if layout != self.layout:
      f.clear()
      self.layout = layout
    if layout == GRID:
      for i, b in bufs.items():
        self.grid.put(i, b)
      self.grid.clock(now_wall)
      return self.connect.compose(self.grid, usb)
    if layout == SELFIE:
      if g.DRIVER in bufs:
        f.place(bufs[g.DRIVER], 0, 0, W, H)
      return f.planes()
    # forward: the road camera, you in the corner (its box redrawn over the road each frame)
    if g.ROAD in bufs:
      f.place(bufs[g.ROAD], 0, 0, W, H)
    if g.DRIVER in bufs:
      x, y = W - INSET_W - INSET_PAD, H - INSET_H - INSET_PAD
      f.clear(x - 2, y - 2, INSET_W + 4, INSET_H + 4)
      f.y[y - 2:y + INSET_H + 2, x - 2:x + INSET_W + 2] = 200  # a light frame around you
      f.clear(x, y, INSET_W, INSET_H)
      f.place(bufs[g.DRIVER], x, y, INSET_W, INSET_H)
    return f.planes()


class Streamer:
  """H.264 + AAC to an RTMP url (FLV). add_video(planes, t) and add_audio(int16 samples at 16 kHz); close()."""
  def __init__(self, url: str, av, w: int = W, h: int = H):
    self.av = av
    self.c = av.open(url, 'w', format='flv', timeout=10)
    self.vs = self.c.add_stream('libx264', rate=FPS, options=dict(CODEC))
    self.vs.width, self.vs.height, self.vs.pix_fmt = w, h, 'yuv420p'
    self.vs.bit_rate = VIDEO_BITRATE
    self.vs.codec_context.thread_count = 2
    self.vs.codec_context.time_base = Fraction(1, 1000)
    self.as_ = self.c.add_stream('aac', rate=AUDIO_RATE, layout='mono')
    self.as_.bit_rate = AUDIO_BITRATE
    self.resampler = av.AudioResampler(format='fltp', layout='mono', rate=AUDIO_RATE)
    self.t0: float | None = None
    self.last_ms = -1
    self.samples = 0  # mic samples sent (16 kHz)
    self.frames = 0

  def add_video(self, planes, t: float) -> None:
    from openpilot.selfdrive.dashcam.sentry_grid import video_frame
    self.t0 = t if self.t0 is None else self.t0
    ms = int((t - self.t0) * 1000)
    if ms <= self.last_ms:
      return
    f = video_frame(self.av, planes)
    f.pts, f.time_base = ms, Fraction(1, 1000)
    self.c.mux(self.vs.encode(f))
    self.last_ms = ms
    self.frames += 1

  def add_audio(self, pcm: np.ndarray) -> None:
    if len(pcm) == 0:
      return
    af = self.av.AudioFrame.from_ndarray(np.ascontiguousarray(pcm, dtype=np.int16).reshape(1, -1), format='s16',
                                         layout='mono')
    af.sample_rate, af.pts, af.time_base = MIC_RATE, self.samples, Fraction(1, MIC_RATE)
    self.samples += len(pcm)
    for rf in self.resampler.resample(af):
      self.c.mux(self.as_.encode(rf))

  def audio_behind(self, t: float) -> int:
    """Mic samples missing to keep up with the video's clock (silence to send), 0 if none."""
    if self.t0 is None:
      return 0
    want = int((t - self.t0) * MIC_RATE)
    return want - self.samples if want - self.samples > MIC_PAD_S * MIC_RATE else 0

  def close(self) -> None:
    try:
      self.c.mux(self.vs.encode(None))
      for rf in self.resampler.resample(None):
        self.c.mux(self.as_.encode(rf))
      self.c.mux(self.as_.encode(None))
    except Exception:
      pass
    finally:
      self.c.close()


def write_status(state: str, **extra) -> None:
  try:
    tmp = STATUS.with_suffix('.tmp')
    tmp.write_text(json.dumps({"state": state, "time": time.time(), **extra}))  # noqa: TID251
    os.replace(tmp, STATUS)
  except OSError:
    pass


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.dashcam import small, usb_share
  from openpilot.selfdrive.dashcam.sentry_rec import _cameras

  stop = []
  signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
  try:
    os.nice(5)  # behind the screen and the cameras; the stream can drop a frame
  except OSError:
    pass
  params = Params()
  url = stream_url(params.get(KEY_PARAM))
  if url is None:
    write_status("no_key")
    cloudlog.warning("golive: no YouTubeStreamKey")
    while not stop:
      time.sleep(1)
      url = stream_url(params.get(KEY_PARAM))
      if url:
        break
  if not small.have_encoder():
    write_status("no_encoder")
    cloudlog.warning("golive: no PyAV with libx264")
    while not stop:
      time.sleep(5)
    return
  av = small._av()
  cams = _cameras()
  audio_sock = messaging.sub_sock('rawAudioData', conflate=False)
  composer = Composer()
  tries = 0
  while not stop:
    write_status("connecting", layout=LAYOUTS.get(composer.layout or 0))
    try:
      st = Streamer(url, av)
    except Exception as e:
      wait = RETRY_S[min(tries, len(RETRY_S) - 1)]
      tries += 1
      write_status("retrying", error=str(e)[:200], wait=wait)
      cloudlog.warning(f"golive: can't connect ({e}), again in {wait} s")
      time.sleep(wait)
      continue
    cloudlog.info("golive: live")
    messaging.drain_sock_raw(audio_sock)
    bufs: dict = {}
    next_frame, next_want, next_status, started = time.monotonic(), 0.0, 0.0, time.monotonic()
    layout = FORWARD
    try:
      while not stop:
        t = time.monotonic()
        if t >= next_status:
          try:
            layout = int(params.get(LAYOUT_PARAM, return_default=True) or 0)
          except (TypeError, ValueError):
            layout = FORWARD
          write_status("live", layout=LAYOUTS.get(layout, "forward"), since=time.time() - (t - started),  # noqa: TID251
                       frames=st.frames)
          next_status = t + 1.0
        if layout == GRID and t >= next_want:
          usb_share.want()
          next_want = t + 1.0
        for m in messaging.drain_sock(audio_sock):
          st.add_audio(np.frombuffer(bytes(m.rawAudioData.data), dtype=np.int16))
        if (pad := st.audio_behind(t)) > 0:
          st.add_audio(np.zeros(pad, np.int16))
        if t < next_frame:
          time.sleep(min(next_frame - t, 0.01))
          continue
        next_frame = max(next_frame + 1 / FPS, t)
        for i, c in cams.items():
          if not c.is_connected() and not c.connect(False):
            continue
          b = c.recv(timeout_ms=0)
          if b is not None:
            bufs[i] = b
        st.add_video(composer.compose(layout, bufs, usb_share.fresh() if layout == GRID else [], time.time()), t)  # noqa: TID251
        tries = 0
    except Exception as e:
      wait = RETRY_S[min(tries, len(RETRY_S) - 1)]
      tries += 1
      write_status("retrying", error=str(e)[:200], wait=wait)
      cloudlog.warning(f"golive: stream dropped ({e}), again in {wait} s")
      try:
        st.close()
      except Exception:
        pass
      time.sleep(wait)
      continue
    st.close()
  write_status("off")


if __name__ == "__main__":
  main()
