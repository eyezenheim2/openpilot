"""Watch the last drive's video on the comma's screen while parked, GoPro style: `touch /dev/shm/dashcam_play` over SSH.

The screen (selfdrive/ui/mici/layouts/video_player.py) starts this when the player opens and stops it when it closes.
It finds the newest drive in HD/<Camera>/ (the USB card if one is plugged in, else the comma's own storage), plays it
one minute file after another, and jumps wherever the slider is dragged to. The whole drive is one timeline: minutes
less than dashcam.GAP_S apart belong to the same drive.

Talking to the screen, all in /dev/shm:
  dashcam_player_cmd.json  from the screen: {'alive': monotonic, 'cam': 'front', 'seek': s, 'seq': n, 'playing': bool}
                           'seek' is applied when 'seq' changes. No 'alive' for ALIVE_S: the screen's gone, exit.
  dashcam_player.json      to the screen: state, the cameras, where it is, how long the drive is, its start time
  dashcam_player.rgba      the picture: width, height, frame counter (blindspot_indicator.PREVIEW_HEADER), then RGBA

The card: after a drive it's put away (unmounted) so it can be pulled. If it is, it's mounted again here, and put away
again on exit (only if this mounted it and nothing is recording to it). While the drive's last minutes are still being
saved (dashcam.py finish), this waits for that first: the finish puts the card away when it's done.

HD minutes are the cameras' own JPEGs in an .mp4, so every frame is a keyframe: a seek is exact, and decoding is a
JPEG at 1/2 or 1/4 scale (draft mode), a few ms. Minutes still in .avi (not converted yet) aren't shown.
"""
import json
import os
import signal
import struct
import time
from io import BytesIO
from pathlib import Path

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.dashcam import dashcam, storage

CMD_PATH = '/dev/shm/dashcam_player_cmd.json'
STATUS_PATH = '/dev/shm/dashcam_player.json'
FRAME_PATH = '/dev/shm/dashcam_player.rgba'
CAM_STATUS_PATH = '/dev/shm/blindspot_status.json'  # blindspotd: is it recording right now
HEADER = struct.Struct('<HHI')  # width, height, frame counter (the same as the blind-spot previews)
OUT_W = 480  # the picture's width: the screen is 536x240, so 480x270 (16:9) is already more than it shows
ALIVE_S = 3.0  # the screen sends a heartbeat every half second: none for this long, it's gone
MAX_FPS = 20.0  # pictures a second at most (the cameras record 30; 20 looks smooth and keeps the comma cool)
STATUS_EVERY = 0.25
MINUTE_S = 60.0
DRIVE_GAP_S = dashcam.GAP_S  # minutes further apart than this (after the end of one): a different drive
CAM_ORDER = ('front', 'left', 'right', 'rear')
WAIT_FINISH_S = 600.0  # the drive's last minutes being saved: wait at most this long


# ---------------------------------------------------------------- finding the last drive

def minutes(root: Path) -> list[tuple[float, str, Path]]:
  """(start, camera, path) of every HD minute (.mp4) under root, oldest first."""
  out = []
  hd = root / dashcam.HD
  for cam, folder in dashcam.CAM_DIRS.items():
    d = hd / folder
    if not d.is_dir():
      continue
    try:
      names = os.listdir(d)
    except OSError:
      continue
    for name in names:
      m = dashcam.MINUTE_RE.match(name)
      if not m or m.group(3) != 'mp4':
        continue
      try:
        out.append((dashcam.parse_stamp(m.group(1)), cam, d / name))
      except (ValueError, OverflowError):
        continue
  out.sort(key=lambda x: (x[0], x[1]))
  return out


def last_drive(found: list[tuple[float, str, Path]], gap: float = DRIVE_GAP_S) -> dict | None:
  """The newest drive: {'start': wall time, 'duration': s, 'cams': {cam: [(offset s, path), ...]}}, None if no video.
  Going back from the newest minute, a minute belongs to the drive while it starts within a minute + gap of the
  next one (any camera), so a camera that dropped out for a bit doesn't cut the drive in two."""
  if not found:
    return None
  starts = sorted({t for t, _, _ in found})
  first = starts[-1]
  for t in reversed(starts[:-1]):
    if first - t > MINUTE_S + gap:
      break
    first = t
  cams: dict[str, list[tuple[float, Path]]] = {}
  for t, cam, path in found:
    if t >= first:
      cams.setdefault(cam, []).append((t - first, path))
  end = max(off for lst in cams.values() for off, _ in lst) + MINUTE_S
  ordered = {c: cams[c] for c in CAM_ORDER if c in cams}
  return {'start': first, 'duration': end, 'cams': ordered}


def locate(parts: list[tuple[float, Path]], pos: float, length: float = MINUTE_S) -> tuple[int, float] | None:
  """(which minute, seconds into it) for pos seconds into the drive. In a gap between minutes: the next one's start.
  None past the end."""
  for i, (off, _) in enumerate(parts):
    if pos < off:
      return i, 0.0
    if pos < off + length:
      return i, pos - off
  return None


