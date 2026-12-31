#!/usr/bin/env python3
"""Spoken directions (nav_speechd): the narrator reads out the route's turns.

  "In 2 miles, turn right onto Blackstone Avenue."       as soon as a route loads (and after "Rerouting."), however far
  "In half a mile, turn right onto Blackstone Avenue."   once, well ahead (half a mile in town, a mile at highway speed)
  "Turn right onto Blackstone Avenue."                   at the turn (about 5 s before it)
  "Rerouting."                                           when navd plans a new route to the same place
  "Your destination is on the right."                    at the end

Street names can't be pre-made clips, so this speaks with Piper on the comma, in the narrator's voice (the same model
and speaker as its clips, see make_clips.py), and only the words: the narrator (DriveNarrator._update_nav) plays the
line like any other, so its mute, volume and "never over an alert" all apply. Piper runs here, not in the UI, so the
screen never waits; a line is written as a wav to /data/voice/nav_speech/ and announced in /dev/shm/nav_say.json.
The wavs are kept (the newest MAX_FILES), so the dashcam overlay videos, made after the drive, have the directions too.
Piper and its voice are what make_clips.py put in /data/voice (clip_maker.py does that while parked): nothing is
downloaded or installed on a drive, and without them the directions are just not spoken.

On with Navigation and the "Spoken Directions" switch (NavVoice), and the narrator's voice (DriveNarrationVoice).
"""
import json
import math
import re
import sys
import time
from pathlib import Path

SPEECH_DIR = Path('/data/voice/nav_speech')  # kept (not /dev/shm): the dashcam overlay videos play them after the drive
SAY_FILE = Path('/dev/shm/nav_say.json')
REROUTE_FILE = Path('/dev/shm/nav_reroute')  # navd writes the time here when it re-plans a route it already had
PIPER_DIR = Path('/data/voice/piper')
PYLIB = Path('/data/voice/pylib')
MODEL = 'en_US-libritts_r-medium.onnx'
RATE, PEAK, SILENCE, EDGE_S = 22050, 29162, 300, 0.05  # the narrator's clips (make_clips.py)

FT, MI = 0.3048, 1609.344
HIGHWAY_MS = 20.0  # m/s (45 mph): above this the first call comes a mile ahead, else half a mile
EARLY_HIGHWAY_M, EARLY_TOWN_M = 1.0 * MI, 0.5 * MI
NOW_S, NOW_MIN_M = 5.0, 40.0  # the "now" line: this many seconds ahead, never closer than this
EARLY_GAP_M = 150.0  # no "in ..." line this close to the "now" one: just the "now" one
NEW_MANEUVER_JUMP_M = 200.0  # the distance going up this much: a new maneuver (or a new route)
ARRIVE_M = 60.0
MAX_FILES = 300  # ~3 s lines at 22 kHz: under 40 MB, several drives' worth for the overlay videos
CHECK_S = 0.5


# ---------------------------------------------------------------- wording
ABBREV = {
  'st': 'Street', 'ave': 'Avenue', 'av': 'Avenue', 'blvd': 'Boulevard', 'rd': 'Road', 'dr': 'Drive', 'ln': 'Lane',
  'ct': 'Court', 'pl': 'Place', 'pkwy': 'Parkway', 'hwy': 'Highway', 'fwy': 'Freeway', 'expy': 'Expressway',
  'cir': 'Circle', 'trl': 'Trail', 'ter': 'Terrace', 'sq': 'Square', 'mt': 'Mount', 'ft': 'Fort', 'jct': 'Junction',
  'n': 'North', 's': 'South', 'e': 'East', 'w': 'West', 'ne': 'Northeast', 'nw': 'Northwest', 'se': 'Southeast',
  'sw': 'Southwest',
}
STATES = {'CA': 'California', 'NV': 'Nevada', 'OR': 'Oregon', 'AZ': 'Arizona', 'SR': 'State Route'}


