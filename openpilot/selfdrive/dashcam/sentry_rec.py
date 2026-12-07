#!/usr/bin/env python3
"""Sentry recordings at home go to their own folders, one file a minute per camera, on the SD card if one is in.

At home (HomeOnroadActive) in smart camera mode with sentry on (BlindspotCamSentry), loggerd records the camera(s) on
the screen into /data/media/0/realdata like a drive, one folder a minute. This moves each finished minute out of there:

  /data/media/0/sentry/narrow/sentry_2026-12-07_05-30-12.hevc   road camera  (fcamera.hevc)
  /data/media/0/sentry/wide/sentry_2026-12-07_05-30-12.hevc     wide camera  (ecamera.hevc)
  /data/media/0/sentry/dm/sentry_2026-12-07_05-30-12.hevc       driver camera (dcamera.hevc)
  /data/media/0/sentry/audio/sentry_2026-12-07_05-30-12.wav     the mic for that minute

With an SD card in (mounted at /mnt/external_realdata) they go to its sentry folder instead, same layout:
/mnt/external_realdata/sentry/narrow/... The card is checked at the start of each minute.

and then deletes the minute's folder in realdata (its logs and small qcamera are not kept). Same name = same minute.
Drives are never touched: only folders that appear while a home sentry recording runs are moved.
Selfie recordings are separate and continuous (selfie_rec.py, /data/media/0/selfie). The deleter frees space by
deleting the oldest sentry minutes too, on the comma and on the SD card (deleter.py).
"""
import json
import os
import shutil
import time
import wave
from datetime import datetime
from pathlib import Path

SENTRY_DIR = Path('/data/media/0/sentry')
SD_ROOT = Path('/mnt/external_realdata')
SD_SENTRY = "sentry"  # SD_ROOT/sentry: the deleter leaves this folder out of the SD card's drive folders
LOG_ROOT = Path('/data/media/0/realdata')
CAMERAS = {"fcamera.hevc": "narrow", "ecamera.hevc": "wide", "dcamera.hevc": "dm"}
AUDIO = "audio"
FOLDERS = (*CAMERAS.values(), AUDIO)
PENDING = ".pending.json"  # realdata folder -> its sentry name, so a restart still moves them
RATE = 16000  # micd's rawAudioData
POLL_S = 0.5
WAV_HEADER = 44


def is_home_sentry(params) -> bool:
  """Sentry recording at home: the smart camera's road / wide / driver / all views (not the selfie view)."""
  if not params.get_bool("HomeOnroadActive") or params.get_bool("SmartCameraSwitching"):
    return False
  if not params.get_bool("SmartCameraMode") or params.get_bool("SelfieCam"):
    return False
  if params.get("SmartCameraView", return_default=True) == 2:
    return False  # the driver view alone is the selfie view: recorded with its record button
  return params.get_bool("BlindspotCamSentry")


def sentry_root(sd_root: Path = SD_ROOT, internal: Path = SENTRY_DIR) -> Path:
  """Where new sentry minutes go: the SD card when one is mounted, else the comma's storage."""
  try:
    if sd_root.is_mount():
      return sd_root / SD_SENTRY
  except OSError:
    pass
  return internal


def minute_name(t: float) -> str:
  return "sentry_" + datetime.fromtimestamp(t).strftime("%Y-%m-%d_%H-%M-%S")


def is_segment(d: Path) -> bool:
  route, sep, seg = d.name.rpartition('--')
  return bool(sep and route and seg.isdigit())


def is_open(d: Path) -> bool:
  """loggerd is still writing it (a .lock file in it)."""
  try:
    return any(n.endswith('.lock') for n in os.listdir(d))
  except OSError:
    return False


