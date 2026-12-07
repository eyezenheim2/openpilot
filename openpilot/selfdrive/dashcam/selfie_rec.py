#!/usr/bin/env python3
"""Selfie recordings with sound (selfie view at home, its record button on: SelfieRecording).

While the button is on, the mic's sound (micd's rawAudioData: the USB-C mic if one is plugged in, else the comma's
built-in mic, see micd.wanted_source) goes into a WAV in SELFIE_DIR. loggerd records the driver camera at the same
time (dcamera.hevc, one file a minute, in a route of its own: the recorder restarts when the button is pressed).
When the button goes off, the driver camera's minutes and the sound are put together into one MP4 in SELFIE_DIR,
named for when it started (selfie_2026-12-07_03-21-05.mp4), without re-encoding the video. The WAV is then deleted.

A recording whose MP4 couldn't be made yet (the process stopped, or no PyAV) keeps its WAV and a .json note and is
tried again the next time this runs. Run by the manager only while onroad at home (HomeOnroadActive).
"""
import json
import time
from fractions import Fraction
import wave
from datetime import datetime
from pathlib import Path

SELFIE_DIR = Path('/data/media/0/selfie')
LOG_ROOT = Path('/data/media/0/realdata')
RATE = 16000  # micd's rawAudioData
FPS = 20  # the driver camera
PARAM = "SelfieRecording"
CHECK_S = 0.25
ROUTE_SLACK_S = 10.0  # a route started this long before the button still counts (the recorder starts after it)


class WavRecording:
  """One selfie recording's sound: int16 mono at RATE into a WAV, with a .json note of when it ran."""
  def __init__(self, folder: Path, start_wall: float):
    folder.mkdir(parents=True, exist_ok=True)
    self.name = "selfie_" + datetime.fromtimestamp(start_wall).strftime("%Y-%m-%d_%H-%M-%S")
    self.wav_path = folder / f"{self.name}.wav"
    self.note_path = folder / f"{self.name}.json"
    self.start = start_wall
    self.w = wave.open(str(self.wav_path), 'wb')
    self.w.setnchannels(1)
    self.w.setsampwidth(2)
    self.w.setframerate(RATE)
    self._note(None)

  def _note(self, stop: float | None) -> None:
    self.note_path.write_text(json.dumps({"start": self.start, "stop": stop}))

  def add(self, pcm: bytes) -> None:
    self.w.writeframes(pcm)

  def finish(self, stop_wall: float) -> None:
    self.w.close()
    self._note(stop_wall)


def segments_for(start: float, stop: float, log_root: Path = LOG_ROOT) -> list[Path]:
  """The driver camera's minutes of a recording: the dcamera.hevc files of the route that started with it, in order."""
  routes: dict[str, list[tuple[int, Path]]] = {}
  try:
    dirs = list(log_root.iterdir())
  except OSError:
    return []
  for d in dirs:
    route, sep, seg = d.name.rpartition('--')
    f = d / 'dcamera.hevc'
    if not sep or not seg.isdigit() or not f.exists():
      continue
    try:
      mtime = f.stat().st_mtime
    except OSError:
      continue
    if start - ROUTE_SLACK_S <= mtime <= stop + 120:  # written during it (the last minute closes a little after)
      routes.setdefault(route, []).append((int(seg), f))
  if not routes:
    return []
  route = max(routes, key=len)  # the route recorded then (the recorder restarts for each recording)
  return [f for _, f in sorted(routes[route])]


def mux(videos: list[Path], wav_path: Path, out: Path, av=None) -> bool:
  """The driver camera's HEVC minutes (copied as they are) and the WAV (to AAC) into one MP4. False if it couldn't."""
  import numpy as np
  if av is None:
    from openpilot.selfdrive.dashcam import small
    av = small._av()
  if not videos:
    return False
  tmp = out.with_suffix('.part.mp4')
  try:
    with av.open(str(videos[0]), format='hevc') as first:
      template = first.streams.video[0]
      o = av.open(str(tmp), 'w', format='mp4')
      try:
        vs = o.add_stream_from_template(template) if hasattr(o, 'add_stream_from_template') else o.add_stream(template=template)
        vtb = Fraction(1, FPS)
        vs.time_base = vtb
        aus = o.add_stream('aac', rate=RATE)
        aus.layout = 'mono'
        n = 0
        for path in videos:
          with av.open(str(path), format='hevc') as i:
            for pkt in i.demux(i.streams.video[0]):
              if pkt.size == 0:
                continue
              pkt.stream = vs
              pkt.time_base = vtb
              pkt.pts = pkt.dts = n
              n += 1
              o.mux(pkt)
        with wave.open(str(wav_path), 'rb') as w:
          pcm = np.frombuffer(w.readframes(w.getnframes()), '<i2')
        step = 1024
        for k in range(0, len(pcm), step):
          frame = av.AudioFrame.from_ndarray(pcm[k:k + step].reshape(1, -1), format='s16', layout='mono')
          frame.sample_rate = RATE
          frame.pts = k
          for p in aus.encode(frame):
            o.mux(p)
        for p in aus.encode(None):
          o.mux(p)
      finally:
        o.close()
  except Exception:
    tmp.unlink(missing_ok=True)
    return False
  tmp.replace(out)
  return True


def finish_pending(folder: Path = SELFIE_DIR, log_root: Path = LOG_ROOT, av=None) -> list[Path]:
  """Every finished recording still waiting for its MP4: made now. Returns the MP4s made."""
  made = []
  try:
    notes = sorted(folder.glob('selfie_*.json'))
  except OSError:
    return made
  for note in notes:
    try:
      n = json.loads(note.read_text())
    except (OSError, ValueError):
      continue
    if n.get("stop") is None:
      continue  # still recording (or cut off: its WAV stays)
    wav, out = note.with_suffix('.wav'), note.with_suffix('.mp4')
    if mux(segments_for(float(n["start"]), float(n["stop"]), log_root), wav, out, av):
      wav.unlink(missing_ok=True)
      note.unlink(missing_ok=True)
      made.append(out)
  return made


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  params = Params()
  sm = messaging.SubMaster(['rawAudioData'], poll='rawAudioData')
  rec: WavRecording | None = None
  checked, on = 0.0, False
  # a recording cut off before (no stop time): closed now, so it gets its MP4
  for note in SELFIE_DIR.glob('selfie_*.json') if SELFIE_DIR.exists() else []:
    try:
      n = json.loads(note.read_text())
      if n.get("stop") is None:
        note.write_text(json.dumps({"start": n["start"], "stop": note.stat().st_mtime}))
    except (OSError, ValueError, KeyError):
      pass
  finish_pending()
  while True:
    sm.update(100)
    t = time.monotonic()
    if t - checked >= CHECK_S:
      checked = t
      on = params.get_bool(PARAM)
      if on and rec is None:
        rec = WavRecording(SELFIE_DIR, time.time())  # noqa: TID251  named for the time of day
        cloudlog.event("selfie: recording", name=rec.name)
      elif not on and rec is not None:
        rec.finish(time.time())  # noqa: TID251
        cloudlog.event("selfie: stopped", name=rec.name)
        rec = None
        time.sleep(2.0)  # the recorder closes its last minute
        made = finish_pending()
        cloudlog.event("selfie: saved", files=[str(m) for m in made])
    if rec is not None and sm.updated['rawAudioData']:
      rec.add(bytes(sm['rawAudioData'].data))


if __name__ == "__main__":
  main()