def pick_root() -> tuple[Path | None, bool]:
  """(where the videos are, mounted the card here). The card if one is plugged in and has video, else the comma."""
  if storage.usb_disks():
    was = storage.is_mounted()
    card = storage.mount_card()
    if card is not None:
      if minutes(card):
        return card, not was
      if not was:
        storage.unmount_card()
  return (dashcam.INTERNAL_ROOT if minutes(dashcam.INTERNAL_ROOT) else None), False


def recorder_busy(path: str | None = None) -> bool:
  """blindspotd is recording (to the card), so the card must stay mounted."""
  try:
    with open(path or CAM_STATUS_PATH) as f:
      st = json.load(f)
    return st.get('state') in ('recording', 'reconnecting') and time.monotonic() - float(st.get('time', 0)) < 5.0
  except (OSError, ValueError):
    return False


# ---------------------------------------------------------------- pictures

def frame_rgba(jpeg: bytes, width: int = OUT_W) -> tuple[int, int, bytes] | None:
  """(width, height, RGBA) of a camera JPEG at `width` wide. Draft mode decodes 1080p at 1/4 and 720p at 1/2 scale."""
  from PIL import Image
  from openpilot.tools.blindspot.uvc_grab import ensure_dht
  try:
    im = Image.open(BytesIO(ensure_dht(jpeg)))
    w, h = im.size
    size = (width, max(2, round(width * h / w)))
    im.draft('RGB', size)
    im = im.convert('RGB')
    if im.size != size:
      im = im.resize(size)
    return size[0], size[1], im.convert('RGBA').tobytes()
  except Exception:
    return None


def write_frame(w: int, h: int, rgba: bytes, counter: int, path: str | None = None) -> None:
  path = path or FRAME_PATH
  tmp = f"{path}.tmp"
  try:
    with open(tmp, 'wb') as f:
      f.write(HEADER.pack(w, h, counter) + rgba)
    os.replace(tmp, path)
  except OSError:
    pass


def write_json(data: dict, path: str) -> None:
  tmp = f"{path}.{os.getpid()}.tmp"
  try:
    with open(tmp, 'w') as f:
      json.dump(data, f)
    os.replace(tmp, path)
  except OSError:
    pass


def read_json(path: str) -> dict | None:
  try:
    with open(path) as f:
      d = json.load(f)
    return d if isinstance(d, dict) else None
  except (OSError, ValueError):
    return None


class Minute:
  """One HD minute: the frame for a given second, reading forward while playing and seeking when it jumps."""

  def __init__(self, av, path: Path):
    self.path = path
    self._c = av.open(str(path))
    self._s = self._c.streams.video[0]
    self._tb = float(self._s.time_base)
    d = (self._s.duration * self._tb) if self._s.duration else (self._c.duration / 1e6 if self._c.duration else None)
    self.length = float(d) if d else MINUTE_S
    self._it = None
    self._cur: tuple[float, bytes] | None = None
    self._ahead: tuple[float, bytes] | None = None

  def _read(self) -> tuple[float, bytes] | None:
    for p in self._it:
      if p.pts is None or p.size == 0:
        continue
      return p.pts * self._tb, bytes(p)
    return None

  def _seek(self, t: float) -> None:
    self._c.seek(max(0, int(t / self._tb)), stream=self._s, backward=True, any_frame=True)
    self._it = self._c.demux(self._s)
    self._cur = self._ahead = None

  def frame_at(self, t: float) -> tuple[float, bytes] | None:
    """(its time, JPEG) of the last frame at or before t (the first one if t is before it)."""
    if self._it is None or self._cur is None or t < self._cur[0] or t - self._cur[0] > 2.0:
      self._seek(t)
    while True:
      nxt = self._ahead or self._read()
      self._ahead = None
      if nxt is None:
        return self._cur
      if self._cur is None or nxt[0] <= t + 1e-3:
        self._cur = nxt
        if nxt[0] > t:
          return self._cur
      else:
        self._ahead = nxt
        return self._cur

  def close(self) -> None:
    try:
      self._c.close()
    except Exception:
      pass


# ---------------------------------------------------------------- the player

