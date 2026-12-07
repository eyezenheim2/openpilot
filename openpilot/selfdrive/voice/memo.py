"""The assistant's voice memos: "Hey comma, take a memo", then talk; it ends after 3 s of quiet once you've talked (or 2 minutes; nothing
saved if you haven't started within 8 s), and
"Hey comma, play my memo" plays the last one back. One WAV each in /data/voice/memos (16 kHz mono, the USB-C mic),
named by the time: memo_20261206_161012.wav. Nothing else is kept; "Hey comma, delete my memo" removes the last one.
"""
import time
import wave
from pathlib import Path

import numpy as np

MEMO_DIR = Path('/data/voice/memos')
RATE = 16000
START_DELAY_S = 1.0  # her chime (and its echo in the cabin) plays first: not part of the memo
QUIET_END_S = 3.0  # this long quiet after you've spoken ends the memo
NOTHING_S = 8.0  # no voice this long after the start: nothing saved
TALK_S = 0.5  # this much voice before the memo counts as started: a chime, a click or a bump isn't talking
MAX_S = 120.0
VOICE_X = 2.5  # a block this many times louder than the cabin's background counts as voice
VOICE_MIN = 60.0  # int16 RMS: never below this
FLOOR0 = 150.0


def rms(pcm: bytes) -> float:
  x = np.frombuffer(pcm, '<i2').astype(np.float64)
  return float(np.sqrt(np.mean(x * x))) if len(x) else 0.0


class MemoRecorder:
  def __init__(self, out_dir: Path = MEMO_DIR, clock=time.time):
    self.dir = out_dir
    self.clock = clock
    self.floor = FLOOR0  # the cabin's background level, learned while not recording
    self.started: float | None = None
    self.path: Path | None = None
    self._w: wave.Wave_write | None = None
    self._heard = False
    self._voice_s = 0.0
    self._last_voice = 0.0

  @property
  def recording(self) -> bool:
    return self.started is not None

  def start(self, t: float) -> None:
    self.started = t + START_DELAY_S
    self._heard = False
    self._voice_s = 0.0
    self._last_voice = self.started
    stem = time.strftime("memo_%Y%m%d_%H%M%S", time.localtime(self.clock()))
    self.path, i = self.dir / f"{stem}.wav", 2
    while self.path.exists():  # two memos in the same second: never write over one
      self.path, i = self.dir / f"{stem}_{i}.wav", i + 1

  def feed(self, pcm: bytes, t: float) -> str | None:
    """One block of the mic (int16, 16 kHz). Returns "saved" or "empty" when a memo just ended."""
    level = rms(pcm)
    if self.started is None:  # learn the background: quick to go down, slow to go up (talking doesn't count)
      self.floor = 0.9 * self.floor + 0.1 * level if level < self.floor else 0.995 * self.floor + 0.005 * level
      return None
    if t < self.started:
      return None
    if self._w is None:
      self.dir.mkdir(parents=True, exist_ok=True)
      self._w = wave.open(str(self.path), 'wb')
      self._w.setnchannels(1)
      self._w.setsampwidth(2)
      self._w.setframerate(RATE)
    self._w.writeframes(pcm)
    if level > max(self.floor * VOICE_X, VOICE_MIN):
      self._voice_s += len(pcm) / 2 / RATE
      self._last_voice = t
      if self._voice_s >= TALK_S:
        self._heard = True
    if not self._heard and t - self.started >= NOTHING_S:
      return self._finish(keep=False)
    if (self._heard and t - self._last_voice >= QUIET_END_S) or t - self.started >= MAX_S:
      return self._finish(keep=True)
    return None

  def elapsed(self, t: float) -> float:
    return max(0.0, t - self.started) if self.started is not None else 0.0

  def cancel(self) -> None:
    if self.recording:
      self._finish(keep=False)

  def _finish(self, keep: bool) -> str:
    if self._w is not None:
      self._w.close()
      self._w = None
    if not keep and self.path is not None:
      self.path.unlink(missing_ok=True)
    self.started = None
    return "saved" if keep else "empty"

  def all(self) -> list[Path]:
    """The saved memos, oldest first (not one still being recorded)."""
    try:
      return sorted(p for p in self.dir.glob('memo_*.wav') if p != self.path or not self.recording)
    except OSError:
      return []

  def last(self) -> Path | None:
    memos = self.all()
    return memos[-1] if memos else None

  def delete_last(self) -> bool:
    p = self.last()
    if p is None:
      return False
    p.unlink(missing_ok=True)
    return True
