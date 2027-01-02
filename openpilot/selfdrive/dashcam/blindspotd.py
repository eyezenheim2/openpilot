#!/usr/bin/env python3
"""USB blind-spot camera test, run by the manager while onroad when the BlindspotCam toggle is on.

- streams MJPEG from the USB webcam (UVC over libusb, see tools/blindspot/uvc_grab.py: AGNOS has no uvcvideo)
- with BlindspotCamRecord on, records each camera's video a minute at a time (the camera's JPEGs stored as they are,
  so almost no CPU) into HD/<Camera>/ on the USB card (FAT32 or ext4, see storage.py) if there is one, else
  /data/media/0/dashcam; dashcam.py and smalld.py name them, make the LowRes and Upload videos and upload those.
  Oldest videos deleted to stay under the cap (card: 90% full, the comma: 10 GB free). BlindspotCamFormat 1: 2 JPEG
  frames a second into Frames/<Camera>/ instead, for offline detector tests
- with BlindspotCamView on, writes a mirrored preview (640x480 RGBA, 640x360 at 16:9) to /dev/shm for the driving screen
- publishes its state for the screen's camera icon (/dev/shm/blindspot_status.json)

It only reads from the camera and never feeds anything that drives the car.
"""
import json
import os
import signal
import struct
import subprocess
import sys
import threading
import time
from io import BytesIO
from pathlib import Path

from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.hardware import HARDWARE
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.dashcam import storage
from openpilot.selfdrive.dashcam.avi import MjpegAviWriter
from openpilot.selfdrive.dashcam import cameras
from openpilot.selfdrive.dashcam import audio, dashcam, ptz, resets, restart, side_rec, sided, stopsignd, usb_share
from openpilot.selfdrive.dashcam.car_sentry import ACTIVE_PARAM as CAR_SENTRY_PARAM
from openpilot.selfdrive.dashcam.car_sentry import SENTRY_LOW_S, SENTRY_MAX_S, SENTRY_MIN_VOLTAGE, VoltageFilter, update_low_since
from openpilot.tools.blindspot.uvc_grab import (SAFE_PACKET, Camera, FrameAssembler, ensure_dht, find_uvc_cameras, packet_cap, queue_cap,
                                                write_status)

SIGN_FRAME_HZ = 5.0  # USB front camera frames for the stop-sign detector (stopsignd.py: it uses them instead of the road cameras)
CARD_CHECK_EVERY = 5.0  # s between looks for a USB card while recording to /data
PREVIEW_PATH = '/dev/shm/blindspot_preview.rgba'  # the left camera (or the only one), mirrored
WEBCAM_MAIN_PARAM = "WebcamMainView"  # a plugged-in camera fills the driving screen (the comma four), not mirrored
RIGHT_PREVIEW_PATH = '/dev/shm/blindspot_preview_right.rgba'  # the right camera, while signalling right
# holding 30 fps in the dark (AE priority 0) left these cameras' pictures black, so let the frame rate drop to
# brighten them (set explicitly: cameras on a powered hub keep the old setting across a reboot)
STEADY_FPS = False
# ...but a camera can stay at 30 fps anyway, its picture nearly black, as if the priority were still 0 (the Innomaker in a
# dark garage, Dec 18 2026: 30 fps until it was reopened, then 17 and brighter; setting it 0 then 1 did the same)
DARK_CHECK_EVERY = 10.0  # s
DARK_MEAN, DARK_FPS = 40.0, 25.0  # a picture darker than this (0-255) should have slowed the camera below this rate
DARK_RETRY = 60.0  # s: a scene can be dark with bright lights in it, and the rate rightly high
REAR_PREVIEW_PATH = '/dev/shm/blindspot_preview_rear.rgba'  # the rear camera, after pushing the high-beam stalk
# a swipe right on the comma 3X's driving screen: the side camera full screen for a few seconds. The screen writes
# the time.monotonic() it ends to this file; until then the side camera's picture is made as if signalling right
PEEK_PATH = '/dev/shm/blindspot_peek'
# BlindspotLoneRight (settings: One Camera on the Right): with only one USB camera plugged in, it's the right side camera,
# shown full screen on the RIGHT blinker (the same as saving its port as 'right' with cameras.py, no command needed)
LONE_RIGHT_PARAM = "BlindspotLoneRight"
# Honda STALK_STATUS (0x374, opendbc _honda_common.dbc): byte 5 bit 7 HIGH_BEAM_HOLD. On the 2025 Accord it flips
# once per push of the stalk forward (a scan: 5 pushes, 5 flips), so every change is one push. (Was byte 5 bit 5
# HIGH_BEAM_FLASH, the stalk pulled.)
STALK_STATUS = 884
PUSH_BYTE, PUSH_MASK = 5, 0x80
STALK_VIEW = ('front', 'rear')  # the camera a push of the stalk shows: the OBSBOT ('front'), or the rear one without it
REAR_VIEW_S = 10.0  # the rear camera's full-screen view after a flash; flash again to close it early
CAMS_CHECK_EVERY = 5.0  # s between looks at which cameras are plugged in
PREVIEW_HEADER = struct.Struct('<HHI')  # width, height, frame counter; then NV12: width*height Y, width*height/2 CbCr (full range)
PREVIEW_SIZE = (640, 480)  # sharp filling the driving screen on the blinker (at 16:9: 640x360, exactly half of 720p,
# so JPEG draft mode decodes it straight, no slower than 320 was; 320 stretched to full screen looked blurry)
# the biggest the camera offers of these: 1080p for the dashcam (plates, signs), else 720p, else 480p
SIZES, FPS = ((1920, 1080), (1280, 720), (640, 480)), 30  # 30 fps: smooth like normal video (10 looked choppy)
# every camera at 1080p when it offers it, with two or three on the hub too. At 720p, three cameras' detailed daytime
# frames (~150 KB) came in at ~12 fps; for smoother video with several cameras, (640, 480) sides and rear
SIDE_SIZES = ((1280, 720), (640, 480))  # with several cameras: the sides and the rear at 720p, the front (a gimbal
REAR_SIZES = SIDE_SIZES  # OBSBOT, set with 'cameras set front <port>') and a lone camera at 1080p: SIZES
RECORD_FPS = 2.0  # frames mode
# the open side view in full 720p on the comma 3X's big screen: 25 ms to make and 24 ms to draw, of 50 ms each (Dec 18
# 2026); the four's small screen gains nothing from it
PREVIEW_HD = HARDWARE.get_device_type() == 'tizi'
VIDEO_SEGMENT = 60.0  # s per .avi file: a power cut loses at most the end of one file's index
VIDEO, FRAMES = 0, 1  # BlindspotCamFormat
VIDEO_SYNC_EVERY = 2.0  # s: video is forced onto the storage this often, so a power cut loses at most ~2 s
                        # (Linux otherwise holds new data in memory for up to ~30 s). ~260 kB per sync.
