"""The dashcam's folders, on the USB card (its top level) or, without one, /data/media/0/dashcam:

  HD/Front/2026-12-04_08-39-39_front.mp4        1-minute HD videos, as the camera sent them (MJPEG in an .mp4)
  LowRes/Front/2026-12-04_08-39-39_front.mp4    the same minute, small: 480x270 (4:3 cameras 360x270), 15 fps, H.264
  Upload/Front/2026-12-04_08-39-39_front_5minute.mp4   five LowRes minutes joined, for Google Drive
  (Left, Right, Rear alike; a single unnamed camera counts as Front)

  qcamera/GH014301.MP4                                five minutes of the comma's own road camera (its qcamera.ts,
                                                      openpilot's small video), joined, with openpilot's data drawn
                                                      on (qcam_overlay.py); uploaded, and kept. Only on the
                                                      comma (/data/media/0/dashcam/qcamera), never the card;
                                                      the newest drive first. GoPro-style names in filming
                                                      order: GH + drive (route counter) + part (GOPRO_RE)

Google Drive gets only these: Comma-Dashcam/qcamera/GH014301.MP4 (the Front / Left /
Right 5-minute videos stay on the card: UPLOAD_CAMERAS) (an .mp4, not openpilot's
.ts, so Google Drive and phones play it).

The recorder (blindspotd.py) writes each minute to a hidden working file in HD/<Camera>/
(.rec_<camera>_<boot>_<monotonic ms>_<wall s>.avi). smalld.py, all the time it runs, turns finished ones into the HD
and LowRes videos, joins every five LowRes minutes into an Upload video and, while the comma is online, uploads
those. When you park, `python -m openpilot.selfdrive.dashcam.dashcam finish <folder>` does the rest of the drive
(the last minute, a shorter last Upload video), uploads it if online, and puts the card away.

Names are the minute's real start. After a reboot the comma's clock can be weeks off until GPS or the internet sets
it, so a working file is named with the boot and the monotonic clock, and named for real once the time is known
(CLOCK_PATH, written by smalld.py from GPS or internet time; or the system clock once it's synchronized).
"""
import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import time
from fractions import Fraction
from pathlib import Path

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.dashcam import audio, sentry_rec, storage
from openpilot.selfdrive.dashcam.avi import read_avi

INTERNAL_ROOT = storage.INTERNAL_DIR  # /data/media/0/dashcam
OLD_DIRS = (Path('/data/media/0/blindspot'),)  # the old rec_... layout, removed (and the card's blindspot/)
HD, LOWRES, UPLOAD = 'HD', 'LowRes', 'Upload'
QCAM = 'qcamera'
REALDATA = Path('/data/media/0/realdata')  # openpilot's own drive segments: <route>--<n>/qcamera.ts, a minute each
QCAM_DONE_S = 90.0  # a segment's qcamera.ts untouched this long is finished (the newest one is being written)
QCAM_GAP_S = 150.0  # openpilot minutes further apart than this aren't joined (a stop); a restart's new route is joined on
QCAM_BACKLOG_S = 7 * 86400.0  # drives older than this aren't made (the start mark can be stale)
REDO_PARAM = 'DashcamQcamRedo'
QCAM_FINAL_S = 300.0  # at park, qcamera videos for this long at most before the card is put away (the rest later)
QCAM_RE = re.compile(r'^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_qcamera_5minute(?:_\d+)?\.mp4$')
# GoPro-style names, in filming order by name: GH + the drive (openpilot's route counter, 4 digits) + the part (2):
# GH014301.MP4, GH014302.MP4, ... GH014401.MP4. (A real GoPro puts the part first, which sorts drives apart.)
GOPRO_RE = re.compile(r'^GH(\d{4})(\d{2})(?:_\d+)?\.MP4$')
GOPRO = storage.DATA_DIR / 'gopro.json'  # {'routes': {route: drive}, 'offset': n, 'top': [drive, real time]}
VIDEOS = '.videos.json'  # in qcamera/: {video: [its minutes]}, so a redo deletes exactly the videos of its minutes
QCAM_TS_RE = re.compile(r'^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_qcamera_5minute(?:_\d+)?\.ts$')  # made before: .mp4 now
MP4_OPTIONS = {'movflags': '+faststart'}  # the index at the front: Google Drive and phones start playing right away
CAM_DIRS = {'front': 'Front', 'left': 'Left', 'right': 'Passenger', 'rear': 'Rear'}
REMOTE_FOLDER = 'Comma-Dashcam'
CHUNK = 5  # minutes per Upload video
GAP_S = 90.0  # minutes further apart than this aren't joined (a stop, a restart): the Upload video ends there
MINUTE_MAX_S = 65.0  # the sound taken for a minute: its video is 60 s (cut to the picture's length)
ACTIVE_S = 20.0  # a working file written to this recently is still being recorded
LOCK_PATH = '/dev/shm/dashcam.lock'
CLOCK_PATH = '/dev/shm/dashcam_clock.json'  # {'boot': ..., 'offset': wall - monotonic}, from smalld.py
SYNCED_FLAG = Path('/run/systemd/timesync/synchronized')
STATUS_PATH = '/dev/shm/blindspot_stitch.json'  # the screen's "Saving video" pill (blindspot_indicator.py)
RUNNING_PATH = '/dev/shm/dashcam_finish.pid'
JOINED = '.joined'  # in Upload/<Camera>/: the LowRes minutes already in an Upload video
UPLOADED = '.uploaded'  # in Upload/<Camera>/: the Upload videos already in Google Drive
WORK_RE = re.compile(r'^\.rec_([a-z]+)_([0-9a-f]{8})_(\d+)_(\d+)\.avi$')
STAMP = '%Y-%m-%d_%H-%M-%S'
MINUTE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_([a-z]+)(?:_\d+)?\.(mp4|avi)$')
UPLOAD_RE = re.compile(r'^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_([a-z]+)_5minute(?:_\d+)?\.mp4$')


