"""The comma's own road video (qcamera.ts) with openpilot's data drawn on it, for the dashcam's qcamera uploads
(dashcam.py), laid out like op-replay-clipper's ui-alt: the video on the left with the set speed, the speed, the
Experimental-mode mark, the alert ("Changing Lanes") and openpilot's planned path on the road; a telemetry panel on
the right (steering target, applied, delta and actual, the steering wheel turned to match, hands on the wheel, the
driver's gas and brake, openpilot's throttle and brake, acceleration); the time, the driving model being
tested and the segment along the top.

The data comes from each segment's qlog (10 times a second), lined up with the video by the frames' own encode times
(qNarrowRoadEncodeIdx). It re-encodes the small video (526x330, 20 fps): about a minute of one CPU core per 5 minutes
of driving on the comma, at low priority. Without a readable qlog, or without PyAV, dashcam.py joins the plain video.
"""
import bisect
import math
import time
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).resolve().parents[1] / 'assets' / 'fonts'
FPS = 20
PANEL_W = 300
HEADER_H = 34
MS_TO_MPH = 2.23694
HEIGHT_INIT = 1.22  # the camera above the road until calibration says (openpilot's HEIGHT_INIT)
PATH_HALF_W = 0.9  # m, like openpilot's path
PATH_MAX_X = 100.0  # m ahead at most
T_IDXS = [10.0 * (i / 32) ** 2 for i in range(33)]  # the model's times (ModelConstants.T_IDXS): the path's polynomial in t
CAMERAS = {'os04c10': (1344, 760, 1141.5)}  # sensor: width, height, focal length of the full road frame
CAMERA_DEFAULT = (1928, 1208, 2648.0)  # ar0231 / ox03c10
QCAM_SIZE = (526, 330)  # loggerd scales the whole road frame to this, whatever its shape
CODEC_OPTIONS = {'preset': 'ultrafast', 'crf': '26', 'maxrate': '700k', 'bufsize': '1400k'}  # ultrafast: the encode is most of the work
WHITE, GREY, BLUE, ORANGE, GREEN, RED = (255, 255, 255), (160, 165, 175), (110, 180, 255), (255, 140, 60), (60, 200, 100), (230, 70, 60)
BG, PANEL_BG = (8, 10, 16), (16, 20, 30)


@dataclass
class Sample:
  """openpilot at one moment (what's drawn)."""
  v_ego: float = 0.0  # m/s
  v_cruise: float = 0.0  # km/h (255 or 0: not set)
  steer_actual: float = 0.0
  steer_target: float | None = None
  steer_applied: float | None = None  # degrees (angle cars) ...
  torque: float | None = None  # ... or the steering torque, -1..1 (torque cars, like the Accord)
  steering_pressed: bool = False
  gas: bool = False
  brake: bool = False
  accel_cmd: float = 0.0
  a_ego: float = 0.0
  a_target: float | None = None
  lat_active: bool = False
  long_active: bool = False
  alert: str = ''
  experimental: bool = False
  path: tuple = ()  # openpilot's planned path ((x, y, z), ...) in metres, calibrated frame, y right z down (drivingModelData)
  rpy: tuple | None = None  # the camera's calibration (extrinsicsCalibration.rpyCalib)
  height: float = HEIGHT_INIT  # the camera's height above the road (extrinsicsCalibration.height)
  sensor: str = ''  # the road camera's sensor (narrowRoadCameraState.sensor): its focal length and frame size
  wall: float | None = None  # the time of day, if known


@dataclass
class Track:
  """One segment's data: samples by monotonic time, and each video frame's time."""
  times: list[int] = field(default_factory=list)
  samples: list[Sample] = field(default_factory=list)
  frame_times: list[int] = field(default_factory=list)
  name: str = ''
  model: str = ''  # the driving model, as the settings name it (from the segment's start)

  def at(self, t: int) -> Sample:
    i = bisect.bisect_right(self.times, t) - 1
    return self.samples[max(i, 0)] if self.samples else Sample()