def street(text: str) -> str:
  """A sign's text as Piper should say it: "N Blackstone Ave" -> "North Blackstone Avenue", "I-5 S" -> "I 5 South"."""
  text = " ".join(str(text or "").replace('/', ' / ').split())
  if not text:
    return ""
  text = re.sub(r'\bI-(\d+)', r'I \1', text)
  text = re.sub(r'\bUS[- ](\d+)', r'U.S. \1', text)
  text = re.sub(r'\b([A-Z]{2})-(\d+)', lambda m: f"{STATES.get(m.group(1), m.group(1))} {m.group(2)}", text)
  words = text.split(' ')
  out = []
  for i, w in enumerate(words):
    core = w.rstrip(',')
    if core.endswith('.') and core.count('.') == 1:  # "Ave." -> "Ave", but "U.S." stays
      core = core[:-1]
    full = ABBREV.get(core.lower())
    # a direction letter only on its own ("N Main", "Main St N"), "St" first is Saint
    if full and not (core.lower() == 'st' and i == 0) and (len(core) > 2 or core.isupper() or core.istitle()):
      out.append(full)
    elif core.lower() == 'st' and i == 0:
      out.append('Saint')
    else:
      out.append(core)
  return " ".join(out)


def distance_words(m: float, metric: bool) -> str:
  """How far, the way a person says it: "500 feet", "a quarter mile", "half a mile", "2 miles"."""
  if metric:
    if m < 950:
      return f"{max(50, int(round(m / 50.0)) * 50)} meters"
    km = round(m / 1000.0, 1)
    return "1 kilometer" if km == 1 else f"{km:g} kilometers"
  mi = m / MI
  if mi < 0.15:
    ft = m / FT
    step = 50 if ft < 500 else 100  # "250 feet" up close, "600 feet" further out
    return f"{max(50, int(ft / step + 0.5) * step)} feet"
  if mi < 0.35:
    return "a quarter mile"
  if mi < 0.65:
    return "half a mile"
  if mi < 0.85:
    return "three quarters of a mile"
  r = round(mi * 2) / 2
  return "1 mile" if r == 1 else f"{r:g} miles"


def action(kind: str, modifier: str) -> str | None:
  """What to do, from Mapbox's maneuver type and modifier: "turn right", "keep left", "take the exit on the right"."""
  kind, mod = (kind or "").lower(), (modifier or "").lower()
  side = {'right': 'right', 'slight right': 'right', 'sharp right': 'right',
          'left': 'left', 'slight left': 'left', 'sharp left': 'left'}.get(mod)
  turn = {'right': "turn right", 'left': "turn left", 'slight right': "bear right", 'slight left': "bear left",
          'sharp right': "make a sharp right", 'sharp left': "make a sharp left", 'uturn': "make a U-turn",
          'straight': "continue straight"}.get(mod)
  if kind in ('depart', 'arrive'):
    return None
  if kind == 'merge':
    return f"merge {side}" if side else "merge"
  if kind == 'on ramp':
    return f"take the ramp on the {side}" if side else "take the ramp"
  if kind == 'off ramp':
    return f"take the exit on the {side}" if side else "take the exit"
  if kind == 'fork':
    return f"keep {side}" if side else "keep straight"
  if kind in ('roundabout', 'rotary', 'roundabout turn'):
    return "at the roundabout, " + (turn or "continue")
  if kind == 'exit roundabout' or kind == 'exit rotary':
    return "exit the roundabout"
  if kind in ('continue', 'new name'):
    return turn if turn and mod not in ('straight',) else "continue"
  return turn or ("continue" if kind else None)


def instruction(kind: str, modifier: str, primary: str) -> str | None:
  """"turn right onto Blackstone Avenue" (no "In ..." and no capital): None for nothing to say."""
  what = action(kind, modifier)
  if what is None:
    return None
  name = street(primary)
  if not name:
    return what
  joiner = " toward " if (kind or "").lower() in ('on ramp', 'off ramp', 'fork') else " onto "
  if what == "continue":
    joiner = " on "
  return what + joiner + name