# ---------------------------------------------------------------- where and what

def cam_key(role: str | None) -> str:
  return role if role in CAM_DIRS else 'front'


def cam_dir(role: str | None) -> str:
  return CAM_DIRS[cam_key(role)]


def boot_id() -> str:
  try:
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip().replace('-', '')[:8]
  except OSError:
    return '00000000'


def work_path(root: Path, role: str | None, mono: float, wall: float) -> Path:
  """Where the recorder writes this minute until it's named for real."""
  d = root / HD / cam_dir(role)
  d.mkdir(parents=True, exist_ok=True)
  return d / f".rec_{cam_key(role)}_{boot_id()}_{int(mono * 1000)}_{int(wall)}.avi"


def roots(card_mounted: bool | None = None) -> list[Path]:
  """The card (if mounted), then the comma's own storage."""
  mounted = storage.is_mounted() if card_mounted is None else card_mounted
  out = [storage.MOUNT_POINT] if mounted else []
  return out + [INTERNAL_ROOT]


def stamp(wall: float) -> str:
  return time.strftime(STAMP, time.localtime(wall))


def parse_stamp(s: str) -> float:
  return time.mktime(time.strptime(s, STAMP))


def remove_old_layout(card_mounted: bool | None = None) -> list[Path]:
  """The old rec_... folders (blindspot/ on the card and on the comma): deleted, as asked. Returns what went."""
  mounted = storage.is_mounted() if card_mounted is None else card_mounted
  gone = []
  for d in list(OLD_DIRS) + ([storage.MOUNT_POINT / 'blindspot'] if mounted else []):
    if d.is_dir():
      shutil.rmtree(d, ignore_errors=True)
      gone.append(d)
  return gone


# ---------------------------------------------------------------- the time

BOOT_CLOCKS = storage.DATA_DIR / 'boot_clocks.json'  # {boot: offset} of recent boots, kept across reboots
BOOT_CLOCKS_KEEP = 40


def write_clock(offset: float, path: str = CLOCK_PATH, boots: Path = BOOT_CLOCKS) -> None:
  try:
    tmp = f"{path}.tmp"
    with open(tmp, 'w') as f:
      json.dump({'boot': boot_id(), 'offset': offset}, f)
    os.replace(tmp, path)
  except OSError:
    pass
  # and kept for after a reboot: minutes this boot left unnamed (the card put away first) are named right later
  known = boot_clocks(boots)
  if known.get(boot_id()) is None or abs(known[boot_id()] - offset) > 1.0:
    known.pop(boot_id(), None)
    known[boot_id()] = offset
    try:
      boots.parent.mkdir(parents=True, exist_ok=True)
      tmp = boots.with_name(boots.name + '.tmp')
      tmp.write_text(json.dumps(dict(list(known.items())[-BOOT_CLOCKS_KEEP:])))
      os.replace(tmp, boots)
    except OSError:
      pass


def boot_clocks(boots: Path = BOOT_CLOCKS) -> dict[str, float]:
  try:
    return {str(k): float(v) for k, v in json.loads(boots.read_text()).items()}
  except (OSError, ValueError, TypeError, AttributeError):
    return {}


def clock_offset(path: str = CLOCK_PATH, synced_flag: Path = SYNCED_FLAG) -> float | None:
  """wall - monotonic for this boot, once the time is known: smalld's GPS or internet time, or the system clock
  once systemd has synchronized it. None until then."""
  try:
    with open(path) as f:
      d = json.load(f)
    if d.get('boot') == boot_id():
      return float(d['offset'])
  except (OSError, ValueError, KeyError, TypeError):
    pass
  if synced_flag.exists():
    return time.time() - time.monotonic()  # noqa: TID251  (the time of day, by design)
  return None


def minute_start(work: Path, offset: float | None, final: bool) -> float | None:
  """When this working file's minute started (wall clock), or None if that isn't known yet."""
  m = WORK_RE.match(work.name)
  if not m:
    return None
  _, boot, mono_ms, wall = m.groups()
  if boot == boot_id():
    if offset is not None:
      return int(mono_ms) / 1000 + offset
    return None  # not even at park: the time usually comes within a minute (online), and a wrong name can't be fixed
  if (known := boot_clocks(BOOT_CLOCKS).get(boot)) is not None:
    return int(mono_ms) / 1000 + known  # that boot learnt the time later
  return float(wall)  # from before a reboot that never learnt the time: its own clock is all there is


# ---------------------------------------------------------------- the videos

def _av():
  from openpilot.selfdrive.dashcam import small
  return small._av()


def hd_mp4(avi: Path, out: Path, sound: bytes | None = None) -> None:
  """The camera's JPEGs, as they are, in an .mp4 (plays in more players than .avi). Read straight from the file,
  so a minute cut off by a power loss (no index) converts too. sound: the mic's for this minute (audio.py)."""
  from openpilot.selfdrive.dashcam import audio
  av = _av()
  (w, h, fps), frames = read_avi(avi)
  tmp = out.with_name(out.name + '.part')
  tb = Fraction(1, 1000)
  c = av.open(str(tmp), 'w', format='mp4')
  try:
    s = c.add_stream('mjpeg', rate=max(1, round(fps)))
    s.width, s.height, s.pix_fmt, s.time_base = w, h, 'yuvj420p', tb
    snd = audio.Sound(av, c, sound) if sound else None
    n = -1
    for n, jpg in enumerate(frames):
      p = av.Packet(jpg)
      p.pts = p.dts = round(n * 1000 / fps)
      p.time_base, p.stream, p.is_keyframe = tb, s, True
      c.mux(p)
      if snd:
        snd.until(n / fps)
    if snd:
      snd.close((n + 1) / fps)
  finally:
    c.close()
  os.replace(tmp, out)