def read_track(msgs, name: str = '') -> Track:
  """Messages of one segment (a LogReader, or anything with which()/logMonoTime) -> Track. A sample is taken every
  carState (10 a second in a qlog) with the latest of everything else."""
  tr = Track(name=name)
  cur = Sample()
  wall_offset = None
  frames: list[tuple[int, int]] = []
  for m in msgs:
    w = m.which()
    t = m.logMonoTime
    if w == 'carState':
      cs = m.carState
      cur.v_ego, cur.steer_actual, cur.a_ego = cs.vEgo, cs.steeringAngleDeg, cs.aEgo
      cur.v_cruise = getattr(cs, 'vCruise', 0.0) or cs.cruiseState.speed * 3.6
      cur.steering_pressed, cur.gas, cur.brake = cs.steeringPressed, cs.gasPressed, cs.brakePressed
      s = Sample(**vars(cur))
      if wall_offset is not None:
        s.wall = t / 1e9 + wall_offset
      tr.times.append(t)
      tr.samples.append(s)
    elif w == 'carControl':
      cc = m.carControl
      cur.accel_cmd, cur.lat_active, cur.long_active = cc.actuators.accel, cc.latActive, cc.longActive
      cur.torque = cc.actuators.torque
    elif w == 'carOutput':
      a = m.carOutput.actuatorsOutput.steeringAngleDeg
      cur.steer_applied = a if a else None
    elif w == 'controlsState':
      lat = m.controlsState.lateralControlState
      st = getattr(lat, lat.which(), None)
      cur.steer_target = getattr(st, 'steeringAngleDesiredDeg', None) if st is not None else None
    elif w == 'longitudinalPlan':
      cur.a_target = m.longitudinalPlan.aTarget
    elif w == 'drivingModelData':
      cur.path = path_points(m.drivingModelData.path)
    elif w == 'extrinsicsCalibration':
      cal = m.extrinsicsCalibration
      if len(cal.rpyCalib) == 3:
        cur.rpy = tuple(cal.rpyCalib)
      if len(cal.height):
        cur.height = cal.height[0]
    elif w == 'narrowRoadCameraState':
      cur.sensor = str(m.narrowRoadCameraState.sensor)
    elif w == 'initData':
      tr.model = model_name({e.key: bytes(e.value) for e in m.initData.params.entries})
    elif w == 'selfdriveState':
      sd = m.selfdriveState
      cur.alert, cur.experimental = sd.alertText1, sd.experimentalMode
    elif w == 'clocks':
      wall_offset = m.clocks.wallTimeNanos / 1e9 - t / 1e9
    elif w in ('qNarrowRoadEncodeIdx', 'qRoadEncodeIdx'):
      e = getattr(m, w)
      frames.append((e.frameId, e.timestampEof or t))
  tr.frame_times = [ts for _, ts in sorted(frames)]
  return tr


def read_qlog(segment_dir: Path) -> Track | None:
  for name in ('qlog.zst', 'qlog'):
    q = segment_dir / name
    if q.is_file():
      try:
        from openpilot.tools.lib.logreader import LogReader
        return read_track(LogReader(str(q)), segment_dir.name)
      except Exception:
        return None
  return None


def path_points(poly) -> tuple:
  """drivingModelData's path (a polynomial in time per axis, fitted to modelV2.position) back to points."""
  cx, cy, cz = list(poly.xCoefficients), list(poly.yCoefficients), list(poly.zCoefficients)
  if not cx:
    return ()
  ev = lambda c, t: sum(a * t ** i for i, a in enumerate(c))  # noqa: E731
  return tuple((round(ev(cx, t), 2), round(ev(cy, t), 2), round(ev(cz, t), 2)) for t in T_IDXS)


def project(s: Sample, pts, size: tuple[int, int]):
  """Points in the calibrated frame (openpilot's device frame: x ahead, y right, z down; metres) -> qcamera pixels,
  or None behind the camera."""
  import numpy as np
  from openpilot.common.transformations.camera import view_frame_from_device_frame
  from openpilot.common.transformations.orientation import rot_from_euler
  w, h, f = CAMERAS.get(s.sensor, CAMERA_DEFAULT)
  K = np.array([[f * size[0] / w, 0, size[0] / 2], [0, f * size[1] / h, size[1] / 2], [0, 0, 1]])
  E = view_frame_from_device_frame @ rot_from_euler(list(s.rpy or (0.0, 0.0, 0.0)))
  v = K @ E @ np.asarray(pts, dtype=float).T
  return [None if z < 1e-3 else (x / z, y / z) for x, y, z in v.T]