def arrival(modifier: str) -> str:
  side = {'right': 'right', 'slight right': 'right', 'sharp right': 'right',
          'left': 'left', 'slight left': 'left', 'sharp left': 'left'}.get((modifier or "").lower())
  return f"Your destination is on the {side}." if side else "You have arrived."


def sentence(text: str) -> str:
  text = text.strip()
  return (text[:1].upper() + text[1:] + ("" if text.endswith(('.', '!', '?')) else ".")) if text else ""


# ---------------------------------------------------------------- when
class Directions:
  """Decides what to say, from each navInstruction: update() returns the sentences to speak now (usually none).
  Each maneuver (type, modifier, street) gets one early line and one "now" line; a new route's first maneuver gets its
  "in ..." line right away when it's closer than the early point."""

  def __init__(self):
    self.key = None
    self.last_dist = None
    self.said_early = self.said_now = False
    self.arrived = False
    self.started = False  # this route's first direction said: it's said as soon as the route loads

  def reset(self):
    self.__init__()

  def update(self, kind: str, modifier: str, primary: str, dist: float, v_ego: float, metric: bool) -> list[str]:
    if not math.isfinite(dist):
      return []
    key = ((kind or "").lower(), (modifier or "").lower(), primary or "")
    if key != self.key or (self.last_dist is not None and dist > self.last_dist + NEW_MANEUVER_JUMP_M):
      self.key, self.said_early, self.said_now = key, False, False
    self.last_dist = dist
    v = max(0.0, v_ego)
    now_m = max(NOW_MIN_M, v * NOW_S)
    early_m = EARLY_HIGHWAY_M if v > HIGHWAY_MS else EARLY_TOWN_M

    if key[0] == 'arrive':
      self.started = True
      if not self.arrived and dist <= max(ARRIVE_M, now_m):
        self.arrived = self.said_now = True
        return [arrival(modifier)]
      return []
    self.arrived = False
    what = instruction(kind, modifier, primary)
    if what is None:
      return []
    if not self.started:  # the route just loaded: its first direction now, however near or far ("In 250 feet, ...")
      self.started = True
      if dist <= now_m:
        self.said_now = self.said_early = True
        return [sentence(what)]
      self.said_early = dist <= early_m  # already the early call: no second "in ..." at the early point
      return [sentence(f"in {distance_words(dist, metric)}, {what}")]
    if not self.said_now and dist <= now_m:
      self.said_now = self.said_early = True
      return [sentence(what)]
    if not self.said_early and dist <= early_m and dist > now_m + EARLY_GAP_M:
      self.said_early = True
      return [sentence(f"in {distance_words(dist, metric)}, {what}")]
    return []


# ---------------------------------------------------------------- speaking
class Voice:
  """Piper in the narrator's voice; None from load() when Piper or the model isn't on the comma yet."""

  def __init__(self, piper_voice, cfg: dict):
    self.voice, self.cfg = piper_voice, cfg

  @staticmethod
  def load() -> 'Voice | None':
    model = PIPER_DIR / MODEL
    if not model.exists() or not Path(str(model) + '.json').exists():
      return None
    if str(PYLIB) not in sys.path:
      sys.path.insert(0, str(PYLIB))
    try:
      from piper import PiperVoice
    except ImportError:
      return None
    return Voice(PiperVoice.load(str(model)), json.loads(Path(str(model) + '.json').read_text()))

  def speaker(self, libritts: int) -> int | None:
    m = self.cfg.get('speaker_id_map') or {}
    if str(libritts) in m:
      return int(m[str(libritts)])
    return libritts if 0 <= libritts < int(self.cfg.get('num_speakers', 0)) else None

  def render(self, text: str, libritts: int):
    import numpy as np
    from piper import SynthesisConfig
    sid = self.speaker(libritts)
    chunks = list(self.voice.synthesize(text, syn_config=SynthesisConfig(speaker_id=sid) if sid is not None else None))
    if not chunks:
      return np.zeros(0, dtype=np.int16)
    rate = chunks[0].sample_rate
    return finish(np.concatenate([c.audio_float_array for c in chunks]), rate)