def join_mp4(parts: list[Path], out: Path) -> None:
  """Videos (LowRes .mp4 minutes, or openpilot's qcamera.ts) one after another in one .mp4, without re-encoding.
  Their sound too, when the first has a track (a minute without one is silent)."""
  av = _av()
  tmp = out.with_name(out.name + '.part')
  o = av.open(str(tmp), 'w', format='mp4', options=dict(MP4_OPTIONS))
  try:
    ov = oa = None
    shift = 0.0  # seconds: where this part starts in the joined video
    last_a = None  # the sound's last dts written (in its time base): never backwards
    for part in parts:
      try:
        with av.open(str(part)) as i:
          iv = i.streams.video[0]
          # each part from 0: an .ts starts its clock wherever the camera was
          base = next((p.dts for p in i.demux(iv) if p.dts is not None), None)
      except Exception as e:  # a minute cut off when the power went: left out
        cloudlog.warning(f"dashcam: {part}: left out of {out.name}: {e}")
        continue
      if base is None:
        continue
      with av.open(str(part)) as i:
        iv = i.streams.video[0]
        ia = i.streams.audio[0] if i.streams.audio else None
        if ov is None:
          ov = o.add_stream_from_template(iv)
          ov.time_base = iv.time_base
          if ia is not None:
            oa = o.add_stream_from_template(ia)
            oa.time_base = ia.time_base
        base_s = float(base * iv.time_base)
        end = shift
        for p in i.demux(*([iv] + ([ia] if ia is not None and oa is not None else []))):
          if p.dts is None:
            continue
          tb = p.stream.time_base
          off = round((shift - base_s) / tb)
          pts = (p.pts if p.pts is not None else p.dts) + off
          dts = p.dts + off
          if p.stream.type == 'video':
            end = max(end, float((pts + (p.duration or 0)) * tb))
            p.pts, p.dts, p.time_base, p.stream = pts, dts, tb, ov
          else:
            if last_a is not None and dts <= last_a:
              continue  # the sound runs a hair past the picture: the overlap dropped
            last_a = dts
            p.pts, p.dts, p.time_base, p.stream = pts, dts, tb, oa
          o.mux(p)
        shift = end
  finally:
    o.close()
  os.replace(tmp, out)


def _unique(path: Path) -> Path:
  if not path.exists():
    return path
  for n in range(2, 100):
    p = path.with_name(f"{path.stem}_{n}{path.suffix}")
    if not p.exists():
      return p
  return path


MAKE_SMALL = False  # the cameras' LowRes minutes and 5-minute Upload videos: off (nothing sends them); HD only


def convert(root: Path, offset: float | None, final: bool = False, now: float | None = None, encode=None,
            mic: bool = True, small_copies: bool | None = None) -> list[Path]:
  """Finished working files -> HD minutes, and LowRes ones when small_copies (MAKE_SMALL). The one still being
  written (and, before the time is known, this boot's) wait. Returns the minutes made (LowRes ones if made, else
  HD)."""
  small_copies = MAKE_SMALL if small_copies is None else small_copies
  from openpilot.selfdrive.dashcam import small
  encode = encode or small.encode
  now = time.time() if now is None else now  # noqa: TID251  (file times are wall clock)
  made = []
  for d in sorted((root / HD).glob('*')) if (root / HD).is_dir() else []:
    for work in sorted(d.glob('.rec_*.avi')):
      m = WORK_RE.match(work.name)
      if not m:
        continue
      try:
        if not final and now - work.stat().st_mtime < ACTIVE_S:
          continue  # still being recorded
      except OSError:
        continue
      start = minute_start(work, offset, final)
      if start is None:
        continue
      cam = m.group(1)
      sound = _sound(d, m, mic) if cam in ('front', 'right') else None  # right: a lone passenger camera has the mic
      name = f"{stamp(start)}_{cam}.mp4"
      hd = _unique(d / name)
      if small_copies:
        low = _unique(root / LOWRES / d.name / name)
        low.parent.mkdir(parents=True, exist_ok=True)
        try:
          if encode([work], low, sound=sound):
            made.append(low)
        except Exception as e:
          cloudlog.warning(f"dashcam: {name}: low-res not made: {e}")
          low.with_name(low.name + '.part').unlink(missing_ok=True)
      try:
        hd_mp4(work, hd, sound)
        work.unlink()
        if not small_copies:
          made.append(hd)
      except Exception as e:  # no PyAV, or a file too broken: keep the camera's own .avi, under its real name
        cloudlog.warning(f"dashcam: {name}: kept as .avi ({e})")
        hd.with_name(hd.name + '.part').unlink(missing_ok=True)
        os.replace(work, _unique(hd.with_suffix('.avi')))
    if mic:
      audio.done_with(d, now)
  return made


def _sound(d: Path, m: re.Match, mic: bool) -> bytes | None:
  """The front minute's stretch of the mic's recording (audio.py), or None."""
  if not mic:
    return None
  _, boot, mono_ms, _ = m.groups()
  try:
    return audio.pcm(d, boot, int(mono_ms) / 1000, MINUTE_MAX_S)
  except OSError:
    return None


def _read_list(p: Path) -> set[str]:
  try:
    return set(p.read_text().split())
  except OSError:
    return set()


def _add_to_list(p: Path, names: list[str]) -> None:
  with open(p, 'a') as f:
    f.write(''.join(n + '\n' for n in names))


def groups(names: list[str], recording: bool, now: float | None = None) -> list[list[str]]:
  """LowRes minutes (sorted names) into Upload videos: five in a row each; a gap between them, or the end of
  recording, ends one early. While that camera is still recording, the last group always waits for its five: the
  LowRes minutes lag behind the recording (made one after another), and closing it on a timer sent up 1-minute
  videos."""
  out, cur, prev = [], [], None
  for n in names:
    t = parse_stamp(MINUTE_RE.match(n).group(1))
    if cur and (prev is None or t - prev > GAP_S):
      out.append(cur)
      cur = []
    cur.append(n)
    prev = t
    if len(cur) == CHUNK:
      out.append(cur)
      cur, prev = [], None
  if cur and not recording:
    out.append(cur)
  return out


