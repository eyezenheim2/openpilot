"""The cabin's sound from a USB microphone, on the front camera's videos (BlindspotMic).

A USB-C mic on the hub is an ALSA card (AGNOS has snd-usb-audio). While the dashcam records, `arecord` writes its sound
as raw 16 kHz mono 16-bit samples to HD/Front/.mic_<boot>_<monotonic ms>.raw, next to the front camera's working
files, which are named on the same clock (dashcam.work_path). When dashcam.py turns a front minute into its HD and
LowRes videos, it takes that minute's stretch of sound (silence where the mic was out) and adds it as an AAC track:
the picture isn't re-encoded, and the sound costs about 1% of a core and ~0.3 MB a minute. The Upload videos join
the LowRes minutes, sound included. The .raw files are deleted once their minutes are made.

Which mic: a separate USB microphone. Never a recording camera's own: taking a webcam's sound starved its video (the
cameras kept dropping), so the cameras' mics are left alone.
While the car is on, micd owns the USB-C mic (it comes first there, for the assistant and the logs), and a capture device
can't be opened twice: then the sound is taken from micd's raw audio (rawAudioData, 16 kHz, the same samples) into
the same .raw files. arecord only runs while micd doesn't (sentry, the car off).
In California, recording a conversation generally needs everyone's consent: tell passengers, or turn it off.
"""
import os
import re
import subprocess
import time
from fractions import Fraction
from pathlib import Path

PARAM = "BlindspotMic"
SENTRY_PARAM = "BlindspotCamSentry"  # sentry mode: the external mic records too, always (whatever BlindspotMic says)


def wanted(params) -> bool:
  """The cabin's sound on the videos: with the dashcam mic toggle, or always with sentry mode on."""
  return params.get_bool(PARAM) or params.get_bool(SENTRY_PARAM)
RATE = 16000  # Hz, mono, 16-bit: speech and road noise
SAMPLE_BYTES = 2
BIT_RATE = 32000  # AAC: ~0.25 MB a minute
SYS_SOUND = Path('/sys/class/sound')
MIC_RE = re.compile(r'^\.mic_([0-9a-f]{8})_(\d+)\.raw$')


# ---------------------------------------------------------------- which mic

def mics(sys_sound: Path = SYS_SOUND) -> dict[str, int]:
  """USB port (3-1.4.2) -> ALSA card number, for each USB sound card that can record."""
  out = {}
  try:
    entries = list(sys_sound.iterdir())
  except OSError:
    return out
  for e in entries:
    if not e.name.startswith('pcmC') or not e.name.endswith('c'):  # pcmC1D0c: card 1, device 0, capture
      continue
    try:
      card = int(e.name[4:e.name.index('D')])
      dev_path = os.path.realpath(e / 'device')  # .../usb3/3-1/3-1.2/3-1.2:1.2/sound/card1
    except (OSError, ValueError):
      continue
    intf = next((p for p in dev_path.split('/') if ':' in p and '-' in p), None)  # 3-1.2:1.2
    if intf:
      out.setdefault(intf.split(':')[0], card)
  return out


def pick(found: dict[str, int], cam_ports) -> int | None:
  """The card to record from: a USB mic that isn't one of the recording cameras (their mics starve their video)."""
  cams = {p for p in cam_ports if p}
  return next((card for port, card in sorted(found.items()) if port not in cams), None)


# ---------------------------------------------------------------- recording

def mic_path(d: Path, boot: str, mono: float) -> Path:
  return d / f".mic_{boot}_{int(mono * 1000)}.raw"


def start(out: Path, card: int, sudo: bool = False) -> subprocess.Popen | None:
  cmd = ['arecord', '-q', '-D', f'plughw:{card},0', '-f', 'S16_LE', '-r', str(RATE), '-c', '1', '-t', 'raw', str(out)]
  if sudo:
    cmd = ['sudo', '-n'] + cmd
  try:
    return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
  except OSError:
    return None


