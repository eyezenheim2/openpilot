#!/usr/bin/env python3
"""Home sentry: one low-res video of all three cameras a minute (AVI), the sound beside it, and the same picture on
comma connect. No HEVC: loggerd records no camera at home with sentry on (loggerd.h camera_recorded).

At home (HomeOnroadActive) in smart camera mode with sentry on (BlindspotCamSentry), this takes the road, wide and
driver cameras straight from camerad and puts them side by side (sentry_grid.py: 1052 x 660, 10 fps), whichever view
is on the screen. loggerd still starts a realdata folder each minute (its logs); each one is a sentry minute:

  /data/media/0/sentry/video/sentry_2026-12-07_05-30-12.avi   the three cameras (MJPEG AVI, plays in VLC)
  /data/media/0/sentry/audio/sentry_2026-12-07_05-30-12.wav   the mic for that minute

With an SD card in (mounted at /mnt/external_realdata) they go to its sentry folder instead, same layout:
/mnt/external_realdata/sentry/video/... The card is checked at the start of each minute.

comma connect (only with "Sentry to comma connect" on, SentryConnectUpload; off by default, since sentry runs on a
power bank: nothing is encoded for connect, each minute's realdata folder is deleted, and nothing uploads): the same cameras, plus each USB camera that's recording (usb_share.py, from blindspotd), are encoded
as H.264 at 526 x 330 (sentry_grid.ConnectGrid: 2 x 2, 3 x 2 or 4 x 2 squares) (with PyAV and libx264) and becomes that
minute's qcamera.ts in its realdata folder, so connect plays the three cameras. The folder keeps only its qlog and
that qcamera.ts (the rlog goes). Until it's in place the folder holds a sentry.lock, so the uploader and the connect
overlay (connect_overlay.py) leave it alone; the qcamera.ts is marked done for the overlay (user.overlay), and the
folder is marked user.sentry so the dashcam's Google Drive videos skip it. Without PyAV the folder is deleted, as
before.

Drives are never touched: only folders that appear while a home sentry recording runs are taken. Selfie recordings
are separate (selfie_rec.py). The deleter frees space by deleting the oldest sentry minutes too, on the comma and on
the SD card (deleter.py). Minutes from before this change (narrow/wide/dm .hevc folders) are deleted the same way.
"""
import json
import os
import shutil
import signal
import time
import wave
from datetime import datetime
from pathlib import Path

SENTRY_DIR = Path('/data/media/0/sentry')
SD_ROOT = Path('/mnt/external_realdata')
SD_SENTRY = "sentry"  # SD_ROOT/sentry: the deleter leaves this folder out of the SD card's drive folders
LOG_ROOT = Path('/data/media/0/realdata')
CAMERAS = {"fcamera.hevc": "narrow", "ecamera.hevc": "wide", "dcamera.hevc": "dm"}  # before: HEVC (still moved)
VIDEO = "video"
AUDIO = "audio"
FOLDERS = (VIDEO, AUDIO, *CAMERAS.values())
CONNECT = ".connect"  # SENTRY_DIR/.connect/<realdata folder>.ts: the qcamera.ts while it's being made
PENDING = ".pending.json"  # realdata folder -> its sentry name, so a restart still finishes them
HOLD = "sentry.lock"  # in the realdata folder until its qcamera.ts is in: the uploader skips folders with a .lock
SENTRY_ATTR = "user.sentry"  # on the realdata folder: a sentry minute, not a drive (dashcam.qcam_segments)
OVERLAY_ATTR = "user.overlay"  # connect_overlay.ATTR
KEEP = ("qlog", "qlog.zst", "qcamera.ts")  # what connect needs of a sentry minute
RATE = 16000  # micd's rawAudioData
POLL_S = 0.5


def is_home_sentry(params) -> bool:
  """Sentry recording at home: the smart camera's road / wide / driver / all views (not the selfie view), or sentry
  alone. Or in the car with the car off and no USB camera (car_sentry.py, CarSentryActive). Always all three cameras."""
  if not params.get_bool("HomeOnroadActive") or params.get_bool("SmartCameraSwitching"):
    return False
  if params.get_bool("CarSentryActive") or not (params.get_bool("SmartCameraMode") or params.get_bool("SelfieCam")):
    return params.get_bool("BlindspotCamSentry")  # sentry alone (no smart camera mode), or in the car: all three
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
  """loggerd is still writing it (a .lock file in it, other than this one's hold)."""
  try:
    return any(n.endswith('.lock') and n != HOLD for n in os.listdir(d))
  except OSError:
    return False