def join_ready(root: Path, final: bool = False, now: float | None = None) -> list[Path]:
  """Upload videos for each camera's LowRes minutes not joined yet; returns those made."""
  made = []
  low_root = root / LOWRES
  for d in sorted(low_root.glob('*')) if low_root.is_dir() else []:
    up = root / UPLOAD / d.name
    joined = _read_list(up / JOINED)
    names = sorted(p.name for p in d.glob('*.mp4') if MINUTE_RE.match(p.name) and p.name not in joined)
    recording = not final and any((root / HD / d.name).glob('.rec_*.avi'))
    for g in groups(names, recording, now):
      m = MINUTE_RE.match(g[0])
      out = _unique(up / f"{m.group(1)}_{m.group(2)}_5minute.mp4")
      up.mkdir(parents=True, exist_ok=True)
      try:
        join_mp4([d / n for n in g], out)
      except Exception as e:
        cloudlog.warning(f"dashcam: {out.name} not made: {e}")
        out.with_name(out.name + '.part').unlink(missing_ok=True)
        continue
      _add_to_list(up / JOINED, g)
      made.append(out)
  return made


def qcam_segments(realdata: Path = REALDATA) -> dict[str, list[tuple[int, Path]]]:
  """openpilot's segments with a qcamera.ts, by route, in order: {route: [(n, <route>--<n>/qcamera.ts), ...]}. Where
  connect's copy has the overlay drawn on (connect_overlay.py), its original, qcamera_plain.ts (these videos draw
  their own)."""
  out: dict[str, list[tuple[int, Path]]] = {}
  for d in realdata.iterdir() if realdata.is_dir() else []:
    route, _, n = d.name.rpartition('--')
    if sentry_rec.is_sentry_folder(d):
      continue  # a home sentry minute (its qcamera.ts is the three cameras for connect), not a drive
    q = d / 'qcamera_plain.ts'
    if not q.is_file():
      q = d / 'qcamera.ts'
    if route and n.isdigit() and q.is_file():
      out.setdefault(route, []).append((int(n), q))
  return {r: sorted(v) for r, v in out.items()}


def _qcam_name_by_gps(out: Path, parts) -> Path:
  """The name is from the file's time (the comma's clock, which can be hours off before GPS sets it); when the GPS
  logged in the drive says otherwise, renamed to the GPS's time."""
  tr = next((tr for _, tr in parts if tr is not None), None)
  m = QCAM_RE.match(out.name)
  if tr is None or tr.gps_offset is None or not tr.frame_times or not m:
    return out
  true = tr.frame_times[0] / 1e9 + tr.gps_offset
  if abs(true - parse_stamp(m.group(1))) < 90:
    return out
  new = _unique(out.with_name(f"{stamp(true)}_qcamera_5minute.mp4"))
  try:
    out.rename(new)
    cloudlog.info(f"dashcam: {out.name} -> {new.name} (the GPS's time)")
    return new
  except OSError:
    return out


def _qcam_date(out: Path, t: float) -> None:
  """The file's date = when it was filmed (GPS time), not when it was made: newest drives are made first and redos
  come later, so by made-time they're out of order. rclone carries the date to Google Drive ("Modified"), so Drive,
  Explorer and editors (Filmora) that sort by date put them in the order they were filmed, like by name."""
  try:
    os.utime(out, (t, t))
  except OSError:
    pass


def _qcam_overlay(group: list[tuple[int, Path]], out: Path) -> bool:
  try:
    from openpilot.selfdrive.dashcam import qcam_overlay
    t0 = time.monotonic()
    parts = [(q, qcam_overlay.read_qlog(q.parent)) for _, q in group]
    t1, timing = time.monotonic(), {}
    ok = qcam_overlay.render(parts, out, timing=timing)
    if ok:
      _qcam_name_by_gps(out, parts)  # the old date names only: a GoPro name isn't a time
    for skipped in timing.get('skipped', []):
      cloudlog.warning(f"dashcam: {out.name}: left out {skipped}")
    cloudlog.info(f"dashcam: {out.name}: {time.monotonic() - t0:.0f} s (logs {t1 - t0:.0f} s, drawing {timing.get('draw', 0):.0f} s, "
                  f"decode+encode {time.monotonic() - t1 - timing.get('draw', 0):.0f} s)")
    return ok
  except Exception as e:
    cloudlog.warning(f"dashcam: {out.name}: no overlay ({e})")
    out.with_name(out.name + '.part').unlink(missing_ok=True)
    return False


def qcam_clear_parts(root: Path) -> list[Path]:
  """Half-made qcamera videos (<name>.part) left when a pass was cut off (an update, a reboot, the power): deleted, so
  the minutes are made again. Only called with the dashcam lock held, so none of them is still being written."""
  q = root / QCAM
  gone = []
  for p in q.glob('*.part') if q.is_dir() else []:
    try:
      p.unlink()
      gone.append(p)
    except OSError:
      pass
  return gone


def is_qcam(name: str) -> bool:
  return bool(QCAM_RE.match(name) or GOPRO_RE.match(name))


def drive_number(route: str, real: float, path: Path | None = None) -> int:
  """The drive's number in the GoPro names: openpilot's route counter (route "0000008f--9a85": 143), which goes up
  each time openpilot starts, so the names sort in filming order however late a video is made. Kept per route, so a
  remade video gets the same name. If the counter went back (the comma reset), the numbers carry on from the top for
  drives from then on (resets: [time, offset]); an older drive made late keeps its own number."""
  path = path or GOPRO
  try:
    st = json.loads(path.read_text())
  except (OSError, ValueError):
    st = {}
  routes, resets, top = st.get('routes', {}), st.get('resets', []), st.get('top')
  if route in routes:
    return int(routes[route])
  offset = max([int(o) for t, o in resets if float(t) <= real] or [0])
  try:
    d = int(route.split('--')[0], 16) + offset
  except ValueError:
    d = (int(top[0]) + 1) if top else 1
  if top and d <= int(top[0]) and real > float(top[1]):  # newer than the top drive, but a lower number: a reset
    resets.append([real, offset + int(top[0]) + 1 - d])
    d = int(top[0]) + 1
  if not top or d > int(top[0]):
    top = [d, real]
  routes[route] = d
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'routes': dict(list(routes.items())[-500:]), 'resets': resets[-20:], 'top': top}))
  except OSError:
    pass
  return d


