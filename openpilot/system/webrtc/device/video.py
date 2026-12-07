import asyncio
from dataclasses import dataclass
import struct
import time

from teleoprtc.tracks import TiciVideoStreamTrack

from openpilot.cereal import messaging
from openpilot.common.realtime import DT_MDL
from openpilot.common.params import Params


# v4l2 buffer flag marking an encoded keyframe (linux/videodev2.h)
V4L2_BUF_FLAG_KEYFRAME = 0x8

# arbitrary 16-byte UUID identifying openpilot frame-timing SEI messages
TIMING_SEI_UUID = bytes([
  0xa5, 0xe0, 0xc4, 0xa4, 0x5b, 0x6e, 0x4e, 0x1e,
  0x9c, 0x7e, 0x12, 0x34, 0x56, 0x78, 0x9a, 0xbc,
])
_SEI_PREFIX = b'\x00\x00\x00\x01\x06\x05\x30' + TIMING_SEI_UUID


@dataclass(frozen=True)
class EncodedVideoFrame:
  data: bytes
  pts: int

  def __bytes__(self) -> bytes:
    return self.data


class LiveStreamVideoStreamTrack(TiciVideoStreamTrack):
  camera_to_sock_mapping = {
    "driver": "livestreamCabinEncodeData",
    "wideRoad": "livestreamWideRoadEncodeData",
    "road": "livestreamNarrowRoadEncodeData",
  }

  def __init__(self, camera_type: str, video_enabled: bool = True):
    super().__init__(camera_type, DT_MDL)

    self._grid = None  # at home, "road" is every camera in one picture (selfdrive/dashcam/live_grid.py)
    self._grid_q: list[bytes] = []
    self._sock = self._make_sock(camera_type)
    self._pts = 0
    self._t0_ns = time.monotonic_ns()
    self.timing_sei_enabled = False
    self.params = Params()
    self._seen_keyframe = False
    self.video_enabled = video_enabled

  def stop(self) -> None:
    super().stop()
    self._sock = None
    self._stop_grid()

  def _stop_grid(self) -> None:
    if self._grid is not None:
      self._grid.stop()
    self._grid, self._grid_q = None, []

  def _make_sock(self, camera_type: str) -> messaging.SubSocket:
    self._stop_grid()
    if camera_type in ("road", "wideRoad"):  # connect's ROAD button asks for wideRoad
      try:
        from openpilot.selfdrive.dashcam import live_grid
        if live_grid.home(Params()):
          self._grid = live_grid.LiveGrid()
          self._grid.start()
      except Exception:
        self._grid = None
    return messaging.sub_sock(self.camera_to_sock_mapping[camera_type], conflate=True)

  def switch_camera(self, camera_type: str) -> None:
    self._sock = self._make_sock(camera_type)

  def enable(self, enabled: bool):
    self.video_enabled = enabled
    if not enabled:
      self._seen_keyframe = False

  def request_keyframe(self) -> None:
    self.params.put("LivestreamRequestKeyframe", True, block=False)

  def _build_frame_data(self, msg) -> bytes:
    encode_data = getattr(msg, msg.which())
    if not self.timing_sei_enabled:
      return encode_data.header + encode_data.data

    idx = encode_data.idx
    sei_nal = _SEI_PREFIX + struct.pack('>4d',
      (idx.timestampEof - idx.timestampSof) / 1e6,
      (msg.logMonoTime - idx.timestampEof) / 1e6,
      (time.monotonic_ns() - msg.logMonoTime) / 1e6,
      time.time() * 1000,  # noqa: TID251
    ) + b'\x80'
    return encode_data.header + sei_nal + encode_data.data

  async def _recv_grid(self):
    """The next H.264 access unit of the home grid (live_grid.py); None if it stopped (then: the road camera)."""
    while True:
      if not self.video_enabled:
        await asyncio.sleep(0.005)
        continue
      grid = self._grid
      if grid is None or (not grid.running and not self._grid_q):
        if grid is not None:
          self._grid = None  # no PyAV etc.: comma's road camera from here on
        return None
      if not self._grid_q:
        self._grid_q = grid.frames()
      if self._grid_q:
        data = self._grid_q.pop(0)
        self._pts = ((time.monotonic_ns() - self._t0_ns) * self._clock_rate) // 1_000_000_000
        return EncodedVideoFrame(data, self._pts)
      await asyncio.sleep(0.005)

  async def recv(self):
    if self._grid is not None:
      frame = await self._recv_grid()
      if frame is not None:
        return frame
      self._seen_keyframe = False

    while True:
      # while video is disabled, pause here without returning
      if not self.video_enabled:
        await asyncio.sleep(0.005)
        continue

      assert self._sock is not None
      msg = messaging.recv_one_or_none(self._sock)
      if msg is not None:
        if not self._seen_keyframe and (getattr(msg, msg.which()).idx.flags & V4L2_BUF_FLAG_KEYFRAME):
          self._seen_keyframe = True
          self.params.put("LivestreamRequestKeyframe", False, block=False)
        break
      await asyncio.sleep(0.005)

    self._pts =  ((time.monotonic_ns() - self._t0_ns) * self._clock_rate) // 1_000_000_000
    self.log_debug("track sending frame %d", self._pts)

    return EncodedVideoFrame(self._build_frame_data(msg), self._pts)