class Player:
  def __init__(self, drive: dict, av):
    self.drive = drive
    self._av = av
    self.cam = next(iter(drive['cams']))
    self.pos = 0.0
    self.playing = True
    self._minute: Minute | None = None
    self._shown: tuple[str, float] | None = None
    self.counter = 0

  def set_cam(self, cam: str) -> None:
    if cam in self.drive['cams'] and cam != self.cam:
      self.cam = cam
      self._shown = None

  def seek(self, pos: float) -> None:
    self.pos = min(max(0.0, pos), self.drive['duration'])
    self._shown = None

  def advance(self, dt: float) -> None:
    if not self.playing:
      return
    self.pos += dt
    if self.pos >= self.drive['duration']:
      self.pos, self.playing = self.drive['duration'], False  # the end of the drive

  def _open(self, path: Path) -> Minute | None:
    if self._minute is not None and self._minute.path == path:
      return self._minute
    if self._minute is not None:
      self._minute.close()
      self._minute = None
    try:
      self._minute = Minute(self._av, path)
    except Exception as e:
      cloudlog.warning(f"dashcam player: {path.name}: {e}")
    return self._minute

  def picture(self) -> tuple[int, int, bytes] | None:
    """The picture at pos on the current camera, or None if it's the one already shown."""
    parts = self.drive['cams'][self.cam]
    where = locate(parts, self.pos)
    if where is None:
      where = (len(parts) - 1, MINUTE_S)  # past the end: its last picture
    i, t = where
    if t == 0.0 and parts[i][0] > self.pos and self.playing:
      self.pos = parts[i][0]  # a gap in this camera's minutes: skip ahead to where it starts again
    m = self._open(parts[i][1])
    if m is None:
      return None
    try:
      got = m.frame_at(min(t, m.length))
    except Exception as e:
      cloudlog.warning(f"dashcam player: {parts[i][1].name}: {e}")
      return None
    if got is None:
      return None
    key = (str(parts[i][1]), got[0])
    if key == self._shown:
      return None
    self._shown = key
    return frame_rgba(got[1])

  def status(self, root: Path) -> dict:
    return {'state': 'ready', 'time': time.monotonic(), 'cams': list(self.drive['cams']), 'cam': self.cam,
            'pos': self.pos, 'duration': self.drive['duration'], 'start': self.drive['start'],
            'playing': self.playing, 'card': root != dashcam.INTERNAL_ROOT}

  def close(self) -> None:
    if self._minute is not None:
      self._minute.close()
      self._minute = None


def _status(state: str, msg: str = '') -> None:
  write_json({'state': state, 'msg': msg, 'time': time.monotonic()}, STATUS_PATH)


def _alive(cmd: dict | None, started: float) -> bool:
  now = time.monotonic()
  if cmd is None:
    return now - started < ALIVE_S * 2  # the screen hasn't written yet
  return now - float(cmd.get('alive', 0)) < ALIVE_S


def run() -> None:
  started = time.monotonic()
  # the drive's last minutes still being saved: wait (the card is put away when that's done)
  while dashcam.finish_running() and time.monotonic() - started < WAIT_FINISH_S:
    _status('saving', "Saving the drive's video")
    if not _alive(read_json(CMD_PATH), started):
      return
    time.sleep(0.5)

  _status('opening', "Opening the card" if storage.usb_disks() else "Opening the video")
  root, mounted = pick_root()
  try:
    drive = last_drive(minutes(root)) if root is not None else None
    if drive is None:
      _status('none', "No dashcam video yet")
      while _alive(read_json(CMD_PATH), started):
        time.sleep(0.5)
      return
    try:
      av = dashcam._av()
    except ImportError:
      _status('error', "PyAV isn't installed (DASHCAM.md, setting it up)")
      while _alive(read_json(CMD_PATH), started):
        time.sleep(0.5)
      return

    player = Player(drive, av)
    seq = None
    last = time.monotonic()
    next_status = 0.0
    try:
      while True:
        now = time.monotonic()
        cmd = read_json(CMD_PATH)
        if not _alive(cmd, started):
          break
        if cmd is not None:
          if cmd.get('cam'):
            player.set_cam(str(cmd['cam']))
          if cmd.get('seq') != seq:
            seq = cmd.get('seq')
            if cmd.get('seek') is not None:
              player.seek(float(cmd['seek']))
          want = bool(cmd.get('playing', True))
          if want and not player.playing and player.pos >= drive['duration']:
            player.seek(0.0)  # play again from the start
          player.playing = want
        player.advance(now - last)
        last = now
        pic = player.picture()
        if pic is not None:
          player.counter += 1
          write_frame(*pic, player.counter)
        if now >= next_status:
          write_json(player.status(root), STATUS_PATH)
          next_status = now + STATUS_EVERY
        time.sleep(max(0.0, 1.0 / MAX_FPS - (time.monotonic() - now)))
    finally:
      player.close()
  finally:
    if mounted and not recorder_busy() and not dashcam.finish_running():
      storage.unmount_card()
      if not storage.is_mounted():
        dashcam.write_status('saved', True, card_removable=True)  # the home screen: "Card safe to pull"


def _stop(*_) -> None:
  raise SystemExit(0)  # the screen closed the player: the finally blocks put the card away


def main() -> None:
  signal.signal(signal.SIGTERM, _stop)
  try:
    os.nice(5)
  except OSError:
    pass
  try:
    run()
  except SystemExit:
    pass
  except Exception as e:
    cloudlog.exception(f"dashcam player: {e}")
    _status('error', "Couldn't play the video")
  finally:
    try:
      os.remove(FRAME_PATH)
    except OSError:
      pass


if __name__ == '__main__':
  main()