def gopro_name(key: str, real: float, path: Path | None = None) -> str:
  """GH<drive><part>.MP4 for the video starting with this minute (route--n): the part is its five-minute block in
  the route (01 for minutes 0-4, 02 for 5-9, ...); past 99 (8 h in one go) it stays 99 (then _2, _3: still in order)."""
  route, _, n = key.rpartition('--')
  part = min(99, int(n) // CHUNK + 1) if n.isdigit() else 1
  return f"GH{drive_number(route, real, path) % 10000:04d}{part:02d}.MP4"


def _qcam_videos_add(out_dir: Path, name: str, keys: list[str]) -> None:
  f = out_dir / VIDEOS
  try:
    v = json.loads(f.read_text())
  except (OSError, ValueError):
    v = {}
  v[name] = keys
  try:
    f.write_text(json.dumps(dict(list(v.items())[-2000:])))
  except OSError:
    pass


def _qcam_groups(segs: list[tuple[str, Path, float]], done: set[str], now: float,
                 writing_keys: set[str] | None = None) -> list[list[tuple[str, Path, float]]]:
  """openpilot's minutes (key, qcamera.ts, real end time), oldest first, into the five-minute videos: five in a row
  each, across openpilot's routes too (a restart mid-drive starts a new route); a gap longer than QCAM_GAP_S, or a
  minute made already, ends one early. The minute being written waits, and so does the last group until it's over
  (writing_keys: the minutes still being written; None: judged by t against now)."""
  out, cur = [], []
  for i, (key, q, t) in enumerate(segs):
    writing = key in writing_keys if writing_keys is not None else (i == len(segs) - 1 and now - t <= QCAM_DONE_S)
    if cur and (key in done or t - cur[-1][2] > QCAM_GAP_S):
      out.append(cur)
      cur = []
    if writing:
      return out  # whatever is still open waits for it
    if key in done:
      continue
    cur.append((key, q, t))
    if len(cur) == CHUNK:
      out.append(cur)
      cur = []
  if cur:
    out.append(cur)  # the newest minute is finished: recording is over
  return out


def qcam_join(root: Path, realdata: Path = REALDATA, now: float | None = None, overlay: bool = True,
              hot: bool = False, clock_known: bool = True, final: bool = False, budget_s: float | None = None) -> list[Path]:
  """Every five minutes in a row of the comma's own qcamera.ts -> qcamera/GH<drive><part>.MP4 (with the
  overlay; without one, the minutes copied into the .mp4 as they are). The newest drive first, so a backlog never
  holds up the drive just made. While driving one video a pass (the uploads go between them); at park
  (final) as many as fit in budget_s, the rest later. openpilot's own files aren't touched."""
  now = time.time() if now is None else now  # noqa: TID251  (file times are wall clock)
  qcam_clear_parts(root)
  if overlay and hot:
    return []  # drawing the overlay re-encodes: wait for the comma to cool
  if not clock_known:
    return []  # right after a reboot the clock can be weeks off: the "since" mark and the names would be wrong
  out_dir = root / QCAM
  out_dir.mkdir(parents=True, exist_ok=True)
  since_file = out_dir / '.since'  # drives from before this was turned on aren't sent (a big upload on a hotspot)
  if not since_file.exists():
    since_file.write_text(f"{now:.0f}\n")
  try:
    since = float(since_file.read_text())
  except (OSError, ValueError):
    since = now
  since = max(since, now - QCAM_BACKLOG_S)  # a stale mark (a wrong clock) sends two days at most
  done = _read_list(out_dir / JOINED)
  # the minutes in the order they were filmed: by the route's GPS clock (segment_times), not the files' times. Minutes
  # written before the comma's clock was set carry a wrong file time, which put them among other drives' minutes:
  # a video jumped from the drive to a parking lot hours away, and the drive came out in short pieces.
  times = segment_times(realdata)
  paths = {f"{route}--{n}": q for route, rsegs in qcam_segments(realdata).items() for n, q in rsegs}
  segs, writing = [], set()
  for key, (real, mt) in times.items():
    if key in paths and real >= since:
      segs.append((key, paths[key], real))
      if now - mt <= QCAM_DONE_S:
        writing.add(key)
  segs.sort(key=lambda s: (s[2], s[0]))
  todo = sorted(_qcam_groups(segs, done, now, writing), key=lambda g: g[0][2], reverse=True)  # the newest first
  if not final:
    todo = todo[:1]
  started = time.monotonic()
  made = []
  for g in todo:
    if final and budget_s is not None and time.monotonic() - started > budget_s:
      break
    start = g[0][2] - 60  # the minute's real end, so its start
    out = _unique(out_dir / gopro_name(g[0][0], start))
    tmp = out.with_name(out.name + '.part')
    parts = [(int(k.rpartition('--')[2]), q) for k, q, _ in g]
    try:
      if not (overlay and _qcam_overlay(parts, out)):  # openpilot's data drawn on (qcam_overlay.py), else plain
        join_mp4([q for _, q in parts], out)
    except Exception as e:  # openpilot deleted a segment meanwhile, or the card dropped out
      tmp.unlink(missing_ok=True)
      tries = _qcam_failed(out_dir, g[0][0])
      if tries < QCAM_TRIES:
        cloudlog.warning(f"dashcam: {out.name} not made (try {tries}): {e}")
        continue
      cloudlog.warning(f"dashcam: {out.name} given up after {tries} tries: {e}")  # never stuck on it: the rest go on
    _add_to_list(out_dir / JOINED, [k for k, _, _ in g])
    if out.exists():
      _qcam_date(out, start)
      _qcam_videos_add(out_dir, out.name, [k for k, _, _ in g])
    made.append(out)
  return made


QCAM_TRIES = 3  # a video that fails this often is given up (its minutes marked done), so the others aren't held up


def _qcam_failed(out_dir: Path, key: str) -> int:
  """Count one more failure for the video starting with this minute; returns the count."""
  f = out_dir / '.failed'
  try:
    counts = json.loads(f.read_text())
  except (OSError, ValueError):
    counts = {}
  counts[key] = int(counts.get(key, 0)) + 1
  try:
    f.write_text(json.dumps(dict(list(counts.items())[-50:])))
  except OSError:
    pass
  return counts[key]


ROUTE_CLOCKS = storage.DATA_DIR / 'route_clocks.json'  # {route: {'n': segments checked, 'fix': [seg, mono, offset]}}
ROUTE_CHECK_MAX = 8  # qlogs read per call at most, looking for a route's first GPS fix


def _first_fix(seg_dir: Path) -> tuple[float, float] | None:
  """(the segment's first logMonoTime in s, real - monotonic in s) from its first GPS fix, or None."""
  q = next((seg_dir / n for n in ('qlog.zst', 'qlog') if (seg_dir / n).is_file()), None)
  if q is None:
    return None
  try:
    from openpilot.tools.lib.logreader import LogReader
    first = None
    for m in LogReader(str(q)):
      t = m.logMonoTime / 1e9
      first = t if first is None else first
      w = m.which()
      if w in ('gpsLocation', 'gpsLocationExternal'):
        g = getattr(m, w)
        if g.hasFix and g.unixTimestampMillis >= 1_600_000_000_000:
          return first, g.unixTimestampMillis / 1000.0 - t
  except Exception:
    return None
  return None


def route_clocks(routes: dict[str, list[tuple[int, Path]]], cache_path: Path | None = None,
                 read_logs: bool = True) -> dict[str, tuple[int, float, float]]:
  """Each route's GPS clock: (a segment with a fix, its first logMonoTime, real - monotonic), from the GPS fixes logged
  in it (the comma's own clock can be hours off until GPS sets it; the monotonic clock runs on through the route).
  Read once per route and kept in ROUTE_CLOCKS; a route without a fix yet is looked at again as it grows. read_logs
  False: only what's kept (the screen: reading logs would stall it; smalld keeps it up to date)."""
  cache_path = cache_path or ROUTE_CLOCKS
  try:
    cache = json.loads(cache_path.read_text())
  except (OSError, ValueError):
    cache = {}
  out, read, changed = {}, 0, False
  for route, segs in sorted(routes.items(), reverse=True):  # the newest first
    entry = cache.get(route) or {'n': -1, 'fix': None}
    if entry.get('fix') is None and read_logs:
      for n, q in sorted(segs):
        if n <= entry['n'] or read >= ROUTE_CHECK_MAX:
          continue
        read += 1
        found = _first_fix(q.parent)
        entry['n'] = n
        if found is not None:
          entry['fix'] = [n, found[0], found[1]]
          break
      cache[route], changed = entry, True
    if entry.get('fix') is not None:
      k, mono, off = entry['fix']
      out[route] = (int(k), float(mono), float(off))
  if changed:
    try:
      cache_path.parent.mkdir(parents=True, exist_ok=True)
      cache_path.write_text(json.dumps(dict(list(cache.items())[-200:])))
    except OSError:
      pass
  return out


def segment_times(realdata: Path = REALDATA, read_logs: bool = True) -> dict[str, tuple[float, float]]:
  """route--n -> (real end, the comma's clock end = qcamera.ts's mtime). Real: from the route's GPS clock (segments
  are a minute each), else the mtime."""
  routes = qcam_segments(realdata)
  clocks = route_clocks(routes, read_logs=read_logs)
  out = {}
  for route, segs in routes.items():
    for n, q in segs:
      try:
        mt = q.stat().st_mtime
      except OSError:
        continue
      if route in clocks:
        k, mono, off = clocks[route]
        out[f"{route}--{n}"] = (mono + (n - k + 1) * 60 + off, mt)
      else:
        out[f"{route}--{n}"] = (mt, mt)
  return out


def qcam_drives(realdata: Path = REALDATA, now: float | None = None, read_logs: bool = True) -> list[tuple[float, float]]:
  """The drives openpilot still has, newest first, as (start, end) real times (GPS's): its minutes joined like the
  qcamera videos (less than QCAM_GAP_S apart, across routes). For picking what to remake in the settings."""
  now = time.time() if now is None else now  # noqa: TID251  (file times are wall clock)
  times = sorted(real for real, _ in segment_times(realdata, read_logs).values() if now - real < QCAM_BACKLOG_S)
  drives: list[list[float]] = []
  for t in times:
    if drives and t - drives[-1][1] <= QCAM_GAP_S:
      drives[-1][1] = t
    else:
      drives.append([t - 60, t])
  return [(a, b) for a, b in reversed(drives)]


def qcam_redo(root: Path, start: float, end: float, realdata: Path = REALDATA) -> list[str]:
  """Remake the qcamera videos from start to end (real times, GPS's): their minutes are made again, the videos of
  those minutes deleted (named by the GPS's time, or by the comma's clock if made before; Google Drive keeps its
  copies, the remade ones replace them), and the start mark moved back if needed. Returns the videos deleted."""
  q = root / QCAM
  if not q.is_dir() or end <= start:
    return []
  times = segment_times(realdata)
  redo = {k for k, (real, _) in times.items() if start <= real - 60 < end}
  spans = []  # the minutes' span by the GPS and by the comma's clock: a video named in either is theirs
  for i in (0, 1):
    ts = [times[k][i] - 60 for k in redo]
    if ts:
      spans.append((min(ts), max(ts) + 60))
  try:
    videos = json.loads((q / VIDEOS).read_text())
  except (OSError, ValueError):
    videos = {}
  gone = []  # only the videos of minutes being made again: one whose minutes are gone from the comma stays
  for p in sorted(q.iterdir()):
    m = QCAM_RE.match(p.name)
    if GOPRO_RE.match(p.name):
      ours = bool(redo & set(videos.get(p.name, [])))  # a GoPro name: by the minutes it was made from
    elif m:
      t = parse_stamp(m.group(1))
      ours = any(t < hi and t + CHUNK * 60 > lo for lo, hi in spans)  # an old date name: the video overlaps them
    else:
      continue
    if ours:
      try:
        p.unlink()
      except OSError:
        continue
      gone.append(p.name)

  def keep(f: Path, drop) -> None:
    try:
      lines = f.read_text().split()
    except OSError:
      return
    f.write_text(''.join(n + '\n' for n in lines if not drop(n)))
  keep(q / UPLOADED, lambda n: n in gone)
  keep(q / JOINED, lambda n: n in redo)
  # the start mark is in the comma's clock (qcam_join compares it with the files' times)
  lo = min([times[k][1] - 60 for k in redo] + [start])
  since_file = q / '.since'
  try:
    since = float(since_file.read_text())
  except (OSError, ValueError):
    since = None
  if since is None or lo < since:
    since_file.write_text(f"{lo:.0f}\n")
  return gone


def redo_range(from_day: int, from_slot: int, to_day: int, to_slot: int, now: float | None = None) -> tuple[float, float]:
  """sunnylink's "redo qcamera" picks as wall times. Days: 1 today, 2 yesterday, ...; to_day 0 is now. Times in half
  hours (0 = 12:00 AM ... 47 = 11:30 PM): from the start of from_slot, to the end of to_slot."""
  now = time.time() if now is None else now  # noqa: TID251  (the time of day, by design)
  lt = time.localtime(now)
  midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))

  def at(day: int, slot: int) -> float:
    d = time.localtime(midnight - (max(1, day) - 1) * 86400 + 12 * 3600)  # noon of that day: safe across DST
    h, m = divmod(max(0, min(47, slot)) * 30, 60)
    return time.mktime((d.tm_year, d.tm_mon, d.tm_mday, h, m, 0, 0, 0, -1))
  start = at(from_day, from_slot)
  end = now if to_day <= 0 else min(now, at(to_day, to_slot) + 1800)
  return start, end