CAM_VIEW_STYLE = 5  # OnroadStyle: the driving screen with both side cameras large (cam_view.py), as they film, not mirrored
PREVIEW_FPS = 8.0  # the small always-on view, and the blinker view's picture kept ready
# while a blinker is on and the side camera fills the screen: every new camera frame, up to as often as the screen draws
# (the comma 3X draws 20 times a second, the four 60; the cameras send up to 30). Was 15 on a timer: with the 3X
# drawing 20, every 4th picture showed twice, and timer ticks between camera frames repeated or skipped some (Dec 17 2026)
PREVIEW_FPS_BLINKER = 20.0 if HARDWARE.get_device_type() == 'tizi' else 30.0
PREVIEW_FPS_DASHBOARD = PREVIEW_FPS_BLINKER  # each of the car dashboard's two small live pictures: also all the screen draws
STATUS_EVERY = 0.5
PARAMS_EVERY = 2.0
PARK_SAVE_AFTER = 2.0  # s in park before the drive's video is saved: many commas lose power when the car turns off,
                       # so saving after offroad would never happen for them
MOVED_SPEED = 2.0  # m/s (~4.5 mph): faster than this once and Park saves the drive. Without it, sitting in Park for
                   # 2 s after starting the car saved a few-second clip and showed "saving" just as the drive began
REOPEN_BACKOFF_MAX = 30.0  # s: a camera that keeps dropping (not enough power) is retried less and less often,
                           # since every reconnect costs the USB bus and the CPU something
NO_FRAME_REOPEN = 3.0  # s without a frame from an open camera: treat it as gone and reopen it
# Every camera failing at once (LIBUSB_ERROR_IO on submit, all together, again on every reopen) is the hub's USB 2 side
# stuck, not the cameras: resetting each camera doesn't help, only a reboot did. Disconnecting and reconnecting the hub
# they share (its USB 2 half only: the card and the chestnut on its USB 3 half stay) does what the reboot did.
HUB_RESET_STREAK = 4  # each camera this many failures in a row (its own reset, at 3, didn't help)
HUB_RESET_EVERY = 60.0  # s: at most this often, so a hub that won't come back isn't hammered
# After the hub reconnect the cameras are back on USB with new device numbers, but this process never sees them
# ("not found or not accessible"), not even through a fresh libusb context. A new process does: turning the camera
# setting off and on, as by hand, has the manager stop this one and start another. A small helper outside this
# process does the off and on. (Starting the process over with exec left it not running at all.)
RESTART_OFF_S = 4.0
# One camera that drops and comes back on USB gets a new device number, which this process can't see either: it stays
# orange until the recorder restarts. So any camera failing this many times in a row (~30 s) restarts it too.
CAM_RESTART_STREAK = 6
DROPS_PATH = '/dev/shm/blindspot_drops.json'  # this drive's camera dropouts, kept across the recorder's own restarts
DROPS_CARRY_S = 60.0  # a recorder starting this soon after one asked for a restart carries its count on
FULL_CHECK_EVERY = 30.0
REPO_DIR = Path(__file__).resolve().parents[3]  # /data/openpilot
# The kernel caps the memory all USB programs together may have queued (usbfs_memory_mb, 16 MB). The cameras ran into
# it: "usb_submit_urb returned -12" (out of memory) in dmesg, then LIBUSB_ERROR_IO on every camera at once.
USBFS_MEMORY_MB = 256
USBFS_MEMORY_PATH = '/sys/module/usbcore/parameters/usbfs_memory_mb'


def find_usb_node(vid: int, pid: int, sys_usb: Path = Path('/sys/bus/usb/devices')) -> str | None:
  """/dev/bus/usb/BBB/DDD of the first device with this vendor/product id (sysfs, no libusb needed)."""
  try:
    for d in sorted(sys_usb.iterdir()):
      try:
        if int((d / 'idVendor').read_text(), 16) == vid and int((d / 'idProduct').read_text(), 16) == pid:
          return f"/dev/bus/usb/{int((d / 'busnum').read_text()):03d}/{int((d / 'devnum').read_text()):03d}"
      except (OSError, ValueError):
        continue
  except OSError:
    pass
  return None


def common_hub(ports: list[str]) -> str | None:
  """The USB hub every one of these cameras hangs off (its sysfs name), the nearest one: '3-1' for 3-1.3, 3-1.4.2 and
  3-1.4.3. None if they're on different buses or one is plugged straight into the comma (no hub to reset)."""
  paths = []
  for port in ports:
    bus, _, chain = port.partition('-')
    if not bus.isdigit() or not chain or not all(p.isdigit() for p in chain.split('.')):
      return None
    paths.append((bus, chain.split('.')))
  if not paths or len({bus for bus, _ in paths}) != 1:
    return None
  common = []
  for parts in zip(*(chain for _, chain in paths), strict=False):  # stops at the shortest
    if len(set(parts)) != 1:
      break
    common.append(parts[0])
  common = common[:min(len(chain) for _, chain in paths) - 1]  # a hub above every camera, never a camera itself
  return f"{paths[0][0]}-{'.'.join(common)}" if common else None


def all_cameras_stuck(slots) -> bool:
  """Two or more cameras, every one closed and failing HUB_RESET_STREAK times in a row: the hub, not a camera."""
  return len(slots) > 1 and all(sl.cam is None and sl.fail_streak >= HUB_RESET_STREAK for sl in slots.values())


def camera_stuck(slots) -> bool:
  """Some camera closed and failing CAM_RESTART_STREAK times in a row (its own resets, at 3 and 6, didn't help)."""
  return any(sl.cam is None and sl.fail_streak >= CAM_RESTART_STREAK for sl in slots.values())


def reset_hub(hub: str, sys_usb: Path = Path('/sys/bus/usb/devices')) -> bool:
  """Disconnect the hub and connect it again, like unplugging it: everything on it comes back with new device numbers
  (the camera scan picks them up by port). Needs root for sysfs, as open_node does for the usbfs nodes."""
  auth = sys_usb / hub / 'authorized'
  if not auth.exists():
    return False
  cmd = f"echo 0 > {auth} && sleep 1 && echo 1 > {auth}"
  try:
    return subprocess.run(['sudo', '-n', 'sh', '-c', cmd], check=False, timeout=10, capture_output=True).returncode == 0
  except subprocess.TimeoutExpired:
    return False


def raise_usbfs_memory(path: str = USBFS_MEMORY_PATH, mb: int = USBFS_MEMORY_MB) -> int | None:
  """Raise the kernel's cap on queued USB memory to `mb` if it's lower (0 is no cap). The cap it's at after, or None."""
  try:
    current = int(Path(path).read_text())
  except (OSError, ValueError):
    return None
  if current == 0 or current >= mb:
    return current
  try:
    subprocess.run(['sudo', '-n', 'sh', '-c', f"echo {mb} > {path}"], check=False, timeout=5, capture_output=True)
    return int(Path(path).read_text())
  except (OSError, ValueError, subprocess.TimeoutExpired):
    return current


def load_drops(now: float, path: str = DROPS_PATH) -> int:
  """The dropouts so far this drive: kept if the last recorder restarted itself just now, else a new drive (0)."""
  try:
    with open(path) as f:
      d = json.load(f)
    restart_at = d.get('restart_at')
    if restart_at is not None and 0 <= now - float(restart_at) <= DROPS_CARRY_S:
      return int(d.get('drops', 0))
  except (OSError, ValueError, TypeError, AttributeError):
    pass
  return 0


def save_drops(drops: int, restart_at: float | None = None, path: str = DROPS_PATH) -> None:
  tmp = f"{path}.tmp"
  try:
    with open(tmp, 'w') as f:
      json.dump({'drops': drops, 'restart_at': restart_at}, f)
    os.replace(tmp, path)
  except OSError:
    pass