def stop(proc: subprocess.Popen | None) -> None:
  if proc is None or proc.poll() is not None:
    return
  proc.terminate()  # arecord closes the file cleanly on SIGTERM
  try:
    proc.wait(timeout=2)
  except subprocess.TimeoutExpired:
    proc.kill()


class MsgRecorder:
  """Writes micd's raw audio (rawAudioData) to a .raw file, like arecord would; poll()/terminate()/wait() as a Popen."""
  def __init__(self, out: Path):
    import threading
    self.out = out
    self._stop = threading.Event()
    self._t = threading.Thread(target=self._run, daemon=True)
    self._t.start()

  def _run(self) -> None:
    try:
      import openpilot.cereal.messaging as messaging
      sock = messaging.sub_sock('rawAudioData', timeout=200)
      with open(self.out, 'ab') as f:
        while not self._stop.is_set():
          for m in messaging.drain_sock(sock, wait_for_one=True):
            f.write(bytes(m.rawAudioData.data))
          f.flush()
    except Exception:
      pass

  def poll(self):
    return None if self._t.is_alive() else 0

  def terminate(self) -> None:
    self._stop.set()

  def wait(self, timeout=None):
    self._t.join(timeout)
    return 0


class Mic:
  """The recorder's mic: started with a recording, restarted if arecord stops (once with sudo), stopped with it.
  While micd runs (the car on) the sound comes from micd's raw audio instead (MsgRecorder), never arecord too."""
  RETRY_S = 10.0
  MICD_FRESH_S = 2.0

  def __init__(self, find=None, micd_alive=None):
    self.proc: subprocess.Popen | None = None
    self.dir: Path | None = None
    self.next_try = 0.0
    self.sudo = False
    self.card: int | None = None
    self.find = find or mics
    self.micd_alive = micd_alive or self._micd_alive
    self._probe = None
    self._micd_seen = -1e9

  def _micd_alive(self, now: float) -> bool:
    """micd has the USB-C mic (the assistant on, the car on) and its raw audio is arriving, or micd wants it and is waiting
    for arecord to let go ('usb-wait'): then arecord stops and the sound comes from micd once it has the mic."""
    try:
      source = Path('/dev/shm/micd_source').read_text().strip()
    except OSError:
      return False
    if source == 'usb-wait':
      return True
    if source != 'usb':
      return False
    try:
      import openpilot.cereal.messaging as messaging
      if self._probe is None:
        self._probe = messaging.sub_sock('rawAudioData', conflate=True, timeout=0)
      if messaging.recv_one_or_none(self._probe) is not None:
        self._micd_seen = now
    except Exception:
      return False
    return now - self._micd_seen < self.MICD_FRESH_S

  def update(self, d: Path | None, on: bool, cam_ports, boot: str, now: float) -> None:
    """d: the front camera's HD folder while recording, else None. now: time.monotonic()."""
    if not on or d is None:
      self.close()
      return
    if d != self.dir:
      self.close()
      self.dir = d
    micd = self.micd_alive(now)
    if self.proc is not None and self.proc.poll() is None:
      if micd != isinstance(self.proc, MsgRecorder):  # micd came or went: switch over
        stop(self.proc)
        self.proc, self.next_try = None, 0.0
      else:
        return
    if self.proc is not None and not self.sudo:
      self.sudo = True  # it stopped: maybe /dev/snd isn't ours, try once with sudo
      self.next_try = 0.0
    self.proc = None
    if now < self.next_try:
      return
    self.next_try = now + self.RETRY_S
    self.card = pick(self.find(), cam_ports)
    if self.card is not None:
      d.mkdir(parents=True, exist_ok=True)
      if micd:
        self.proc = MsgRecorder(mic_path(d, boot, time.monotonic()))
      else:
        self.proc = start(mic_path(d, boot, time.monotonic()), self.card, self.sudo)

  @property
  def recording(self) -> bool:
    return self.proc is not None and self.proc.poll() is None

  def close(self) -> None:
    stop(self.proc)
    self.proc = None
    self.dir = None