def is_sentry_folder(d: Path) -> bool:
  try:
    return os.getxattr(d, SENTRY_ATTR) == b'1'
  except OSError:
    return False


def _mark_overlay_done(fn: Path) -> None:
  """connect_overlay.py's mark (ATTR, DONE): already drawn, so it isn't redrawn and the uploader doesn't wait on it."""
  try:
    os.setxattr(fn, OVERLAY_ATTR, b'1')
  except OSError:
    pass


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

  def connect_ts(self, segment: str) -> Path:
    return self.root / CONNECT / f"{segment}.ts"

  def track(self, segment: str, name: str, dest: Path | None = None) -> None:
    if segment in self.pending:
      return
    d = self.log_root / segment
    try:
      (d / HOLD).touch()
      os.setxattr(d, SENTRY_ATTR, b'1')
    except OSError:
      pass
    self.pending[segment] = [name, str(dest or self.root)]
    self._save()

  def _move_hevc(self, d: Path, name: str, dest: Path) -> None:
    """Minutes recorded before this change: their HEVC files into narrow / wide / dm."""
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

  def move_finished(self, busy: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """Every tracked minute that loggerd has closed and this is done writing (not in busy): its qcamera.ts into the
    realdata folder (all else but the qlog deleted), or without one the folder deleted."""
    done = []
    for segment, (name, dest_s) in list(self.pending.items()):
      if segment in busy:
        continue
      d, dest, ts = self.log_root / segment, Path(dest_s), self.connect_ts(segment)
      if d.exists() and is_open(d):
        continue
      if d.exists():
        self._move_hevc(d, name, dest)
        if ts.exists() and ts.stat().st_size > 0:
          _mark_overlay_done(ts)
          os.replace(ts, d / "qcamera.ts")
          for f in d.iterdir():
            if f.name not in KEEP and f.name != HOLD:
              if f.is_dir():
                shutil.rmtree(f, ignore_errors=True)
              else:
                f.unlink(missing_ok=True)
          (d / HOLD).unlink(missing_ok=True)  # last: now the uploader may send it
        else:
          shutil.rmtree(d, ignore_errors=True)
      ts.unlink(missing_ok=True)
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


class VideoMinute:
  """One sentry minute's pictures: the AVI in <root>/video, and comma connect's .ts when an encoder is there."""
  def __init__(self, root: Path, name: str, ts_path: Path | None, av=None, fallback: Path | None = None):
    from openpilot.selfdrive.dashcam import sentry_grid
    from openpilot.selfdrive.dashcam.avi import MjpegAviWriter
    self.path = root / VIDEO / f"{name}.avi"
    try:
      self.path.parent.mkdir(parents=True, exist_ok=True)
      self.avi = MjpegAviWriter(self.path, sentry_grid.W, sentry_grid.H, sentry_grid.FPS, measure=True)
    except OSError:
      if fallback is None:
        raise
      self.path = fallback / VIDEO / f"{name}.avi"  # SD card pulled or full: on the comma
      self.path.parent.mkdir(parents=True, exist_ok=True)
      self.avi = MjpegAviWriter(self.path, sentry_grid.W, sentry_grid.H, sentry_grid.FPS, measure=True)
    self.ts = None
    self.connect = sentry_grid.ConnectGrid()
    if ts_path is not None and av is not None:
      try:
        ts_path.parent.mkdir(parents=True, exist_ok=True)
        self.ts = sentry_grid.TsWriter(ts_path, av)
      except Exception:
        self.ts = None
    self.last_sync = time.monotonic()

  def add(self, grid, t: float, usb: list | None = None) -> None:
    """usb: the USB cameras' frames for connect (usb_share.fresh())."""
    self.avi.write(grid.jpeg())
    if time.monotonic() - self.last_sync > 10:
      self.avi.sync()  # a power cut loses 10 s at most
      self.last_sync = time.monotonic()
    if self.ts is not None:
      try:
        self.ts.add(self.connect.compose(grid, usb or []), t)
      except Exception:
        self.ts = None  # connect gets no video for this minute; the AVI goes on

  def close(self) -> None:
    try:
      self.avi.close()
    finally:
      if self.ts is not None:
        try:
          self.ts.close()
        except Exception:
          pass
    if self.avi.frames == 0:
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


def _cameras():
  from msgq.visionipc import VisionIpcClient
  from openpilot.cereal.visionipc import VisionStreamType
  from openpilot.selfdrive.dashcam import sentry_grid as g
  # no driver camera: it's never recorded (Dec 15 2026, the driver's ask), so its square stays blank
  return {g.ROAD: VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_NARROW_ROAD, True),
          g.WIDE: VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_WIDE_ROAD, True)}


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.dashcam import sentry_grid, small, usb_share

  def stop(*_):
    raise SystemExit
  signal.signal(signal.SIGTERM, stop)  # leaving home: close the minute's files properly

  params = Params()
  audio_sock = messaging.sub_sock('rawAudioData', conflate=False)
  av = small._av() if small.have_encoder() else None
  if av is None:
    cloudlog.warning("sentry: no H.264 encoder (PyAV with libx264): no sentry video on comma connect")
  store = SentryStore()
  store.move_finished()  # minutes left from before a restart
  # folders already there aren't this recording's (a drive, or an earlier one), except one still being written:
  # the recorder may have started its first minute just before this did
  known = {seg for seg in store.segments() if not is_open(store.log_root / seg)}
  cams = _cameras()
  grid = sentry_grid.Grid()
  audio: AudioMinute | None = None
  video: VideoMinute | None = None
  video_seg: str | None = None
  active, checked, next_frame, next_want = False, 0.0, time.monotonic(), 0.0

  def close_minute():
    nonlocal audio, video, video_seg
    for f in (audio, video):
      if f is not None:
        try:
          f.close()
        except Exception:
          cloudlog.exception("sentry: closing a minute")
    audio = video = video_seg = None

  try:
    while True:
      t = time.monotonic()
      if t - checked >= POLL_S:
        checked = t
        active = is_home_sentry(params)
        now = store.segments()
        for segment in sorted(now - known):
          if active:
            close_minute()
            name = minute_name(time.time())  # noqa: TID251  named for the time of day it started
            dest = sentry_root()
            store.track(segment, name, dest)
            try:
              to_connect = av if params.get_bool("SentryConnectUpload") else None  # off: no upload, less battery
              video = VideoMinute(dest, name, store.connect_ts(segment), to_connect, fallback=store.root)
              video_seg = segment
            except Exception:
              cloudlog.exception("sentry: can't start the video")
            try:
              audio = AudioMinute(dest, name)
            except OSError:
              audio = AudioMinute(store.root, name)
            cloudlog.event("sentry: minute", segment=segment, name=name, connect=bool(video and video.ts))
        known = now
        if not active and (audio is not None or video is not None):
          close_minute()
        try:
          store.move_finished(busy={video_seg} if video_seg else set())
        except OSError:
          cloudlog.exception("sentry: could not finish a minute")

      for m in messaging.drain_sock(audio_sock):
        if audio is not None:
          audio.add(bytes(m.rawAudioData.data))

      if video is not None and t >= next_frame:
        next_frame = max(next_frame + 1 / sentry_grid.FPS, t)
        for i, c in cams.items():
          if not c.is_connected() and not c.connect(False):
            continue
          buf = c.recv(timeout_ms=0)
          if buf is not None:
            try:
              grid.put(i, buf)
            except Exception:
              cloudlog.exception(f"sentry: camera {i} frame")
        grid.clock(time.time())  # noqa: TID251
        if t >= next_want and video.ts is not None:
          usb_share.want()  # blindspotd: keep the USB cameras' frames coming for connect
          next_want = t + 1.0
        try:
          video.add(grid, t, usb_share.fresh() if video.ts is not None else None)
        except OSError:
          cloudlog.exception("sentry: writing the video")
          close_minute()
      time.sleep(max(0.0, min(next_frame, checked + POLL_S) - time.monotonic()) if video is not None else 0.05)
  finally:
    close_minute()


if __name__ == "__main__":
  main()