class SentryStore:
  def __init__(self, root: Path = SENTRY_DIR, log_root: Path = LOG_ROOT):
    self.root, self.log_root = root, log_root
    self.pending: dict[str, list[str]] = {}  # realdata folder -> [sentry name, folder it goes to]
    try:
      for k, v in json.loads((root / PENDING).read_text()).items():
        self.pending[str(k)] = [str(v[0]), str(v[1])] if isinstance(v, list) else [str(v), str(root)]
    except (OSError, ValueError, AttributeError, IndexError, TypeError):
      pass

  def _save(self) -> None:
    self.root.mkdir(parents=True, exist_ok=True)
    tmp = self.root / (PENDING + ".tmp")
    tmp.write_text(json.dumps(self.pending))
    tmp.replace(self.root / PENDING)

  def segments(self) -> set[str]:
    try:
      return {d.name for d in self.log_root.iterdir() if d.is_dir() and is_segment(d)}
    except OSError:
      return set()

  def track(self, segment: str, name: str, dest: Path | None = None) -> None:
    if segment not in self.pending:
      self.pending[segment] = [name, str(dest or self.root)]
      self._save()

  def move_finished(self) -> list[str]:
    """Every tracked minute loggerd has closed: camera files into their folders, the realdata folder deleted."""
    done = []
    for segment, (name, dest_s) in list(self.pending.items()):
      d, dest = self.log_root / segment, Path(dest_s)
      if d.exists() and is_open(d):
        continue
      if d.exists():
        for fn, folder in CAMERAS.items():
          src = d / fn
          if src.exists():
            try:
              (dest / folder).mkdir(parents=True, exist_ok=True)
              shutil.move(str(src), str(dest / folder / f"{name}.hevc"))
            except OSError:
              if dest == self.root:
                raise
              (self.root / folder).mkdir(parents=True, exist_ok=True)  # SD card pulled or full: kept on the comma
              shutil.move(str(src), str(self.root / folder / f"{name}.hevc"))
        shutil.rmtree(d, ignore_errors=True)
      del self.pending[segment]
      done.append(name)
    if done:
      self._save()
    return done


class AudioMinute:
  """The mic for one sentry minute: int16 mono at RATE into sentry/audio/<name>.wav (deleted if nothing came in)."""
  def __init__(self, root: Path, name: str):
    (root / AUDIO).mkdir(parents=True, exist_ok=True)
    self.path = root / AUDIO / f"{name}.wav"
    self.w = wave.open(str(self.path), 'wb')
    self.w.setnchannels(1)
    self.w.setsampwidth(2)
    self.w.setframerate(RATE)
    self.frames = 0

  def add(self, pcm: bytes) -> None:
    self.w.writeframes(pcm)
    self.frames += len(pcm) // 2

  def close(self) -> None:
    self.w.close()
    if self.frames == 0:
      self.path.unlink(missing_ok=True)


def minutes(root: Path = SENTRY_DIR) -> list[tuple[float, str]]:
  """(time, name) of every saved sentry minute, oldest first."""
  found: dict[str, float] = {}
  for folder in FOLDERS:
    try:
      for f in (root / folder).iterdir():
        if f.name.startswith("sentry_"):
          try:
            t = f.stat().st_mtime
          except OSError:
            continue
          found[f.stem] = min(t, found.get(f.stem, t))
    except OSError:
      continue
  return sorted((t, n) for n, t in found.items())


def delete_minute(name: str, root: Path = SENTRY_DIR) -> None:
  for folder in FOLDERS:
    for f in (root / folder).glob(f"{name}.*"):
      f.unlink(missing_ok=True)


def delete_oldest_if_older(than: float | None, root: Path = SENTRY_DIR) -> str | None:
  """For the deleter when space runs low: deletes the oldest sentry minute if it's older than `than` (the oldest
  realdata folder's time; None: no realdata left). Returns the name deleted."""
  m = minutes(root)
  if not m or (than is not None and m[0][0] > than):
    return None
  delete_minute(m[0][1], root)
  return m[0][1]


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  params = Params()
  sm = messaging.SubMaster(['rawAudioData'], poll='rawAudioData')
  store = SentryStore()
  store.move_finished()  # minutes left from before a restart
  # folders already there aren't this recording's (a drive, or an earlier one), except one still being written:
  # the recorder may have started its first minute just before this did
  known = {seg for seg in store.segments() if not is_open(store.log_root / seg)}
  audio: AudioMinute | None = None
  active, checked = False, 0.0
  while True:
    sm.update(100)
    t = time.monotonic()
    if t - checked >= POLL_S:
      checked = t
      active = is_home_sentry(params)
      now = store.segments()
      for segment in sorted(now - known):
        if active:
          name = minute_name(time.time())  # noqa: TID251  named for the time of day it started
          dest = sentry_root()
          store.track(segment, name, dest)
          if audio is not None:
            audio.close()
          try:
            audio = AudioMinute(dest, name)
          except OSError:
            audio = AudioMinute(store.root, name)
          cloudlog.event("sentry: minute", segment=segment, name=name)
      known = now
      if not active and audio is not None:
        audio.close()
        audio = None
      try:
        store.move_finished()
      except OSError:
        cloudlog.exception("sentry: could not move a minute")
    if audio is not None and sm.updated['rawAudioData']:
      audio.add(bytes(sm['rawAudioData'].data))


if __name__ == "__main__":
  main()