def qcam_redo_asked(root: Path, realdata: Path = REALDATA) -> list[str] | None:
  """A remake asked for in the settings, done and cleared: on the device (REDO_PARAM, the drives picked) or in
  sunnylink (DashcamRedoGo with the day and hour picks). None when nothing was asked."""
  try:
    from openpilot.common.params import Params
    params = Params()
    raw = params.get(REDO_PARAM)
    if not raw and params.get_bool('DashcamRedoGo'):
      start, end = redo_range(int(params.get('DashcamRedoFromDay', return_default=True) or 2),
                              int(params.get('DashcamRedoFromTime', return_default=True) or 0),
                              int(params.get('DashcamRedoToDay', return_default=True) or 0),
                              int(params.get('DashcamRedoToTime', return_default=True) or 0))
      params.put_bool('DashcamRedoGo', False)
      if end <= start:
        cloudlog.warning(f"dashcam: qcamera remake: the range ends before it starts ({stamp(start)} to {stamp(end)})")
        return []
      raw = json.dumps({'from': start, 'to': end})
  except Exception:
    return None
  if not raw:
    return None
  try:
    r = json.loads(raw)
    gone = qcam_redo(root, float(r['from']), float(r['to']), realdata)
    cloudlog.info(f"dashcam: remaking the qcamera videos {stamp(float(r['from']))} to {stamp(float(r['to']))}: {len(gone)} deleted")
    return gone
  except (ValueError, KeyError, TypeError) as e:
    cloudlog.warning(f"dashcam: qcamera remake not understood ({raw!r}): {e}")
    return []
  finally:
    params.remove(REDO_PARAM)


