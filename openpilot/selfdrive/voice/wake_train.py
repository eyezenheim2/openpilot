"""Your own "Hey comma": record the trigger words in your voice, and the assistant hears them faster and more surely.

Settings -> Device -> "record my trigger words" (VoiceWakeTrain). Turning it on opens a box on the screen that walks you
through it: say the trigger words TAKES times, one at a time, when it asks. Each take is cut out of the USB-C mic's audio
by loudness (it starts when you talk and ends at a short pause) and kept as a WAV in /data/voice/wake/. When the last
one's in, the set replaces any older one, the toggle turns itself off and the box says "Done".

Then, while it waits for the trigger words, the assistant also compares everything you say (each bit of talk that ends
in a short pause) with your takes (MFCC features, dynamic time warping). Close enough to them is the trigger words: the
chime plays and she listens, without waiting for the speech recognizer to finish. Saying it all in one breath ("Hey
comma, experimental mode on") is still heard by the recognizer as before. The takes only count for the trigger words
they were recorded with: new trigger words in Settings, and they're set aside until you record again.

Nothing else is kept: the takes are the only audio, and only while this toggle runs.
"""
import json
import math
import shutil
import wave
from pathlib import Path

import numpy as np

WAKE_DIR = Path('/data/voice/wake')
TRAIN_PARAM = "VoiceWakeTrain"
RATE = 16000
TAKES = 8  # takes in a set
MIN_TAKES = 5  # takes left after setting aside the odd ones out, or it starts over
START_S = 1.2  # s after the box opens (and after each take) before it listens: her chime isn't a take
TAKE_MIN_S, TAKE_MAX_S = 0.3, 2.2  # a take shorter or longer than this is asked again
QUIET_END_S = 0.3  # this much quiet ends a take (and, when listening, a bit of talk to compare)
PRE_S = 0.2  # kept from just before the voice started
GOT_S = 1.0  # s the box shows "Got it" before the next take
TAKE_WAIT_S = 15.0  # no voice this long: "Say it when you're ready" (it keeps waiting)
VOICE_X = 2.5  # a block this many times louder than the background counts as voice (as memos)
VOICE_MIN = 60.0
FLOOR0 = 150.0
MATCH_X = 1.15  # a bit of talk this close to your takes (x their own spread) is the trigger words
LEAD_QUIET_S = 0.5  # and only after this much quiet before it: mid-conversation talk never counts
LEN_RANGE = (0.6, 1.6)  # x your takes' length: shorter or longer isn't compared


def rms(x: np.ndarray) -> float:
  return float(np.sqrt(np.mean(x * x))) if len(x) else 0.0


# ---------------------------------------------------------------- features

