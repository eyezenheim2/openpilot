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


def test_audio_keeps_up_with_silence():
  class St(G.Streamer):
    def __init__(self):  # no connection: just the clock
      self.t0, self.samples = 0.0, 0
  s = St()
  assert s.audio_behind(0.1) == 0  # within MIC_PAD_S
  assert s.audio_behind(1.0) == G.MIC_RATE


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
          else:
            got["a"] += f.samples
    except av.error.OSError:
      pass  # the stream ended
  th = threading.Thread(target=server, daemon=True)
  th.start()
  time.sleep(0.5)
  st, comp = G.Streamer(url, av), G.Composer()
  for k in range(30):
    t = k / G.FPS
    st.add_video(comp.compose(G.FORWARD, BUFS, [], 1765100000.0 + t), t)
    st.add_audio(np.zeros(G.MIC_RATE // G.FPS, np.int16))
  st.close()
  th.join(10)
  assert got["v"] >= 25 and got["size"] == (G.W, G.H) and got["a"] > G.AUDIO_RATE  # pictures and sound arrive