def qcam_ts_to_mp4(root: Path) -> list[Path]:
  """qcamera videos made as .ts before (Google Drive can't play those): copied into an .mp4 of the same name, the .ts
  removed. No re-encoding, a few seconds each. The .mp4 is then uploaded like a new one."""
  q = root / QCAM
  made = []
  for ts in sorted(q.glob('*.ts')) if q.is_dir() else []:
    if not QCAM_TS_RE.match(ts.name):
      continue
    out = ts.with_suffix('.mp4')
    try:
      if not out.exists():
        join_mp4([ts], out)
      ts.unlink()
      made.append(out)
    except Exception as e:
      cloudlog.warning(f"dashcam: {ts.name} not made into an .mp4: {e}")
      out.with_name(out.name + '.part').unlink(missing_ok=True)
  return made


UPLOADING_PATH = '/dev/shm/dashcam_uploading.json'  # while a video goes up to Google Drive: the screen's upload icon


def _uploading(name: str | None, path: str | None = None) -> None:
  """Tell the screen a video is going up (name), or that it's done (None)."""
  path = path or UPLOADING_PATH
  try:
    if name is None:
      os.unlink(path)
      return
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, 'w') as f:
      json.dump({'file': name, 'pid': os.getpid(), 'time': time.monotonic()}, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
  except OSError:
    pass


UPLOAD_CAMERAS = False  # the Front / Left / Right 5-minute videos aren't sent (and not made: MAKE_SMALL); only qcamera


def waiting_uploads(root: Path) -> list[Path]:
  out = []
  up_root = root / UPLOAD
  for d in (sorted(up_root.glob('*')) if UPLOAD_CAMERAS and up_root.is_dir() else []):
    done = _read_list(d / UPLOADED)
    out += [p for p in sorted(d.glob('*.mp4')) if UPLOAD_RE.match(p.name) and p.name not in done]
  q = root / QCAM
  if q.is_dir():
    done = _read_list(q / UPLOADED)
    out += [p for p in sorted(q.iterdir()) if is_qcam(p.name) and p.name not in done]
  return sorted(out, key=lambda p: p.name)


def upload_waiting(root: Path, run=None) -> int | None:
  """Each Upload video not in Google Drive yet -> Comma-Dashcam/<Camera>/. Stops at the first failure (no internet
  after all). Returns how many went up (None: nothing waiting)."""
  from openpilot.selfdrive.dashcam import upload
  todo = waiting_uploads(root)
  if not todo:
    return None

  def default_run(cmd: list[str]) -> int:
    try:
      p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=600)
    except subprocess.TimeoutExpired:
      return 1
    if p.returncode:
      cloudlog.warning(f"dashcam: rclone: {p.stderr.decode(errors='replace')[-300:]}")
    return p.returncode
  run = run or default_run
  done = 0
  for p in todo:
    dest = f"{upload.REMOTE}:{REMOTE_FOLDER}/{p.parent.name}/{p.name}"
    cmd = [str(upload.RCLONE), 'copyto', str(p), dest, '--contimeout', '15s', '--timeout', '60s'] + upload._rclone_opts(upload.CONFIG)
    _uploading(p.name)
    try:
      failed = run(cmd)
    finally:
      _uploading(None)
    if failed:
      break
    _add_to_list(p.parent / UPLOADED, [p.name])  # kept on the card too (deleted only when it fills up)
    done += 1
  return done