def restart_via_manager(params) -> bool:
  """Turn BlindspotCam off and, from a helper that outlives this process, on again after RESTART_OFF_S. True once off."""
  # a note in /data while it's off, so a power cut in between doesn't leave it off for good (restart.py)
  code = restart.helper_code(RESTART_OFF_S)
  env = dict(os.environ, PYTHONPATH=str(REPO_DIR))
  try:
    subprocess.Popen([sys.executable, '-c', code], cwd=str(REPO_DIR), env=env, start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
  except OSError:
    return False
  deadline = time.monotonic() + 3.0
  while time.monotonic() < deadline:
    if not params.get_bool("BlindspotCam"):
      return True
    time.sleep(0.1)
  return False


def reopen_delay(streak: int) -> float:
  """Wait before reopening after `streak` failed or short-lived sessions in a row: 0.5, 1, 2, 4 ... 30 s."""
  return 0.0 if streak <= 0 else min(REOPEN_BACKOFF_MAX, 0.5 * 2 ** (streak - 1))


def open_camera_node(vid: int, pid: int) -> bool:
  """Make the camera's usbfs node readable by this (non-root) process. It's a new node after every reconnect."""
  node = find_usb_node(vid, pid)
  if node is None:
    return False
  if not os.access(node, os.R_OK | os.W_OK):
    subprocess.run(['sudo', '-n', 'chmod', '666', node], check=False, timeout=5, capture_output=True)
  return os.access(node, os.R_OK | os.W_OK)


def preview_size(cam_size: tuple[int, int] | None, hd: bool = False) -> tuple[int, int]:
  """Half the camera's size, which JPEG draft mode decodes straight with no resize: 640x360 for 720p, 960x540 for
  1080p (shrinking 1080p to 640x360 took the 3X 33 ms a picture, too slow for smooth video: Dec 17 2026); 640x480
  as it comes for 480p. `hd`: 720p as it comes too. The screen reads the size and scales it."""
  if not cam_size:
    return PREVIEW_SIZE
  w, h = cam_size
  k = 2 if w > 1280 or (w == 1280 and not hd) else 1
  return w // k & ~1, h // k & ~1  # even, for NV12's half-size color


def turned_size(size: tuple[int, int], turn: int) -> tuple[int, int]:
  return (size[1], size[0]) if turn in (90, 270) else size


def preview_nv12(jpeg: bytes, size: tuple[int, int] = PREVIEW_SIZE, mirror: bool = True, turn: int = 0) -> bytes | None:
  """NV12 preview (the JPEG's own full-range YCbCr, which the screen draws ~7x faster than RGBA), turned `turn` degrees clockwise (a camera mounted on its side) and then mirrored like a side mirror
  (`mirror`; not for the forward-facing OBSBOT): turned_size(size, turn). JPEG draft mode decodes straight at 1/2
  scale, so with preview_size() there's no resize."""
  from PIL import Image, ImageOps
  try:
    im = Image.open(BytesIO(jpeg))
    im.draft('YCbCr', size)
    im = im.convert('YCbCr')
    if im.size != size:
      im = im.resize(size, Image.Resampling.BILINEAR)
    if turn:
      im = im.transpose({90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}[turn])
    if mirror:  # like looking in the side mirror
      im = ImageOps.mirror(im)
    y, cb, cr = im.split()
    return y.tobytes() + Image.merge('LA', (cb.reduce(2), cr.reduce(2))).tobytes()
  except Exception:
    return None


class PreviewMaker:
  """Makes and writes the screen's pictures on its own thread, so saving the video to the card (which can block for a
  moment) doesn't hold them up: on Dec 17 2026 a 1080p camera's picture reached the screen ~17 times a second, some
  ~0.25 s apart. Only the newest frame of each picture (path) waits: one handed over while another is being made
  replaces any older one of the same camera, not the other camera's.
  (Pillow lets other threads run while it decodes.)"""
  def __init__(self):
    self._cv = threading.Condition()
    self._jobs: dict[str, tuple] = {}  # path -> the frame to make it of, the longest waiting first
    self._stop = False
    self.count = 0
    self._thread = threading.Thread(target=self._run, name='blindspot-preview', daemon=True)
    self._thread.start()

  def submit(self, jpeg: bytes, size: tuple[int, int], mirror: bool, turn: int, path: str) -> None:
    with self._cv:
      self._jobs[path] = (jpeg, size, mirror, turn)  # keeps its place in line
      self._cv.notify()

  def stop(self) -> None:
    with self._cv:
      self._stop = True
      self._cv.notify()
    self._thread.join(timeout=1.0)

  def _run(self) -> None:
    while True:
      with self._cv:
        while not self._jobs and not self._stop:
          self._cv.wait()
        if self._stop:
          return
        path = next(iter(self._jobs))
        jpeg, size, mirror, turn = self._jobs.pop(path)
      if (nv12 := preview_nv12(jpeg, size, mirror, turn)) is not None:
        self.count += 1
        write_preview(nv12, self.count, turned_size(size, turn), path)


def view_camera(slots: dict, right_blinker: bool, rear: bool, stalk_cam, lone_right: bool):
  """The camera for the driving screen's side view: (its slot or None, whether it's the right view). Signalling right:
  the right camera, or the only camera when its port is saved as the right one (lone_right: Dec 15 2026, the driver's
  one camera moved to the right side showed on the LEFT blinker). Otherwise the rear one after a flash (rear), else the
  left camera, or the only camera unless it's the right one."""
  right_cam = slots.get('right') or (slots.get(None) if lone_right else None)
  if right_blinker and right_cam is not None:
    return right_cam, True
  if rear:
    return stalk_cam, False
  if lone_right:
    return None, False
  return slots.get('left') or slots.get(None) or slots.get('rear') or slots.get('front'), False


def main_camera(slots: dict):
  """Webcam as Main View: the camera that fills the driving screen: the only one, else the front one (the OBSBOT),
  then the left, the rear, the right."""
  for role in (None, 'front', 'left', 'rear', 'right'):
    if role in slots:
      return slots[role]
  return next(iter(slots.values()), None)


def mirrored(role: str | None, side: str, flips: set[str], cam_view: bool) -> bool:
  """Whether to mirror a camera's picture like a side mirror: all but the front one, unless set to be shown as it films
  (cameras.py flip). Cam View shows both sides as they film, the full screen view too, so they always match."""
  if cam_view and side in ('left', 'right') and role not in ('front', 'rear'):
    return False
  return (role != 'front') != (side in flips)


def dashboard_cameras(slots: dict, lone_right: bool) -> list:
  """The side cameras for the car dashboard's always-on pictures (cluster_ui.py), each in the panel on its own side:
  [(slot, whether it's the right one)], up to one per side. An only camera is the side its port is saved as."""
  only = slots.get(None)
  left = slots.get('left') or (None if lone_right else only)
  right = slots.get('right') or (only if lone_right else None)
  return [(cam, side) for cam, side in ((left, False), (right, True)) if cam is not None]


def has_new_frame(cam, seen: dict, now: float) -> bool:
  """Whether the camera sent a frame in the last second that no preview was made of (seen: id(slot) -> frame total)."""
  return cam is not None and cam.frame is not None and cam.last_frame_t is not None and now - cam.last_frame_t < 1.0 and \
    seen.get(id(cam)) != cam.total


def next_picture(cams: list, seen: dict, due: dict, now: float):
  """Whose picture to make of dashboard_cameras(): the longest due of those with a new frame, each PREVIEW_FPS_DASHBOARD
  times a second on average (`due`: right one or not -> when its next is). A camera sending 30 has 2 of 3 made: a plain
  wait since the last one would make every other, 15 a second."""
  for cam, right in sorted(cams, key=lambda c: due.get(c[1], 0.0)):
    if now >= due.get(right, 0.0) and has_new_frame(cam, seen, now):
      due[right] = max(due.get(right, 0.0) + 1.0 / PREVIEW_FPS_DASHBOARD, now)
      return cam, right
  return None, False


def peek_until(path: str = PEEK_PATH) -> float:
  """When the screen's side camera peek ends (time.monotonic(), shared by all processes), 0 if none."""
  try:
    with open(path) as f:
      return float((f.read().split() or [0])[0])
  except (OSError, ValueError):
    return 0.0


def peek_left(path: str = PEEK_PATH) -> bool:
  """Whether the peek is of the left camera (its picture on the dashboard was tapped: "<until> left")."""
  try:
    with open(path) as f:
      return f.read().split()[1:] == ['left']
  except OSError:
    return False


def stalk_pushed(frames) -> bool | None:
  """The HIGH_BEAM_HOLD bit (it flips with each push of the stalk forward) from the car's stalk message in one `can`
  packet, or None if it isn't in this one."""
  for f in frames:
    if f.address == STALK_STATUS and f.src < 128 and len(f.dat) > PUSH_BYTE:
      return bool(f.dat[PUSH_BYTE] & PUSH_MASK)
  return None


def write_preview(nv12: bytes, counter: int, size: tuple[int, int] = PREVIEW_SIZE, path: str = PREVIEW_PATH) -> None:
  tmp = f"{path}.tmp"
  try:
    with open(tmp, 'wb') as f:
      f.write(PREVIEW_HEADER.pack(size[0], size[1], counter) + nv12)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
  except OSError:
    pass


def finish_alive(proc_dir: str = '/proc') -> bool:
  """A `dashcam finish` already running, in either of its parts (the card's minutes, then the qcamera videos)."""
  for d in os.listdir(proc_dir):
    if not d.isdigit():
      continue
    try:
      args = Path(proc_dir, d, 'cmdline').read_bytes().split(b'\0')
    except OSError:
      continue
    if b'openpilot.selfdrive.dashcam.dashcam' in args and b'finish' in args:
      return True
  return False


def start_finish(out_dir: Path, unmount: bool) -> subprocess.Popen | None:
  """The drive's last minutes into the HD, LowRes and Upload folders, uploaded if online (dashcam.py), in the
  background, then the card put away (unmount)."""
  if finish_alive():
    # one at a time: each camera restart used to start another, and four at once ate the memory the USB camera needs
    # (submit_urb -12), so it froze and restarted again. The one running picks these minutes up with the rest.
    cloudlog.info("blindspotd: already finishing a drive, not starting another")
    return None
  cmd = [sys.executable, '-m', 'openpilot.selfdrive.dashcam.dashcam', 'finish', str(out_dir)] + (['--unmount'] if unmount else [])
  try:
    return subprocess.Popen(cmd, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
  except OSError as e:
    cloudlog.warning(f"blindspotd: couldn't start finishing the drive: {e}")
    return None


def car_voltage(sm) -> float | None:
  """The car's 12 V battery, as the panda measures it (V)."""
  try:
    if sm.seen['pandaStates'] and len(sm['pandaStates']):
      return sm['pandaStates'][0].voltage / 1000.0
  except (AttributeError, IndexError):
    pass
  return None




def sentry_stop_reason(sm, now: float, off_since: float, low_since: float | None) -> str | None:
  if low_since is not None and now - low_since >= SENTRY_LOW_S:
    return f"car battery below {SENTRY_MIN_VOLTAGE:.1f} V"
  if now - off_since >= SENTRY_MAX_S:
    return f"{SENTRY_MAX_S / 3600:.0f} hours with the car off"
  return None


def card_busy(proc: subprocess.Popen | None) -> bool:
  """A join (ours or one left from the last drive) still has the card: don't start recording to it."""
  return (proc is not None and proc.poll() is None) or dashcam.finish_running()


class DarkWatch:
  """Notices a camera holding its full frame rate in the dark (DARK_MEAN, DARK_FPS)."""
  def __init__(self):
    self.start: tuple[float, int] | None = None  # (time, frames so far) at the start of this check
    self.next_try = 0.0

  def stuck(self, now: float, total: int, brightness) -> bool:
    """`brightness`: a function giving the newest picture's mean, only called when the rate is high."""
    if self.start is None or total < self.start[1]:
      self.start = (now, total)
      return False
    t0, n0 = self.start
    if now - t0 < DARK_CHECK_EVERY:
      return False
    self.start = (now, total)
    if now < self.next_try or (total - n0) / (now - t0) < DARK_FPS or brightness() >= DARK_MEAN:
      return False
    self.next_try = now + DARK_RETRY
    return True


class CamSlot:
  """One camera's side of the recording: its session (open, reconnect back-off), its frames, its video file."""
  def __init__(self, role: str | None, port: str):
    self.role, self.port = role, port  # role None: the only camera (unnamed files, as always)
    self.asm = FrameAssembler()
    self.cam = None
    self.size: tuple[int, int] | None = None
    self.seen = self.total = self.reconnects = 0
    self.last_frame_t: float | None = None
    self.cam_opened_t = 0.0
    self.fail_streak, self.next_open = 0, 0.0
    self.video: MjpegAviWriter | None = None
    self.video_seg, self.next_video, self.video_end = 0, 0.0, 0.0
    self.video_frame = b''
    self.frame: bytes | None = None  # the newest one
    self.recorded = 0
    self.next_share = 0.0  # home sentry's connect video (usb_share.py)
    self.dark = DarkWatch()
    self.lone_side = False  # the only camera, shown as the right side camera (BlindspotLoneRight)

  @property
  def prefix(self) -> str:
    return f"{self.role}_" if self.role else ""

  @property
  def is_side(self) -> bool:
    return self.role in ('left', 'right') or (self.role is None and self.lone_side)

  @property
  def rec_role(self) -> str | None:
    """The folder and file name it records under: a lone side camera is the passenger (right) side."""
    return 'right' if self.role is None and self.lone_side else self.role

  @property
  def sizes(self):
    # a lone camera used as the right side camera is a side camera too: 720p. At 1080p one camera took a whole CPU
    # core and the kernel ran out of USB memory (submit_urb -12), so the recording dropped frames and froze
    if self.is_side:
      return SIDE_SIZES
    return REAR_SIZES if self.role == 'rear' else SIZES

  def close_video(self) -> None:
    if self.video is not None:
      try:
        self.video.close()
      except OSError:
        pass
      self.video = None

  def close_cam(self) -> None:
    if self.cam is not None:
      try:
        self.cam.close()
      except Exception:
        pass
      self.cam = None
    self.asm.buf, self.asm.fid = bytearray(), None


def open_node(bus: int, dev: int) -> bool:
  """Make one camera's usbfs node readable by this (non-root) process. It's a new node after every reconnect."""
  node = f"/dev/bus/usb/{bus:03d}/{dev:03d}"
  if not os.path.exists(node):
    return False
  if not os.access(node, os.R_OK | os.W_OK):
    subprocess.run(['sudo', '-n', 'chmod', '666', node], check=False, timeout=5, capture_output=True)
  return os.access(node, os.R_OK | os.W_OK)


def main():
  import usb1

  params = Params()
  usbfs_mb = raise_usbfs_memory()
  cloudlog.info(f"blindspotd: USB memory cap {usbfs_mb} MB" if usbfs_mb else "blindspotd: USB memory cap unknown")
  ctx = usb1.USBContext()
  # USB events (the cameras' frames) are handled on their own thread, so writing files, saving and the preview never
  # keep a camera waiting: a stall longer than the queued transfers breaks the stream.
  usb_stop = threading.Event()
  usb_error = threading.Event()

  def usb_events():
    while not usb_stop.is_set():
      try:
        ctx.handleEventsTimeout(tv=0.05)
      except usb1.USBError:
        usb_error.set()
        time.sleep(0.05)
  usb_thread = threading.Thread(target=usb_events, name='blindspot_usb', daemon=True)
  usb_thread.start()

  slots: dict[str | None, CamSlot] = {}  # role -> slot: one per camera plugged in
  lone_right = False  # one camera, its port saved as the right one: it's the right blinker's (view_camera())
  lone_right_param = params.get_bool(LONE_RIGHT_PARAM)  # BlindspotLoneRight: the only camera is the right one
  next_cams = 0.0
  record = params.get_bool("BlindspotCamRecord") or params.get_bool("BlindspotCamSentry")
  view = int(params.get("BlindspotCamView", return_default=True) or 0)
  webcam_main = params.get_bool(WEBCAM_MAIN_PARAM)
  cam_view = int(params.get("OnroadStyle", return_default=True) or 0) == CAM_VIEW_STYLE
  dashboard = params.get_bool("ClusterUI") or cam_view  # they always show the side cameras
  fmt = int(params.get("BlindspotCamFormat", return_default=True) or 0)
  rec_dir: Path | None = None
  recorded_s = 0.0  # seconds of video written (the longest camera's)
  next_sync = 0.0
  out_dir, on_card = storage.INTERNAL_DIR, False
  next_card_check = 0.0
  previews = PreviewMaker()
  turns: dict[str, int] = {}  # cameras mounted on their side: their pictures turned (cameras.py turn)
  flips: set[str] = set()  # cameras shown as they film, not mirrored (cameras.py flip)
  preview_seen: dict[int, int] = {}  # id(camera slot) -> its frame total at its last preview: only new frames make one
  preview_due: dict[bool, float] = {}  # when the dashboard's next left (False) and right (True) pictures are due
  sm = messaging.SubMaster(['carState', 'deviceState', 'pandaStates', 'can'])
  pushed: bool | None = None  # HIGH_BEAM_HOLD in the last STALK_STATUS seen (None: none seen yet)
  rear_until = 0.0  # the rear camera fills the screen until then
  sentry = params.get_bool("BlindspotCamSentry")
  car_sentry = params.get_bool(CAR_SENTRY_PARAM)  # onroad only for the comma cameras' sentry: the car is off
  mic_on = audio.wanted(params)  # the dashcam mic toggle, or sentry mode
  mic = audio.Mic()
  next_mic = 0.0
  next_ptz = 0.0
  follow_mode = int(params.get(ptz.FOLLOW_PARAM, return_default=True) or 0)
  follow = ptz.Follow()
  sweep, distance_tap = ptz.Sweep(), ptz.DistanceTap()
  off_since: float | None = None  # car turned off with sentry mode on
  low_since: float | None = None
  volt_filter = VoltageFilter()
  sentry_rearmed = False  # BlindspotSentryStopped cleared for this drive
  park_since: float | None = None
  last_hub_reset = -HUB_RESET_EVERY
  drops_before = load_drops(time.monotonic())  # earlier recorders' dropouts this drive
  full, next_full = False, 0.0
  restart = False  # stopping so the manager starts a new recorder
  moved = False  # the car has driven since the last save: Park right after starting it isn't the end of a drive
  paused = False  # in park and this drive's video saved: wait for the next drive
  unsaved = False  # something recorded since the last save
  stitch_proc: subprocess.Popen | None = None
  # The manager stops us with SIGINT when going offroad. Python raises KeyboardInterrupt wherever the main thread is,
  # and most of the time that's inside a libusb transfer callback, where ctypes prints and swallows it: we'd keep
  # running until the manager SIGKILLs us, without closing the video or writing "done". A flag is checked instead.
  stop = []
  def on_stop(signum, frame):
    stop.append(signum)
  signal.signal(signal.SIGINT, on_stop)
  signal.signal(signal.SIGTERM, on_stop)
  next_status = next_rec = next_preview = next_params = 0.0
  peek_end, next_peek, peek_is_left = 0.0, 0.0, False  # the comma 3X's swipe right (PEEK_PATH), read a few times a second
  sharing, next_share_check = False, 0.0  # home sentry wants the frames for comma connect (usb_share.py)
  stop_signs, next_sign_frame = False, 0.0  # YoloStopSign: the front camera's newest frame for stopsignd.py
  side_pics = params.get_bool(side_rec.PARAM)  # SideCamRecord: the right camera's pictures for YOLO (side_rec.py)
  side_recorder = side_rec.SideRecorder()
  side_warn, next_side_frame = params.get_bool(sided.PARAM), 0.0  # SideCarWarning: the right camera for sided.py
  side_driving = False  # out of Park with the car on: pictures only then, never from a parked or sentry car
  t0 = time.monotonic()
  outcome = 'failed'
  cloudlog.info("blindspotd: started")

  def end_recording():
    nonlocal rec_dir
    for sl in slots.values():
      sl.close_video()
    rec_dir = None

  def totals():
    frames = sum(sl.total for sl in slots.values())
    ages = [now - sl.last_frame_t for sl in slots.values() if sl.last_frame_t is not None and sl.cam is not None]
    return frames, (min(ages) if ages else None), sum(sl.reconnects for sl in slots.values())

  def cam_ages() -> dict[str, float | None] | None:
    """Each named camera's last-frame age, for the screen's per-camera letters (None with one camera)."""
    if not any(sl.role for sl in slots.values()):
      return None
    return {sl.role: (round(now - sl.last_frame_t, 1) if sl.cam is not None and sl.last_frame_t is not None else None)
            for sl in slots.values() if sl.role}

  write_status('recording', 0, None, 0)
  try:
    while not stop:
      now = time.monotonic()
      if now >= next_share_check:
        sharing = usb_share.wanted()
        next_share_check = now + 1.0
      if now >= next_params:
        record = params.get_bool("BlindspotCamRecord") or sentry  # sentry records whatever Record says
        view = int(params.get("BlindspotCamView", return_default=True) or 0)
        cam_view = int(params.get("OnroadStyle", return_default=True) or 0) == CAM_VIEW_STYLE
        dashboard = params.get_bool("ClusterUI") or cam_view
        webcam_main = params.get_bool(WEBCAM_MAIN_PARAM)
        if params.get_bool(LONE_RIGHT_PARAM) != lone_right_param:
          lone_right_param, next_cams = not lone_right_param, 0.0  # switched in settings: re-check which side right away
        sentry = params.get_bool("BlindspotCamSentry")
        car_sentry = params.get_bool(CAR_SENTRY_PARAM)
        stop_signs = params.get_bool(stopsignd.PARAM)
        side_pics = params.get_bool(side_rec.PARAM)
        side_warn = params.get_bool(sided.PARAM)
        mic_on = audio.wanted(params)  # the dashcam mic toggle, or sentry mode
        follow_mode = int(params.get(ptz.FOLLOW_PARAM, return_default=True) or 0)
        turns, flips = cameras.saved_turns(params), cameras.saved_flips(params)
        new_fmt = int(params.get("BlindspotCamFormat", return_default=True) or 0)
        if new_fmt != fmt:
          fmt = new_fmt
          end_recording()  # a format change starts a new recording
        next_params = now + PARAMS_EVERY

      if now >= next_cams:  # which cameras are plugged in, and which is which
        next_cams = now + CAMS_CHECK_EVERY
        found = {c['port']: c for c in find_uvc_cameras()}
        saved = cameras.saved_roles(params)
        roles = cameras.assign(list(found), saved)
        lone_right = None in roles and (saved.get('right') == roles[None] or lone_right_param)
        if dict(roles) != {r: sl.port for r, sl in slots.items()}:
          gone = [r for r, sl in slots.items() if roles.get(r) != sl.port]
          if gone or (None in roles) != (None in slots):
            end_recording()  # cameras changed (one <-> several, or swapped): a new recording, so files don't mix
          for r in gone:
            slots.pop(r).close_cam()
          for r, port in roles.items():
            if r not in slots:
              slots[r] = CamSlot(r, port)
          cloudlog.info("blindspotd: cameras " + ", ".join(f"{r or 'only'}: {p}" for r, p in sorted(roles.items(), key=str)))
        for sl in slots.values():
          if sl.role is None and sl.lone_side != bool(lone_right):
            sl.lone_side = bool(lone_right)
            sl.close_cam()  # reopened at the size that goes with it
        cam_info = found

      if all_cameras_stuck(slots) and now - last_hub_reset >= HUB_RESET_EVERY:
        last_hub_reset = now
        hub = common_hub([sl.port for sl in slots.values()])
        if hub is None:
          cloudlog.warning("blindspotd: every camera stuck, but they share no hub to reset")
        else:
          for sl in slots.values():
            sl.close_cam()
          resets.note_reset('hub')  # the screen says "Cameras resetting…", the narrator too
          ok = reset_hub(hub)
          cloudlog.warning(f"blindspotd: every camera stuck, reconnected the hub {hub}" if ok else
                           f"blindspotd: every camera stuck, couldn't reconnect the hub {hub}")
          if ok and restart_via_manager(params):
            cloudlog.warning("blindspotd: restarting the recorder after the hub reconnect")
            restart = True
            save_drops(drops_before + totals()[2] + 1, time.monotonic())
            break
      elif camera_stuck(slots) and now - last_hub_reset >= HUB_RESET_EVERY:
        last_hub_reset = now
        stuck = ", ".join(str(sl.role or 'camera') for sl in slots.values() if sl.cam is None and sl.fail_streak >= CAM_RESTART_STREAK)
        if restart_via_manager(params):
          resets.note_reset('restart')
          cloudlog.warning(f"blindspotd: restarting the recorder, {stuck} stuck")
          restart = True
          save_drops(drops_before + totals()[2] + 1, time.monotonic())
          break
          next_cams = 0.0
          now = time.monotonic()

      sm.update(0)
      car_on = not sm.seen['deviceState'] or (sm['deviceState'].started and not car_sentry)
      # sentry mode keeps recording in park: nothing to save until it stops
      in_park = sm.seen['carState'] and sm['carState'].gearShifter == car.CarState.GearShifter.park and not sentry
      park_since = (park_since or now) if in_park else None
      side_driving = car_on and sm.seen['carState'] and sm['carState'].gearShifter != car.CarState.GearShifter.park
      if sm.seen['carState'] and sm['carState'].vEgo > MOVED_SPEED:
        moved = True
      if sentry and not car_on:
        off_since = off_since or now
        stop_why = sentry_stop_reason(sm, now, off_since, low_since)
        volts = car_voltage(sm)
        if volts is not None and sm.updated['pandaStates']:
          smooth = volt_filter.update(volts, now)
          low_since = update_low_since(low_since, smooth, now)
        if stop_why:
          cloudlog.warning(f"blindspotd: sentry mode stopped: {stop_why}")
          params.put_bool("BlindspotSentryStopped", True)  # the manager stops us; the next time the car is on clears it
          break
      else:
        off_since, low_since = None, None
        # the car is on (charging the 12 V battery): sentry mode may run again after it turns off. Nothing used to
        # clear this, so one low-battery stop turned sentry mode off for good.
        if not sentry_rearmed and sm.seen['deviceState'] and sm['deviceState'].started:
          sentry_rearmed = True
          if params.get_bool("BlindspotSentryStopped"):
            params.put_bool("BlindspotSentryStopped", False)
            cloudlog.info("blindspotd: car on, sentry mode ready again for when it turns off")
      if paused and not in_park:
        paused = False  # driving again: the next frame starts a new recording
        cloudlog.info("blindspotd: out of park, recording again")
      elif not paused and park_since is not None and now - park_since >= PARK_SAVE_AFTER and record and moved:
        paused, moved = True, False
        end_recording()
        if unsaved and fmt == VIDEO:
          # the last minutes into HD / LowRes / Upload, uploaded if online, then the card put away (dashcam.py)
          stitch_proc = start_finish(out_dir, on_card)
          if stitch_proc is None and on_card:
            storage.unmount_card()
        elif on_card:
          storage.unmount_card()
          dashcam.write_status('saved', True, card_removable=not storage.is_mounted())
        out_dir, on_card, unsaved = storage.INTERNAL_DIR, False, False
        cloudlog.info("blindspotd: parked, saving the video")
      if record and not paused and not on_card and now >= next_card_check and not card_busy(stitch_proc):
        next_card_check = now + CARD_CHECK_EVERY
        if (card := storage.mount_card()) is not None:
          out_dir, on_card = card, True
          end_recording()  # the next frame starts a new recording on the card
          cloudlog.info(f"blindspotd: recording to the USB card ({card})")
        elif storage.usb_disks():
          next_card_check = now + 60.0  # a card is there but won't mount (exFAT/NTFS?): don't hammer it
          cloudlog.warning("blindspotd: USB card found but it won't mount, format it FAT32 or ext4")
      # pan, tilt or zoom the gimbal camera on request (ptz.py: the terminal now, the voice assistant later)
      if now >= next_ptz:
        next_ptz = now + 0.1
        cmd = ptz.take()
        if cmd is not None:
          res = ptz.run(cmd, slots)
          cloudlog.info(f"blindspotd: camera move: {res['msg']}")
        if follow_mode and sm.seen['carState']:
          cs = sm['carState']
          took = follow.update(follow_mode, cs.leftBlinker, cs.rightBlinker, cs.steeringAngleDeg, now, ptz.mover(slots))
          if took is not None:
            cloudlog.debug(f"blindspotd: camera follows: pan {took} deg")
      # a tap of the distance button tilts the gimbal camera to its next position (every carState: taps are brief)
      if sm.updated['carState'] and sm['carState'].buttonEvents and distance_tap.update(sm['carState'].buttonEvents, now):
        took = sweep.tap(ptz.mover(slots))
        if took is not None:
          cloudlog.info(f"blindspotd: distance button: camera tilted to {took} deg")
      # the cabin's sound from a separate USB mic while recording, for the front camera's videos (audio.py)
      if now >= next_mic:
        next_mic = now + 1.0
        mic_role = 'right' if any(sl.rec_role == 'right' and sl.role is None for sl in slots.values()) else 'front'
        mic_dir = out_dir / dashcam.HD / dashcam.cam_dir(mic_role) if (rec_dir is not None and fmt == VIDEO) else None
        mic.update(mic_dir, mic_on, [sl.port for sl in slots.values()], dashcam.boot_id(), now)
      if now >= next_full:
        next_full = now + FULL_CHECK_EVERY
        full = record and storage.is_full(out_dir, on_card)
      if now >= next_status:
        frames, age, reconnects = totals()
        save_drops(drops_before + reconnects)
        streaming = any(sl.cam is not None for sl in slots.values())
        write_status('parked' if paused else 'recording' if streaming else 'reconnecting', frames, age, reconnects,
                     storage='card' if on_card else 'internal', sentry=sentry and not car_on,
                     cams=cam_ages(), drops=drops_before + reconnects, full=full, plugged=len(slots))
        next_status = now + STATUS_EVERY

      if usb_error.is_set():
        usb_error.clear()
        for sl in slots.values():
          if sl.cam is not None:
            sl.cam.failed = True
      time.sleep(0.008)  # frames arrive on the USB thread: every 33 ms at 30 fps, so look often enough not to skip one
      now = time.monotonic()
      wrote_this_loop = False

      for sl in list(slots.values()):
        name = sl.role or 'camera'
        if sl.cam is None:
          if now < sl.next_open:
            continue
          info = cam_info.get(sl.port)
          try:
            if info is None or not open_node(info['bus'], info['dev']):
              raise LookupError("camera not on the bus")
            # With several cameras, each is held to single-transaction USB packets (<= 1024 B) from the start: they ask
            # for far more than their MJPEG needs (720p: ~120 kB frames, 3.6 MB/s; 800 B/packet carries 6.4 MB/s),
            # and the first one to start took a 2400 B slot, squeezing the other onto a tiny one (~10 fps each).
            # One camera: what it asks for, and while sessions die right away, every other try the small packets.
            cap = SAFE_PACKET if len(slots) > 1 else packet_cap(sl.fail_streak)
            # auto-exposure priority set back to 1 (STEADY_FPS): a slower frame rate in the dark, but a picture
            sl.cam = Camera(usb1, ctx, info['vid'], info['pid'], sl.sizes, FPS, sl.asm, verbose=False,
                            max_packet=cap, where=(info['bus'], info['dev']), steady_fps=STEADY_FPS,
                            queue=queue_cap(sl.fail_streak))
            sl.cam.start()
            if sl.cam.size != sl.size:
              if sl.video is not None:  # another size mid-drive (a different camera plugged in): a new recording
                end_recording()
              cloudlog.info(f"blindspotd: {name} recording at {sl.cam.size[0]}x{sl.cam.size[1]}, " +
                            f"{getattr(sl.cam, 'packet', None)} B/packet, steady fps {getattr(sl.cam, 'steady', None)}")
              sl.size = sl.cam.size
            sl.cam_opened_t = now
            if sl.last_frame_t is not None:
              sl.reconnects += 1
            if sl.fail_streak <= 3 or sl.fail_streak % 10 == 0:
              cloudlog.info(f"blindspotd: {name} streaming ({sl.reconnects} reconnects, {queue_cap(sl.fail_streak)} packets queued)")
          except Exception as e:  # anything from a camera half on the bus: retry, never crash the recorder
            sl.cam = None
            sl.fail_streak += 1
            if sl.fail_streak <= 3 or sl.fail_streak % 10 == 0:
              cloudlog.warning(f"blindspotd: {name} not available ({sl.fail_streak} in a row): {e!r}")
            sl.next_open = now + reopen_delay(sl.fail_streak)
          continue

        cam = sl.cam
        if not cam.failed and now - max(sl.cam_opened_t, sl.last_frame_t or 0.0) > NO_FRAME_REOPEN:
          # the camera can drop off and come back without libusb telling the open transfers (they just stop):
          # no frames for a few seconds means reopen it
          cloudlog.warning(f"blindspotd: {name}: no frames for {NO_FRAME_REOPEN:.0f} s, reopening it")
          cam.failed = True
        if cam.failed:
          # a session that died within seconds counts toward the back-off; one that streamed a while resets it
          sl.fail_streak = sl.fail_streak + 1 if now - sl.cam_opened_t < 10.0 else 1
          sl.next_open = now + reopen_delay(sl.fail_streak)
          if sl.fail_streak <= 3 or sl.fail_streak % 10 == 0:
            why = getattr(cam, "fail_reason", "") or "no frames"
            cloudlog.warning(f"blindspotd: {name} dropped ({why}), reopening in {reopen_delay(sl.fail_streak):.1f} s " +
                             f"({sl.fail_streak} in a row)")
          try:
            if sl.fail_streak in (3, 6) and hasattr(cam, "reset"):
              # sessions keep dying right away: reset the camera, which also frees any USB bandwidth left reserved
              cloudlog.warning(f"blindspotd: resetting the {name}")
              cam.reset()
          except Exception:
            pass
          sl.close_cam()
          continue

        if len(sl.asm.frames) > sl.seen:
          sl.total += len(sl.asm.frames) - sl.seen
          sl.last_frame_t = now
          sl.frame = sl.asm.frames[-1]
          sl.video_frame = sl.frame
          try:
            if not STEADY_FPS and sl.dark.stuck(now, sl.total, lambda f=sl.frame: cameras.brightness(ensure_dht(f))) and cam.let_rate_drop():
              cloudlog.info(f"blindspotd: {name}: dark at full frame rate, told again to slow down for a brighter picture")
          except Exception as e:
            cloudlog.warning(f"blindspotd: {name}: exposure not set ({e!r})")
          if stop_signs and now >= next_sign_frame and (sl.role == 'front' or (sl.role is None and len(slots) == 1)):
            next_sign_frame = now + 1.0 / SIGN_FRAME_HZ
            try:
              tmp = stopsignd.FRAME_PATH.with_name(stopsignd.FRAME_PATH.name + '.tmp')
              tmp.write_bytes(ensure_dht(sl.frame))  # some cameras leave the Huffman tables out
              os.replace(tmp, stopsignd.FRAME_PATH)
            except OSError:
              pass
          if side_warn and now >= next_side_frame and sl.role == side_rec.pick_role(list(slots)):
            next_side_frame = now + 1.0 / sided.FRAME_HZ
            try:
              tmp = sided.FRAME_PATH.with_name(sided.FRAME_PATH.name + '.tmp')
              tmp.write_bytes(ensure_dht(sl.frame))
              os.replace(tmp, sided.FRAME_PATH)
            except OSError:
              pass
          if side_pics and side_driving and sl.role == side_rec.pick_role(list(slots)):
            try:
              side_recorder.offer(ensure_dht(sl.frame), now)
            except OSError as e:
              cloudlog.warning(f"blindspotd: side camera picture not saved ({e})")
          if sharing and now >= sl.next_share:
            sl.next_share = now + 1.0 / usb_share.SHARE_FPS
            try:
              usb_share.share(sl.role, ensure_dht(sl.frame))
            except OSError:
              pass
          if record and not paused and (fmt == VIDEO or now >= next_rec):
            try:
              if rec_dir is None:
                rec_dir = out_dir / dashcam.HD  # minutes go to HD/<Camera>/ (dashcam.py)
                rec_dir.mkdir(parents=True, exist_ok=True)
                for other in slots.values():
                  other.video_seg, other.next_video = 0, now
                for old in dashcam.trim(out_dir, on_card):
                  cloudlog.info(f"blindspotd: deleted old video {old.name} (space)")
              if fmt == VIDEO:
                if sl.video is None or now >= sl.video_end:
                  if sl.video is not None:
                    sl.video.close()
                    dashcam.trim(out_dir, on_card)
                  # a hidden working file until dashcam.py names it for when it really started (the clock can be off)
                  sl.video = MjpegAviWriter(dashcam.work_path(out_dir, sl.rec_role, now, time.time()),  # noqa: TID251
                                            sl.size[0], sl.size[1], FPS, measure=True)
                  sl.video_seg += 1
                  sl.video_end = now + VIDEO_SEGMENT
                # constant frame rate, so the video plays at real speed: the camera gives a bit under what's asked,
                # so repeat the latest frame when a tick has no new one. Catch up at most 1 s after a stall.
                sl.next_video = max(sl.next_video, now - 1.0)
                while sl.next_video <= now:
                  sl.video.write(ensure_dht(sl.video_frame))
                  sl.recorded += 1
                  unsaved = True
                  sl.next_video += 1.0 / FPS
                recorded_s = max(recorded_s, sl.recorded / FPS)
                if now >= next_sync:
                  sl.video.sync()
              else:
                frames_dir = out_dir / 'Frames' / dashcam.cam_dir(sl.role)  # BlindspotCamFormat 1: detector tests
                frames_dir.mkdir(parents=True, exist_ok=True)
                with open(frames_dir / f"{sl.recorded:05d}_{now - t0:08.2f}.jpg", 'wb') as f:
                  f.write(ensure_dht(sl.frame))
                sl.recorded += 1
                unsaved = True
                wrote_this_loop = True
                if sl.recorded % 600 == 0:  # every ~5 min
                  dashcam.trim(out_dir, on_card)
            except OSError as e:
              cloudlog.warning(f"blindspotd: writing to {'the card' if on_card else '/data'} failed ({e}), switching to /data")
              end_recording()
              if on_card:
                storage.unmount_card()
              out_dir, on_card = storage.INTERNAL_DIR, False
              next_card_check = now + 30.0  # don't retry a failing card right away
        if len(sl.asm.frames) > 50:
          sl.asm.frames = sl.asm.frames[-1:]
        sl.seen = len(sl.asm.frames)

      if fmt == VIDEO and now >= next_sync:
        next_sync = now + VIDEO_SYNC_EVERY
      if wrote_this_loop:
        next_rec = now + 1.0 / RECORD_FPS
      # each push of the high-beam stalk forward (HIGH_BEAM_HOLD flips) opens the OBSBOT (or, without one, the rear
      # camera) full screen, or closes it if it's open
      if sm.updated['can']:
        push = stalk_pushed(sm['can'])
        if push is not None:
          if pushed is not None and push != pushed and any(r in slots for r in STALK_VIEW):
            rear_until = 0.0 if now < rear_until else now + REAR_VIEW_S
          pushed = push
      # the blinker view: the camera on the side being signalled (view_camera(): the only camera goes with the side
      # its port is saved as, left unless it's the right one);
      # with no blinker, the rear camera for a while after a flash
      if now >= next_peek:
        peek_end, next_peek, peek_is_left = peek_until(), now + 0.2, peek_left()
      peek = now < peek_end  # the comma 3X's swipe right: the side camera, whatever BlindspotCamView says
      if (view or peek or webcam_main) and now >= next_preview and slots:
        blinker = (sm.seen['carState'] and (sm['carState'].leftBlinker or sm['carState'].rightBlinker)) or peek
        stalk_cam = next((slots[r] for r in STALK_VIEW if r in slots), None)
        rear = not blinker and now < rear_until and stalk_cam is not None
        to_right = (not peek_is_left) if peek else bool(sm.seen['carState'] and sm['carState'].rightBlinker)
        src, right = view_camera(slots, to_right, rear, stalk_cam, lone_right)
        main = webcam_main and not (blinker and view) and not rear
        if main:  # Webcam as Main View: the camera is the driving screen's picture, as it films, smooth and sharp
          src, right = main_camera(slots), False
        # the dashboard's pictures, left and right in turn: with nothing filling the screen, or when the side being
        # signalled has no camera
        both = dashboard_cameras(slots, lone_right) if dashboard and not main and (src is None or not (blinker or rear)) else []
        if both:
          src, right = next_picture(both, preview_seen, preview_due, now)
        if has_new_frame(src, preview_seen, now):
          side = src.role or ('right' if lone_right else 'left')  # a lone camera: the side it shows on
          mirror = False if main else mirrored(src.role, side, flips, cam_view)
          previews.submit(ensure_dht(src.frame), preview_size(src.size, PREVIEW_HD and bool(blinker or rear or main) and not both), mirror, turns.get(side, 0),
                          RIGHT_PREVIEW_PATH if right else REAR_PREVIEW_PATH if rear else PREVIEW_PATH)
          preview_seen[id(src)] = src.total
          # 0.8 of the interval: a camera frame landing just early isn't held back a whole tick (the new-frame check
          # above keeps it from going over the camera's own rate)
          # (the dashboard's have their own times: next_picture())
          next_preview = now if both else now + 0.8 / (PREVIEW_FPS_BLINKER if blinker or rear or main else PREVIEW_FPS)
    outcome = 'reconnecting' if restart else 'done'
  except KeyboardInterrupt:
    outcome = 'done'
  finally:
    previews.stop()
    mic.close()
    for sl in slots.values():
      sl.close_cam()
    usb_stop.set()
    usb_thread.join(timeout=1.0)
    for sl in slots.values():
      sl.close_video()  # writes the index, so the last file plays without repair
    frames, _, reconnects = totals() if slots else (0, None, 0)
    write_status(outcome, frames, None, reconnects, storage='card' if on_card else 'internal',
                 video_s=recorded_s if (record and fmt == VIDEO) else None)
    # the drive's last minutes into the HD / LowRes / Upload folders, in the background: it can take longer than the
    # manager waits for us. It puts the card away when done.
    if restart:
      pass  # back in a few seconds: the minutes are finished when the drive ends, with the rest
    elif not (unsaved and fmt == VIDEO and start_finish(out_dir, on_card)) and on_card:
      storage.unmount_card()  # flush and release the card, so it can be pulled once parked
    for p in (PREVIEW_PATH, RIGHT_PREVIEW_PATH, REAR_PREVIEW_PATH):
      try:
        os.remove(p)
      except OSError:
        pass
    cloudlog.info(f"blindspotd: stopped, {frames} frames, {recorded_s:.0f} s of video, {reconnects} reconnects, " +
                  f"cameras: {', '.join(str(r or 'only') for r in slots) or 'none'}")


if __name__ == "__main__":
  main()