@lru_cache(maxsize=4)
def experimental_mark(r: int) -> Image.Image:
  """openpilot's Experimental-mode mark: two thick orbits crossed in an X and linked (each passes over the other
  once), orange at their ends shading to red near the middle, round a red nucleus, on a dark disc. Drawn 4x larger
  and scaled down, so the curves are smooth."""
  k = 4
  R = r * k
  bg = (14, 14, 16, 235)
  im = Image.new('RGBA', (2 * R, 2 * R), (0, 0, 0, 0))
  d = ImageDraw.Draw(im)
  d.ellipse((0, 0, 2 * R - 1, 2 * R - 1), fill=bg)
  lw = max(2, int(R * 0.10))
  halo = lw + max(2, int(R * 0.07))  # the dark gap where one orbit passes over the other
  a, b = R * 0.74, R * 0.27
  steps = 96

  def orbit(rot: float) -> list[tuple[float, float, float]]:
    c, sn = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    out = []
    for i in range(steps + 1):
      u = 2 * math.pi * i / steps
      x, y = a * math.cos(u), b * math.sin(u)
      out.append((R + x * c - y * sn, R + x * sn + y * c, abs(math.cos(u))))  # 1 at the ends, 0 at the middle
    return out

  def stroke(pts, lo: int, hi: int) -> None:
    for i in range(lo, hi):
      (x0, y0, e), (x1, y1, _) = pts[i], pts[i + 1]
      d.line((x0, y0, x1, y1), fill=bg, width=halo)
    for i in range(lo, hi):
      (x0, y0, e), (x1, y1, _) = pts[i], pts[i + 1]
      col = (255, int(80 + 80 * e), int(38 + 8 * e), 255)  # orange at the ends, red near the middle
      d.line((x0, y0, x1, y1), fill=col, width=lw)
      d.ellipse((x0 - lw / 2, y0 - lw / 2, x0 + lw / 2, y0 + lw / 2), fill=col)

  one, two = orbit(-45), orbit(45)
  stroke(one, 0, steps)
  stroke(two, 0, steps)
  stroke(one, steps // 8, 3 * steps // 8)  # orbit one back over orbit two at one crossing: linked
  n = R * 0.15
  d.ellipse((R - n, R - n, R + n, R + n), fill=(236, 52, 38, 255))
  return im.resize((2 * r, 2 * r), Image.LANCZOS)


def draw_path(d: ImageDraw.ImageDraw, size: tuple[int, int], s: Sample) -> None:
  """openpilot's planned path on the road, like its driving screen: fading with distance; green while openpilot
  steers (Experimental mode too), grey otherwise."""
  pts = [p for p in s.path if 0.0 <= p[0] <= PATH_MAX_X]
  if len(pts) < 2:
    return
  z_off = s.height  # the path is drawn on the road, the camera's height below it (z is down)
  left = project(s, [(x, y - PATH_HALF_W, z + z_off) for x, y, z in pts], size)
  right = project(s, [(x, y + PATH_HALF_W, z + z_off) for x, y, z in pts], size)
  rgb = GREEN if s.lat_active else (200, 200, 200)
  n = len(pts)
  for i in range(n - 1):
    quad = (left[i], left[i + 1], right[i + 1], right[i])
    if any(q is None for q in quad):
      continue
    alpha = int(120 * (1 - i / (n - 1)) + 25)
    d.polygon(quad, fill=(*rgb, alpha))


def model_name(params: dict[str, bytes]) -> str:
  """The driving model's name from the params logged at the segment's start (initData), like the settings show it:
  the big model's slot while it runs or loads, else the small one's; an empty slot is the Default."""
  import json
  big = params.get('ChestnutActive') == b'1' or params.get('ChestnutLoading') == b'1'
  raw = params.get('ModelManager_ActiveBundleChestnut' if big else 'ModelManager_ActiveBundle')
  try:
    name = json.loads(raw)['displayName'] if raw else ''
  except (ValueError, TypeError, KeyError):
    name = ''
  if name:
    return name
  try:
    from openpilot.sunnypilot.models.model_name import DEFAULT_BIG_MODEL, DEFAULT_MODEL
    return f"{DEFAULT_BIG_MODEL if big else DEFAULT_MODEL} (Default)"
  except ImportError:
    return ''


@lru_cache(maxsize=16)
def font(size: int, weight: str = 'Bold') -> ImageFont.FreeTypeFont:
  bold = weight in ('Bold', 'SemiBold', 'ExtraBold', 'Black')
  for path in (FONTS / f'Inter-{weight}.ttf', Path('/usr/share/fonts/truetype/dejavu') / ('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf')):
    try:
      return ImageFont.truetype(str(path), size)
    except OSError:
      continue
  return ImageFont.load_default(size)


def _text_c(d: ImageDraw.ImageDraw, xy, text, f, fill):
  w = d.textlength(text, font=f)
  d.text((xy[0] - w / 2, xy[1]), text, font=f, fill=fill)


def _deg(v: float | None) -> str:
  return '--' if v is None else f"{v:+.1f} deg"


def video_overlay(size: tuple[int, int], s: Sample, metric: bool = False) -> Image.Image:
  """Set speed, speed, Experimental mark and alert, transparent, to go over the video."""
  w, h = size
  o = Image.new('RGBA', size, (0, 0, 0, 0))
  d = ImageDraw.Draw(o)
  draw_path(d, size, s)
  k = 3.6 if metric else MS_TO_MPH
  # MAX box
  bw, bh = int(h * 0.2), int(h * 0.24)
  d.rounded_rectangle((10, 10, 10 + bw, 10 + bh), radius=10, fill=(20, 20, 24, 200), outline=(200, 200, 200, 140), width=2)
  _text_c(d, (10 + bw / 2, 14), 'MAX', font(int(bh * 0.22), 'SemiBold'), GREY)
  set_ok = 0 < s.v_cruise < 250
  set_v = (s.v_cruise if metric else s.v_cruise / 1.609344) if set_ok else None
  _text_c(d, (10 + bw / 2, 14 + bh * 0.3), f"{set_v:.0f}" if set_v is not None else '–', font(int(bh * 0.45)), WHITE)
  # speed
  _text_c(d, (w / 2, 6), f"{max(0.0, s.v_ego) * k:.0f}", font(int(h * 0.24)), WHITE)
  _text_c(d, (w / 2, 6 + h * 0.27), 'km/h' if metric else 'mph', font(int(h * 0.07), 'Medium'), (220, 220, 220))
  # Experimental mode: openpilot's atom
  if s.experimental:
    r = int(h * 0.105)
    atom = experimental_mark(r)
    o.alpha_composite(atom, (w - 12 - 2 * r, 10))
  # alert
  if s.alert:
    f = font(int(h * 0.09))
    tw = d.textlength(s.alert, font=f)
    ah = int(h * 0.17)
    x0, x1 = max(8, w / 2 - tw / 2 - 30), min(w - 8, w / 2 + tw / 2 + 30)
    d.rounded_rectangle((x0, h - ah - 10, x1, h - 10), radius=10, fill=(24, 24, 26, 225))
    _text_c(d, (w / 2, h - ah - 10 + (ah - f.size) / 2 - 2), s.alert, f, WHITE)
  return o


def panel(height: int, s: Sample) -> Image.Image:
  """The telemetry panel on the right."""
  p = Image.new('RGB', (PANEL_W, height), PANEL_BG)
  d = ImageDraw.Draw(p)
  small, val = font(11, 'SemiBold'), font(15, 'Bold')
  d.text((14, 8), 'TELEMETRY', font=font(12, 'SemiBold'), fill=GREY)
  # the steering wheel, turned like the real one; dots on the rim: target (blue), applied (orange), actual (white)
  r = min(34, height // 9)
  cx, cy = PANEL_W // 2, 30 + r
  d.ellipse((cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6), outline=(52, 60, 76), width=2)
  wheel = steering_wheel(r, round(s.steer_actual * 2) / 2)
  p.paste(wheel, (cx - r, cy - r), wheel)
  for ang, col, out in ((s.steer_target, BLUE, 15), (s.steer_applied, ORANGE, 9), (s.steer_actual, WHITE, 3)):
    if ang is None:
      continue
    a = math.radians(90 + ang)  # openpilot's angle: + is left, counter-clockwise
    x, y = cx + math.cos(a) * (r + out), cy - math.sin(a) * (r + out)
    d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=col)
  y = cy + r + 10
  applied = _deg(s.steer_applied) if s.steer_applied is not None else ('--' if s.torque is None else f"{s.torque * 100:+.0f}% torque")
  delta = None if s.steer_target is None else s.steer_target - s.steer_actual
  rows = [('TARGET', _deg(s.steer_target), BLUE), ('APPLIED', applied, ORANGE), ('DELTA', _deg(delta), BLUE),
          ('ACTUAL', _deg(s.steer_actual), WHITE), ('HANDS', 'ON WHEEL' if s.steering_pressed else 'OFF', WHITE)]
  for label, v, col in rows:
    d.text((14, y + 2), label, font=small, fill=GREY)
    d.text((110, y), v, font=val, fill=col)
    y += 19
  y += 4
  d.text((14, y), 'DRIVER', font=small, fill=GREY)
  d.text((150, y), 'OPENPILOT', font=small, fill=GREY)
  y += 16
  thr = max(0.0, min(1.0, s.accel_cmd / 2.0)) if s.long_active else 0.0
  brk = max(0.0, min(1.0, -s.accel_cmd / 3.5)) if s.long_active else 0.0
  for label, on, op_label, frac, col in (('GAS', s.gas, 'THROTTLE', thr, GREEN), ('BRAKE', s.brake, 'BRAKE', brk, RED)):
    d.text((14, y), label, font=small, fill=GREY)
    d.text((14, y + 13), 'ON' if on else 'OFF', font=small, fill=WHITE if on else GREY)
    d.text((150, y), op_label, font=small, fill=GREY)
    d.text((PANEL_W - 46, y), f"{frac * 100:.0f}%", font=small, fill=WHITE)
    d.rectangle((150, y + 15, PANEL_W - 14, y + 21), fill=(45, 50, 62))
    d.rectangle((150, y + 15, 150 + (PANEL_W - 164) * frac, y + 21), fill=col)
    y += 30
  for i, (label, v) in enumerate((('A EGO', s.a_ego), ('A TARGET', s.a_target), ('CMD', s.accel_cmd))):
    x = 14 + i * 95
    d.text((x, y), label, font=small, fill=GREY)
    d.text((x, y + 13), '--' if v is None else f"{v:+.2f}", font=val, fill=WHITE)
  return p


@lru_cache(maxsize=256)
def steering_wheel(r: int, angle: float) -> Image.Image:
  """A white steering wheel with three openings (a long one over the top, two ovals below), turned by angle
  (degrees, + to the left). Drawn 4x larger and scaled down, so the edges are smooth."""
  k = 4
  R = r * k
  im = Image.new('RGBA', (2 * R, 2 * R), (0, 0, 0, 0))
  d = ImageDraw.Draw(im)
  d.ellipse((0, 0, 2 * R - 1, 2 * R - 1), fill=WHITE)
  hole = (*PANEL_BG, 255)

  def at(ang: float, rad: float) -> tuple[float, float]:
    return R + math.cos(math.radians(ang)) * rad, R - math.sin(math.radians(ang)) * rad

  # over the top, between the left and right spokes: a band following the rim, rounded at its ends
  r0, r1, a0, a1 = R * 0.38, R * 0.80, 34, 146
  band = [at(a0 + (a1 - a0) * i / 40, r1) for i in range(41)] + [at(a1 - (a1 - a0) * i / 40, r0) for i in range(41)]
  d.polygon(band, fill=hole)
  for a in (a0, a1):
    x, y = at(a, (r0 + r1) / 2)
    e = (r1 - r0) / 2
    d.ellipse((x - e, y - e, x + e, y + e), fill=hole)
  # below, either side of the bottom spoke: ovals along the rim
  for a in (222, 318):
    cxh, cyh = at(a, R * 0.56)
    lng, wid = R * 0.30, R * 0.19
    ovl = Image.new('L', (int(2 * lng) + 2, int(2 * lng) + 2), 0)
    ImageDraw.Draw(ovl).ellipse((1, lng - wid + 1, 2 * lng + 1, lng + wid + 1), fill=255)
    ovl = ovl.rotate(a - 90, resample=Image.BICUBIC)  # long along the rim
    im.paste(Image.new('RGBA', ovl.size, hole), (int(cxh - ovl.width / 2), int(cyh - ovl.height / 2)), ovl)
  im = im.rotate(angle, resample=Image.BICUBIC)
  return im.resize((2 * r, 2 * r), Image.LANCZOS)


def header(width: int, s: Sample, name: str, t_in: float, model: str = '') -> Image.Image:
  hd = Image.new('RGB', (width, HEADER_H), BG)
  d = ImageDraw.Draw(hd)
  clock = time.strftime('%H:%M:%S', time.localtime(s.wall)) if s.wall else '--:--:--'
  d.text((10, 7), f"{clock}  •  {t_in:.0f}s", font=font(16), fill=WHITE)
  f = font(12, 'Medium')
  tw = d.textlength(name, font=f)
  d.text((width - tw - 10, 10), name, font=f, fill=GREY)
  if model:  # the model being tested, in the middle
    fm = font(14, 'SemiBold')
    left, right = 190, width - tw - 20
    while model and d.textlength(f"MODEL  {model}", font=fm) > right - left:
      model = model[:-2] + '…' if len(model) > 2 else ''
    _text_c(d, ((left + right) / 2, 8), f"MODEL  {model}", fm, BLUE)
  return hd


def _key(s: Sample) -> tuple:
  return tuple(round(v, 1) if isinstance(v, float) else v for k, v in vars(s).items() if k != 'wall')


def _alpha_regions(ov: Image.Image) -> list[tuple]:
  """The overlay's drawn parts as (y0, y1, x0, x1, rgb, alpha) blocks, so each frame blends only those pixels."""
  import numpy as np
  a = np.asarray(ov)
  alpha = a[:, :, 3]
  rows = np.flatnonzero(alpha.any(axis=1))
  out = []
  if rows.size == 0:
    return out
  breaks = np.flatnonzero(np.diff(rows) > 1)
  for seg in np.split(rows, breaks + 1):
    y0, y1 = int(seg[0]), int(seg[-1]) + 1
    cols = np.flatnonzero(alpha[y0:y1].any(axis=0))
    x0, x1 = int(cols[0]), int(cols[-1]) + 1
    al = alpha[y0:y1, x0:x1, None].astype(np.uint16)
    out.append((y0, y1, x0, x1, a[y0:y1, x0:x1, :3].astype(np.uint16) * al, al))
  return out


def render(parts: list[tuple[Path, Track | None]], out: Path, metric: bool = False) -> bool:
  """qcamera.ts files (with their segment's Track, or None) -> one video with the overlay, as an .mp4 (plays on Google Drive). The picture
  is blended with numpy and only where something is drawn; the header and panel are redrawn only when they change."""
  import numpy as np
  from openpilot.selfdrive.blindspot import small
  av = small._av()
  tmp = out.with_name(out.name + '.part')
  o = av.open(str(tmp), 'w', format='mp4', options={'movflags': '+faststart'})
  stream = None
  canvas = None
  n_out = 0
  cache: dict = {}
  try:
    for ts_path, track in parts:
      track = track or Track(name=ts_path.parent.name)
      with av.open(str(ts_path)) as i:
        vs = i.streams.video[0]
        vs.thread_type = 'AUTO'
        start = track.frame_times[0] if track.frame_times else (track.times[0] if track.times else 0)
        for n, frame in enumerate(i.decode(vs)):
          img = frame.to_ndarray(format='rgb24')
          vh, vw = img.shape[:2]
          if stream is None:
            W, H = (vw + PANEL_W + 1) // 2 * 2, (vh + HEADER_H + 1) // 2 * 2
            stream = o.add_stream('libx264', rate=FPS, options=dict(CODEC_OPTIONS))
            stream.width, stream.height, stream.pix_fmt = W, H, 'yuv420p'
            stream.codec_context.thread_count = 1
            canvas = np.zeros((H, W, 3), np.uint8)
            canvas[:] = BG
          t = track.frame_times[n] if n < len(track.frame_times) else start + int(n * 1e9 / FPS)
          s = track.at(t)
          k = _key(s)
          if cache.get('key') != k:  # redrawn only when what's shown changes (10 times a second at most)
            cache.update(key=k, regions=_alpha_regions(video_overlay((vw, vh), s, metric)))
            canvas[HEADER_H:HEADER_H + vh, vw:vw + PANEL_W] = np.asarray(panel(vh, s))[:, :canvas.shape[1] - vw]
          hk = (int((t - start) / 1e9), int(s.wall) if s.wall else None, track.name, track.model)
          if cache.get('hkey') != hk:
            cache['hkey'] = hk
            canvas[:HEADER_H] = np.asarray(header(canvas.shape[1], s, track.name, (t - start) / 1e9, track.model))
          canvas[HEADER_H:HEADER_H + vh, :vw] = img
          for y0, y1, x0, x1, rgb_a, al in cache['regions']:
            view = canvas[HEADER_H + y0:HEADER_H + y1, x0:x1]
            view[:] = ((view.astype(np.uint16) * (255 - al) + rgb_a) // 255).astype(np.uint8)
          vf = av.VideoFrame.from_ndarray(canvas, format='rgb24')
          vf.pts, vf.time_base = n_out, Fraction(1, FPS)
          n_out += 1
          o.mux(stream.encode(vf))
    if stream is None:
      return False
    o.mux(stream.encode(None))
  finally:
    o.close()
  if stream is None:
    tmp.unlink(missing_ok=True)
    return False
  tmp.replace(out)
  return True