def finish(x, rate: int):
  """Float audio -> the narrator's format: RATE, ends trimmed, peak at PEAK, int16 (as make_clips.finish)."""
  import numpy as np
  x = np.asarray(x, dtype=np.float64)
  if rate != RATE and len(x):
    n = int(round(len(x) * RATE / rate))
    x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
  peak = np.max(np.abs(x)) if len(x) else 0.0
  if peak <= 0:
    return np.zeros(0, dtype=np.int16)
  x = x * (PEAK / peak)
  loud = np.flatnonzero(np.abs(x) >= SILENCE)
  edge = int(EDGE_S * RATE)
  x = x[max(0, loud[0] - edge):loud[-1] + 1 + edge]
  return np.clip(np.round(x), -32768, 32767).astype(np.int16)


def write_line(text: str, audio, n: int, speech_dir: Path = SPEECH_DIR, say_file: Path = SAY_FILE) -> str:
  """The wav, then the announcement the narrator plays it from. Keeps the newest MAX_FILES wavs."""
  import wave
  speech_dir.mkdir(parents=True, exist_ok=True)
  name = f"{n:06d}.wav"
  tmp = speech_dir / (name + '.tmp')
  with wave.open(str(tmp), 'wb') as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(RATE)
    w.writeframes(audio.tobytes())
  tmp.replace(speech_dir / name)
  for old in sorted(speech_dir.glob('*.wav'))[:-MAX_FILES]:
    old.unlink(missing_ok=True)
  say_tmp = say_file.with_suffix('.tmp')
  say_tmp.write_text(json.dumps({'id': n, 'file': name, 'text': text, 'time': time.monotonic()}))
  say_tmp.replace(say_file)
  return name


def reroute_time(path: Path = REROUTE_FILE) -> float:
  try:
    return float(path.read_text())
  except (OSError, ValueError):
    return 0.0


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.ui.narration_text import VOICES
  try:
    import os
    os.nice(10)  # speaking is never more important than driving
  except OSError:
    pass
  params = Params()
  sm = messaging.SubMaster(['navInstruction', 'carState'], poll='navInstruction')
  directions = Directions()
  voice: Voice | None = None
  tried_voice = False
  seen_reroute = reroute_time()
  n = int(time.time()) % 100000 * 10
  on, metric, speaker = True, False, VOICES[1][2]
  last_params = 0.0
  while True:
    sm.update(int(CHECK_S * 1000))
    now = time.monotonic()
    try:
      if now - last_params > 2.0:
        last_params = now
        on = params.get_bool("NavVoice") and params.get_bool("DriveNarrationVoice")
        metric = params.get_bool("IsMetric")
        vid = int(params.get("DriveNarrationVoiceId", return_default=True) or 0)
        speaker = VOICES[vid][2] if 0 <= vid < len(VOICES) else VOICES[1][2]
      lines: list[str] = []
      rr = reroute_time()
      if rr > seen_reroute:
        seen_reroute = rr
        directions.reset()
        lines.append("Rerouting.")
      ni = sm['navInstruction']
      if sm.updated['navInstruction'] and sm.valid['navInstruction'] and ni.maneuverPrimaryText is not None:
        lines += directions.update(ni.maneuverType, ni.maneuverModifier, ni.maneuverPrimaryText, ni.maneuverDistance,
                                   sm['carState'].vEgo, metric)
      elif sm.updated['navInstruction'] and not sm.valid['navInstruction']:
        directions.reset()  # no route
      if not (on and lines):
        continue
      if voice is None and not tried_voice:
        tried_voice = True
        voice = Voice.load()
        cloudlog.info(f"nav_speech: {'voice loaded' if voice else 'no Piper voice on this comma yet (made while parked)'}")
      if voice is None:
        continue
      text = " ".join(lines)
      n += 1
      write_line(text, voice.render(text, speaker), n)
      cloudlog.event("nav_speech: say", text=text)
    except Exception:
      cloudlog.exception("nav_speech: failed")
      time.sleep(1.0)


if __name__ == "__main__":
  main()