def trim(root: Path, on_card: bool, is_full=None) -> list[Path]:
  """Card 90% full / the comma low on space with over INTERNAL_KEEP of video (storage.is_full): delete the oldest
  minutes (HD, LowRes and Upload alike) until not."""
  is_full = is_full or (lambda: storage.is_full(root, on_card))
  files = []
  for top in (HD, LOWRES, UPLOAD):
    for d in (root / top).glob('*') if (root / top).is_dir() else []:
      files += [p for p in d.iterdir() if MINUTE_RE.match(p.name) or UPLOAD_RE.match(p.name)]
  if (root / QCAM).is_dir():
    files += [p for p in (root / QCAM).iterdir() if is_qcam(p.name)]
  files.sort(key=lambda p: p.name)
  gone = []
  for p in files:
    if not is_full():
      break
    try:
      p.unlink()
      gone.append(p)
    except OSError:
      pass
  return gone


def process(root: Path, offset: float | None, final: bool = False, online: bool = False, hot: bool = False,
            configured: bool = False, qcam: bool | None = None, driving: bool = False) -> tuple[int, int | None]:
  """One pass over a folder: convert, join, upload (online). One at a time (smalld, the finish at park). The qcamera
  videos are made only on the comma (qcam: by default with the comma's own folder), never on the card. While
  driving, the Google Drive videos are neither made nor sent: comma connect's go first (connect_overlay.py), the
  Drive ones after the drive."""
  with open(LOCK_PATH, 'w') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    made = 0 if (hot and not final) else len(convert(root, offset, final))
    if MAKE_SMALL:
      join_ready(root, final)
    if (root == INTERNAL_ROOT if qcam is None else qcam) and not driving:
      qcam_redo_asked(INTERNAL_ROOT)
      try:
        route_clocks(qcam_segments(REALDATA))  # each drive's GPS time, kept for the redo pickers (a few logs a pass)
      except Exception as e:
        cloudlog.warning(f"dashcam: drives' GPS times: {e}")
      qcam_ts_to_mp4(INTERNAL_ROOT)
      qcam_join(INTERNAL_ROOT, hot=hot and not final, clock_known=offset is not None or final, final=final,
                budget_s=QCAM_FINAL_S)
    sent = upload_waiting(root) if (online and configured and not driving) else None
    return made, sent


# ---------------------------------------------------------------- the end of a drive

def write_status(state: str, card: bool, card_removable: bool = False, path: str = STATUS_PATH) -> None:
  """saving / saved / failed, for the screen. 'time' is CLOCK_MONOTONIC, shared by all processes."""
  data = {'state': state, 'time': time.monotonic(), 'done': 0, 'total': 0, 'card': card, 'card_removable': card_removable}
  tmp = f"{path}.{os.getpid()}.tmp"
  try:
    with open(tmp, 'w') as f:
      json.dump(data, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
  except OSError:
    pass


def finish_running(pid_path: str = RUNNING_PATH) -> bool:
  try:
    os.kill(int(Path(pid_path).read_text()), 0)
    return True
  except (OSError, ValueError):
    return False


def finish(root: Path, unmount: bool) -> None:
  """The drive's last minutes (the recorder has stopped): HD, LowRes, the last Upload video, uploaded if online; then
  the card is put away; then the drive's qcamera videos on the comma (QCAM_FINAL_S at most, the rest afterwards)."""
  from openpilot.selfdrive.dashcam import small, upload
  Path(RUNNING_PATH).write_text(str(os.getpid()))
  card = unmount
  write_status('saving', card)
  online = False
  try:
    online = small.enabled() and upload.configured() and small.internet()
    process(root, clock_offset(), final=True, online=online, configured=online, qcam=False)
    write_status('saved', card)
  except Exception as e:
    cloudlog.exception(f"dashcam: finishing the drive: {e}")
    write_status('failed', card)
  finally:
    if unmount:
      storage.unmount_card()
      write_status('saved', card, card_removable=not storage.is_mounted())
    try:
      os.remove(RUNNING_PATH)  # the card is free: the next drive can record to it
    except OSError:
      pass
  try:  # then the drive's qcamera videos, on the comma (not the card), uploaded if online
    process(INTERNAL_ROOT, clock_offset(), final=True, online=online, configured=online, qcam=True)
  except Exception as e:
    cloudlog.exception(f"dashcam: the drive's qcamera videos: {e}")


def main() -> None:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument('action', choices=['finish'])
  ap.add_argument('root', type=Path)
  ap.add_argument('--unmount', action='store_true')
  args = ap.parse_args()
  try:
    os.nice(10)
  except OSError:
    pass
  finish(args.root, args.unmount)


if __name__ == '__main__':
  main()