def _mel_bank(n_fft: int = 512, n_mels: int = 26, rate: int = RATE) -> np.ndarray:
  def mel(f):
    return 2595.0 * np.log10(1.0 + f / 700.0)

  def hz(m):
    return 700.0 * (10 ** (m / 2595.0) - 1.0)
  pts = hz(np.linspace(mel(80.0), mel(7600.0), n_mels + 2))
  bins = np.floor((n_fft + 1) * pts / rate).astype(int)
  bank = np.zeros((n_mels, n_fft // 2 + 1))
  for i in range(1, n_mels + 1):
    lo, c, hi = bins[i - 1], bins[i], bins[i + 1]
    for k in range(lo, c):
      bank[i - 1, k] = (k - lo) / max(1, c - lo)
    for k in range(c, hi):
      bank[i - 1, k] = (hi - k) / max(1, hi - c)
  return bank


_BANK = _mel_bank()
_N_CEPS = 13
_DCT = np.cos(np.pi / 26 * (np.arange(26)[None, :] + 0.5) * np.arange(_N_CEPS)[:, None])


def features(pcm: np.ndarray) -> np.ndarray:
  """int16 or float audio (16 kHz) -> MFCC frames (25 ms every 10 ms, c1-c12), each coefficient's mean taken out so the
  mic's and the cabin's coloring don't count."""
  x = np.asarray(pcm, dtype=np.float64)
  if len(x) < 400:
    return np.zeros((0, _N_CEPS - 1))
  x = np.append(x[0], x[1:] - 0.97 * x[:-1])
  n = 1 + (len(x) - 400) // 160
  idx = np.arange(400)[None, :] + 160 * np.arange(n)[:, None]
  frames = x[idx] * np.hamming(400)
  power = np.abs(np.fft.rfft(frames, 512)) ** 2 / 512
  logmel = np.log(power @ _BANK.T + 1e-6)
  ceps = (logmel @ _DCT.T)[:, 1:]
  return ceps - ceps.mean(axis=0)


def dtw(a: np.ndarray, b: np.ndarray) -> float:
  """How far apart two feature sequences are, lined up the best way in time (per step of the path)."""
  n, m = len(a), len(b)
  if n == 0 or m == 0:
    return math.inf
  d = np.sqrt(((a[:, None, :] - b[None, :, :]) ** 2).sum(-1)).tolist()
  inf = math.inf
  prev = [0.0] + [inf] * m
  for i in range(n):
    row, di = [inf] * (m + 1), d[i]
    for j in range(1, m + 1):
      p, q, r = prev[j - 1], prev[j], row[j - 1]
      row[j] = di[j - 1] + (p if p <= q and p <= r else q if q <= r else r)
    prev = row
  return prev[m] / (n + m)


def spread(feats: list[np.ndarray]) -> tuple[list[float], list[int]]:
  """Each take's average distance to the others, and the takes that fit (the odd ones out set aside)."""
  k = len(feats)
  dist = [[0.0] * k for _ in range(k)]
  for i in range(k):
    for j in range(i + 1, k):
      dist[i][j] = dist[j][i] = dtw(feats[i], feats[j])
  mean = [sum(r) / max(1, k - 1) for r in dist]
  med = float(np.median(mean)) if mean else 0.0
  keep = [i for i in range(k) if mean[i] <= 1.4 * med]
  return mean, keep


# ---------------------------------------------------------------- cutting talk out of the stream

class Segmenter:
  """Bits of talk in the mic's audio: starts at a loud block, ends after QUIET_END_S of quiet. The background level is
  learned while nobody talks."""
  def __init__(self, quiet_end_s: float = QUIET_END_S, max_s: float = TAKE_MAX_S + 1.0):
    self.floor = FLOOR0
    self.quiet_end_s = quiet_end_s
    self.max_s = max_s
    self.pre: list[np.ndarray] = []
    self.buf: list[np.ndarray] | None = None
    self.quiet = 0.0
    self.voiced = 0.0
    self.idle = 0.0  # s of quiet so far while nobody talks
    self.lead_quiet = 0.0  # s of quiet before the bit of talk being cut (or just cut)
    self.too_long = False

  @property
  def talking(self) -> bool:
    return self.buf is not None

  def reset(self) -> None:
    self.pre, self.buf, self.quiet, self.voiced, self.too_long = [], None, 0.0, 0.0, False
    self.idle = self.lead_quiet = 0.0

  def feed(self, pcm: bytes) -> np.ndarray | None:
    """One block (int16). Returns a finished bit of talk (int16 samples), or None. A bit longer than max_s is dropped
    (too_long set) and the next one starts fresh."""
    x = np.frombuffer(pcm, '<i2').astype(np.float64)
    if not len(x):
      return None
    dur = len(x) / RATE
    level = rms(x)
    loud = level > max(VOICE_MIN, VOICE_X * self.floor)
    if self.buf is None:
      self.floor = 0.9 * self.floor + 0.1 * level if level < self.floor else 0.995 * self.floor + 0.005 * level
      if loud:
        self.buf, self.quiet, self.voiced, self.too_long = self.pre + [x], 0.0, dur, False
        self.pre, self.lead_quiet, self.idle = [], self.idle, 0.0
      else:
        self.idle += dur
        self.pre = (self.pre + [x])[-max(1, int(round(PRE_S / dur))):]
      return None
    self.buf.append(x)
    if loud:
      self.quiet, self.voiced = 0.0, self.voiced + dur
    else:
      self.quiet += dur
    if sum(len(b) for b in self.buf) / RATE > self.max_s:
      self.buf, self.too_long, self.idle = None, True, 0.0
      return None
    if self.quiet >= self.quiet_end_s - 1e-6:
      out = np.concatenate(self.buf)
      keep = len(out) - int(round(max(0.0, self.quiet - 0.1) * RATE))  # most of the trailing quiet off
      self.buf, self.idle = None, self.quiet
      return out[:max(1, keep)].astype('<i2')
    return None


# ---------------------------------------------------------------- recording the takes

def _write_wav(path: Path, x: np.ndarray) -> None:
  with wave.open(str(path), 'wb') as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(RATE)
    w.writeframes(np.asarray(x, '<i2').tobytes())


def _read_wav(path: Path) -> np.ndarray:
  with wave.open(str(path), 'rb') as w:
    return np.frombuffer(w.readframes(w.getnframes()), '<i2')


class WakeTrainer:
  """The recording session the toggle starts. state(): what the box on the screen shows."""
  def __init__(self, out_dir: Path = WAKE_DIR, takes: int = TAKES):
    self.dir = out_dir
    self.takes = takes
    self.active = False
    self.wake: tuple[str, ...] = ()
    self.seg = Segmenter()
    self.got: list[np.ndarray] = []
    self.phase = "idle"  # idle, wait (a moment before listening), listen, got, done, again
    self.note = ""
    self.until = 0.0
    self.listen_since = 0.0

  def start(self, wake: tuple[str, ...], t: float) -> None:
    self.active, self.wake, self.got = True, tuple(wake), []
    self.seg.reset()
    self._next("wait", "", t + START_S)

  def stop(self) -> None:
    self.active, self.phase, self.got = False, "idle", []
    self.seg.reset()

  def _next(self, phase: str, note: str, until: float) -> None:
    self.phase, self.note, self.until = phase, note, until

  def feed(self, pcm: bytes, t: float) -> str | None:
    """One block of the USB-C mic (after the boost). Returns an event: "take" (one in), "redo" (asked again),
    "done" (all in and saved), "again" (didn't match each other: starting over)."""
    if not self.active:
      return None
    if self.phase in ("wait", "got", "again"):
      self.seg.feed(pcm)  # keeps learning the background; nothing is a take yet
      if t >= self.until:
        self.seg.reset()
        self._next("listen", "", t)
        self.listen_since = t
      return None
    if self.phase != "listen":
      return None
    if t - self.listen_since > TAKE_WAIT_S and not self.seg.talking:
      self.note, self.listen_since = "Say it when you're ready", t
    x = self.seg.feed(pcm)
    if self.seg.too_long:
      self.seg.too_long = False
      self._next("got", "Too long. Just the trigger words", t + GOT_S)
      return "redo"
    if x is None:
      return None
    dur = len(x) / RATE
    if dur < TAKE_MIN_S or self.seg.voiced < 0.15:
      return None  # a click or a bump: still listening
    if dur > TAKE_MAX_S:
      self._next("got", "Too long. Just the trigger words", t + GOT_S)
      return "redo"
    self.got.append(x)
    if len(self.got) < self.takes:
      self._next("got", "Got it", t + GOT_S)
      return "take"
    return self._finish(t)

  def _finish(self, t: float) -> str:
    feats = [features(x) for x in self.got]
    mean, keep = spread(feats)
    if len(keep) < MIN_TAKES:
      self.got = []
      self._next("again", "They didn't sound alike. Let's start over", t + 2.5)
      return "again"
    tmp = self.dir.with_name(self.dir.name + '.new')
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    for n, i in enumerate(keep):
      _write_wav(tmp / f"take_{n + 1:02d}.wav", self.got[i])
    durs = [len(self.got[i]) / RATE for i in keep]
    (tmp / 'meta.json').write_text(json.dumps({"wake": " ".join(self.wake), "spread": float(np.median([mean[i] for i in keep])),
                                               "len": float(np.median(durs)), "takes": len(keep)}))
    old = self.dir.with_name(self.dir.name + '.old')
    shutil.rmtree(old, ignore_errors=True)
    if self.dir.exists():
      self.dir.rename(old)
    tmp.rename(self.dir)
    shutil.rmtree(old, ignore_errors=True)
    self.active, self.got = False, []
    self._next("done", f"{len(keep)} takes saved. It knows your voice now.", t + 4.0)
    return "done"

  def state(self, t: float) -> dict | None:
    if not self.active and not (self.phase == "done" and t <= self.until):
      return None
    n = min(len(self.got) + (1 if self.phase in ("wait", "listen") else 0), self.takes)
    return {"phase": self.phase, "take": n if self.phase != "done" else self.takes, "takes": self.takes,
            "wake": " ".join(self.wake), "note": self.note, "talking": self.seg.talking}


# ---------------------------------------------------------------- hearing them

class WakeMatcher:
  """Your takes, compared with each bit of talk while she waits for the trigger words."""
  def __init__(self, wake_dir: Path = WAKE_DIR):
    self.dir = wake_dir
    self.templates: list[np.ndarray] = []
    self.wake = ""
    self.threshold = 0.0
    self.length = 0.0
    self.seg = Segmenter(max_s=3.0)
    self._loaded = None

  def load(self) -> bool:
    """(Re)reads the takes if the set on disk changed. True if there's a set."""
    try:
      meta_p = self.dir / 'meta.json'
      stamp = meta_p.stat().st_mtime
    except OSError:
      self.templates, self._loaded = [], None
      return False
    if stamp == self._loaded:
      return bool(self.templates)
    self._loaded = stamp
    try:
      meta = json.loads(meta_p.read_text())
      self.templates = [features(_read_wav(p)) for p in sorted(self.dir.glob('take_*.wav'))]
      self.wake = str(meta.get("wake", ""))
      self.threshold = MATCH_X * float(meta["spread"])
      self.length = float(meta["len"])
    except (OSError, ValueError, KeyError, wave.Error):
      self.templates = []
    return bool(self.templates)

  def usable(self, wake: tuple[str, ...]) -> bool:
    return bool(self.templates) and self.wake == " ".join(wake)

  def score(self, x: np.ndarray) -> float:
    """The closest of your takes to this bit of talk (lower is closer); inf when its length is way off."""
    dur = len(x) / RATE
    if not self.templates or not (LEN_RANGE[0] * self.length <= dur <= LEN_RANGE[1] * self.length):
      return math.inf
    f = features(x)
    return min(dtw(f, tpl) for tpl in self.templates)

  def feed(self, pcm: bytes) -> bool:
    """One block of the mic (after the boost). True when a bit of talk just ended and it's your trigger words."""
    x = self.seg.feed(pcm)
    if self.seg.too_long:
      self.seg.too_long = False
    return x is not None and self.seg.lead_quiet >= LEAD_QUIET_S and self.score(x) <= self.threshold
