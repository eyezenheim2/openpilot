import threading
import time

import numpy as np

from openpilot.selfdrive.dashcam import go_live as G, sentry_grid as g


class Buf:
  def __init__(self, w, h, stride, val):
    self.width, self.height, self.stride, self.uv_offset = w, h, stride, stride * h
    self.data = np.full(stride * h * 3 // 2, val, np.uint8)


BUFS = {g.ROAD: Buf(1928, 1208, 2048, 200), g.WIDE: Buf(1344, 760, 1408, 120), g.DRIVER: Buf(1344, 760, 1408, 60)}


def test_stream_url():
  assert G.stream_url(None) is None and G.stream_url("  ") is None
  assert G.stream_url("abcd-1234") == "rtmp://a.rtmp.youtube.com/live2/abcd-1234"
  assert G.stream_url("rtmps://example.test/live/k") == "rtmps://example.test/live/k"


def test_layouts():
  c = G.Composer()
  y, _, _ = c.compose(G.FORWARD, BUFS, [], 1765100000.0)
  assert y.shape == (G.H, G.W)
  ix, iy = G.W - G.INSET_PAD - G.INSET_W // 2, G.H - G.INSET_PAD - G.INSET_H // 2
  assert y[200, 600] == 200 and y[iy, ix] == 60  # the road, you in the corner
  y, _, _ = c.compose(G.SELFIE, BUFS, [], 1765100000.0)
  assert y[360, 640] == 60
  y, _, _ = c.compose(G.GRID, BUFS, [], 1765100000.0)
  assert y.shape == (G.H, G.W)


def test_sound_runs_on_the_video_clock():
  assert G.audio_target(G.FPS) == G.MIC_RATE  # a second of frames, a second of sound
  assert G.audio_behind(0, 0) == 0  # no video yet
  assert G.audio_behind(3, 0) == 0  # 0.1 s: within MIC_PAD_S
  assert G.audio_behind(G.FPS, 0) == G.MIC_RATE  # no mic for a second: a second of silence
  assert G.audio_behind(G.FPS, G.MIC_RATE) == 0
  assert not G.audio_ahead(G.FPS, G.MIC_RATE + 100)
  assert G.audio_ahead(G.FPS, 2 * G.MIC_RATE)  # the video fell a second behind: drop sound until it catches up


def test_sender_runs_with_signals_blocked_and_reports_errors():
  import signal
  seen = {}

  class Fake:
    def __init__(self, url, av):
      seen["blocked"] = signal.SIGUSR2 in signal.pthread_sigmask(signal.SIG_BLOCK, [])
      self.frames = 0

    def add_video(self, planes, t):
      self.frames += 1
      if self.frames == 3:
        raise ConnectionResetError("dropped")

    def add_audio(self, pcm):
      pass

    def close(self):
      seen["closed"] = True
  s = G.Sender("rtmp://x", None, streamer=Fake)
  s.start()
  for k in range(5):
    s.put(("v", None, k))
    s.put(("a", np.zeros(10, np.int16)))
  s.join(5)
  assert seen["blocked"] and seen["closed"]  # openpilot's wake-up signals never reach the network thread
  assert isinstance(s.error, ConnectionResetError) and s.frames == 2


def test_streams_to_an_rtmp_server():
  import av
  url = "rtmp://127.0.0.1:19351/live2/test"
  got = {"v": 0, "a": 0, "size": None}

  def server():
    try:
      c = av.open(url, "r", format="flv", options={"listen": "1"}, timeout=20)
      for pkt in c.demux():
        for f in pkt.decode():
          if isinstance(f, av.VideoFrame):
            got["v"] += 1
            got["size"] = (f.width, f.height)
            got.setdefault("first", f.time)
            got["last"] = f.time
          else:
            got["a"] += f.samples
    except av.error.OSError:
      pass  # the stream ended
  th = threading.Thread(target=server, daemon=True)
  th.start()
  time.sleep(0.5)
  st, comp = G.Streamer(url, av), G.Composer()
  for k in range(45):
    st.add_video(comp.compose(G.FORWARD, BUFS, [], 1765100000.0 + k / G.FPS), k)
    st.add_audio(np.zeros(G.MIC_RATE // G.FPS, np.int16))
  st.close()
  th.join(10)
  assert got["v"] >= 40 and got["size"] == (G.W, G.H) and got["a"] > G.AUDIO_RATE  # pictures and sound arrive
  rate = (got["v"] - 1) / (got["last"] - got["first"])
  assert abs(rate - G.FPS) < 0.5  # an exact frame rate, as YouTube wants (FLV keeps whole ms: 33 or 34 ms apart)
