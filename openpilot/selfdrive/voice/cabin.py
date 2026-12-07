"""The cabin's sound, recorded for the qcamera overlay videos while the assistant was told to record (VOICE_DESIGN.md).

The recorder writes one WAV a minute (16 kHz mono) named by when it starts: cabin_<logMonoTime ns>_<unix s>.wav. The
overlay finds the ones in its minutes by the drive's log time (the same clock), checked against the time of day when
both are known (another boot can reuse the same log times), and mixes them under the narrator's voice.
"""
import re
import time
import wave
from pathlib import Path

import numpy as np

RATE = 16000
CHUNK_S = 60.0
KEEP_DAYS = 7
NAME_RE = re.compile(r'^cabin_(\d+)_(\d+)\.wav$')
WALL_TOLERANCE_S = 300.0  # a chunk's time of day must be this close to the video's, when both are known
GAIN = 4.0  # the USB-C mic is quiet (peaks ~7% of full scale): brought up for the video, clipped at full scale


def cabin_dir() -> Path:
  from openpilot.selfdrive.dashcam import storage
  return storage.INTERNAL_DIR / 'cabin'


class CabinRecorder:
  def __init__(self, out_dir: Path | None = None, clock=time.time):
    self.dir = out_dir
    self.clock = clock
    self.on = False
    self._w: wave.Wave_write | None = None
    self._start_ns = 0
    self._frames = 0

  def start(self) -> None:
    self.on = True

  def stop(self) -> None:
    self.on = False
    self._close()

  def add(self, mono_ns: int, pcm: bytes) -> None:
    """One block of the mic's audio (int16, 16 kHz) logged at mono_ns."""
    if not self.on or not pcm:
      return
    if self._w is not None and self._frames >= CHUNK_S * RATE:
      self._close()
    if self._w is None:
      d = self.dir or cabin_dir()
      d.mkdir(parents=True, exist_ok=True)
      n = len(pcm) // 2
      self._start_ns = int(mono_ns - n * 1e9 / RATE)  # the block ends at its log time
      self._w = wave.open(str(d / f"cabin_{self._start_ns}_{int(self.clock())}.wav"), 'wb')
      self._w.setnchannels(1)
      self._w.setsampwidth(2)
      self._w.setframerate(RATE)
      self._frames = 0
    self._w.writeframes(pcm)
    self._frames += len(pcm) // 2

  def _close(self) -> None:
    if self._w is not None:
      try:
        self._w.close()
      except Exception:
        pass
      self._w = None


def clean_old(d: Path | None = None, now: float | None = None) -> None:
  d = d or cabin_dir()
  now = time.time() if now is None else now
  try:
    for p in d.iterdir():
      m = NAME_RE.match(p.name)
      if m and now - int(m.group(2)) > KEEP_DAYS * 86400:
        p.unlink(missing_ok=True)
  except OSError:
    pass


def read_chunk(p: Path) -> np.ndarray:
  """The samples (float32), by the file's size: a chunk cut off by a power loss still reads."""
  raw = p.read_bytes()
  data = raw[44:] if raw[:4] == b'RIFF' else raw
  return np.frombuffer(data[:len(data) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0


def chunks(d: Path | None = None) -> list[tuple[int, int, Path]]:
  """(start logMonoTime ns, unix s, path) of the recorded chunks."""
  d = d or cabin_dir()
  out = []
  try:
    for p in d.iterdir():
      m = NAME_RE.match(p.name)
      if m:
        out.append((int(m.group(1)), int(m.group(2)), p))
  except OSError:
    pass
  return sorted(out)


def cabin_track(parts: list[tuple[int, list[int], float | None]], seconds: float, rate: int,
                d: Path | None = None) -> np.ndarray | None:
  """The cabin's sound for a video: parts are (its first frame in the video, its frames' log times, GPS offset of log
  time to unix time or None). None when nothing was recorded in these minutes."""
  import bisect
  found = chunks(d)
  if not found or seconds <= 0:
    return None
  out = np.zeros(int(seconds * rate), np.float32)
  fps = 20.0
  any_ = False
  for base, frame_times, gps_offset in parts:
    if not frame_times:
      continue
    lo, hi = frame_times[0], frame_times[-1]
    for start_ns, unix_s, p in found:
      try:
        x = read_chunk(p)
      except OSError:
        continue
      end_ns = start_ns + int(len(x) * 1e9 / RATE)
      if end_ns < lo or start_ns > hi:
        continue
      if gps_offset is not None and abs(start_ns / 1e9 + gps_offset - unix_s) > WALL_TOLERANCE_S:
        continue  # the same log times from another boot
      # each frame's slice of the chunk, placed at that frame's spot in the video
      for k, ft in enumerate(frame_times):
        a_ns = ft
        b_ns = frame_times[k + 1] if k + 1 < len(frame_times) else ft + int(1e9 / fps)
        if b_ns <= start_ns or a_ns >= end_ns:
          continue
        i0 = max(0, int((a_ns - start_ns) * RATE / 1e9))
        i1 = min(len(x), int((b_ns - start_ns) * RATE / 1e9))
        if i1 <= i0:
          continue
        seg = x[i0:i1]
        o0 = int((base + k) / fps * rate)
        n = int(round(len(seg) * rate / RATE))
        if n <= 0 or o0 >= len(out):
          continue
        res = np.interp(np.linspace(0, len(seg) - 1, n), np.arange(len(seg)), seg) if len(seg) > 1 else np.repeat(seg, n)
        n = min(n, len(out) - o0)
        out[o0:o0 + n] += res[:n] * GAIN
        any_ = True
  if not any_:
    return None
  return np.clip(out, -1.0, 1.0)


def has_cabin(parts: list[tuple[int, list[int], float | None]], d: Path | None = None) -> bool:
  """Whether any recorded chunk falls in these minutes (cheap: no audio read)."""
  found = chunks(d)
  for _, frame_times, _ in parts:
    if frame_times:
      lo, hi = frame_times[0], frame_times[-1]
      if any(start_ns <= hi and start_ns + CHUNK_S * 1.2e9 >= lo for start_ns, _, _ in found):
        return True
  return False