# ---------------------------------------------------------------- onto the videos

def recordings(d: Path) -> list[tuple[str, int, Path]]:
  """(boot, start ms, path) of the mic files in d, oldest first."""
  out = []
  for p in d.glob('.mic_*.raw') if d.is_dir() else []:
    m = MIC_RE.match(p.name)
    if m:
      out.append((m.group(1), int(m.group(2)), p))
  return sorted(out, key=lambda x: (x[0], x[1]))


def pcm(d: Path, boot: str, start_s: float, dur_s: float) -> bytes | None:
  """The sound from start_s for dur_s (monotonic seconds of that boot), silence where there's none; None if the mic
  heard nothing of it."""
  total = int(dur_s * RATE)
  buf = bytearray(total * SAMPLE_BYTES)
  heard = False
  for b, ms, p in recordings(d):
    if b != boot:
      continue
    at = round((ms / 1000 - start_s) * RATE)  # where this file starts, in samples of the minute
    try:
      size = p.stat().st_size // SAMPLE_BYTES
    except OSError:
      continue
    lo, hi = max(0, at), min(total, at + size)
    if hi <= lo:
      continue
    with open(p, 'rb') as f:
      f.seek((lo - at) * SAMPLE_BYTES)
      chunk = f.read((hi - lo) * SAMPLE_BYTES)
    chunk = chunk[:len(chunk) - len(chunk) % SAMPLE_BYTES]
    buf[lo * SAMPLE_BYTES:lo * SAMPLE_BYTES + len(chunk)] = chunk
    heard = heard or bool(chunk)
  return bytes(buf) if heard else None


def done_with(d: Path, now: float | None = None, active_s: float = 20.0) -> list[Path]:
  """Delete mic files no longer needed: nothing being recorded into them, and no front minute of their boot waiting
  to be made from them. Returns those deleted."""
  from openpilot.selfdrive.dashcam import dashcam
  now = time.time() if now is None else now  # noqa: TID251  (file times are wall clock)
  waiting: dict[str, int] = {}  # boot -> the earliest working file still there (ms)
  for w in d.glob('.rec_*.avi') if d.is_dir() else []:
    m = dashcam.WORK_RE.match(w.name)
    if m:
      waiting[m.group(2)] = min(waiting.get(m.group(2), 1 << 62), int(m.group(3)))
  gone = []
  for boot, ms, p in recordings(d):
    try:
      st = p.stat()
    except OSError:
      continue
    if now - st.st_mtime < active_s:
      continue  # still recording
    end_ms = ms + st.st_size * 1000 // (SAMPLE_BYTES * RATE)
    if boot in waiting and end_ms > waiting[boot] - 5000:
      continue  # a minute still to be made needs it
    p.unlink(missing_ok=True)
    gone.append(p)
  return gone


class Sound:
  """An AAC track in a video being written: fed up to the picture's time as it goes, so the two interleave."""
  FRAME = 1024

  def __init__(self, av, container, data: bytes):
    import numpy as np
    self.av, self.c = av, container
    self.samples = np.frombuffer(data, '<i2')
    self.s = container.add_stream('aac', rate=RATE, layout='mono')
    self.s.bit_rate = BIT_RATE
    self.pos = 0

  def until(self, t: float) -> None:
    end = min(len(self.samples), int(t * RATE))
    while self.pos + self.FRAME <= end or (end == len(self.samples) and self.pos < end):
      n = min(self.FRAME, end - self.pos)
      f = self.av.AudioFrame.from_ndarray(self.samples[self.pos:self.pos + n].reshape(1, -1), format='s16', layout='mono')
      f.sample_rate, f.pts, f.time_base = RATE, self.pos, Fraction(1, RATE)
      self.pos += n
      self.c.mux(self.s.encode(f))

  def close(self, t: float) -> None:
    self.samples = self.samples[:int(t * RATE)]  # not past the picture's end
    self.until(t)
    self.c.mux(self.s.encode(None))
