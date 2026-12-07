"""The comma's own road video (qcamera.ts) with openpilot's data drawn on it, for the dashcam's qcamera uploads
(dashcam.py), laid out like op-replay-clipper's ui-alt: the video on the left with the set speed, the speed, the
Experimental-mode mark, the alert ("Changing Lanes") and openpilot's planned path on the road; a telemetry panel on
the right (steering target, applied, delta and actual, the steering wheel turned to match, hands on the wheel, the
driver's gas and brake, openpilot's throttle and brake, acceleration); the time, the device, car and code
and the segment along the top.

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
PANEL_W = 350  # the telemetry, and the confidence column at its right edge
CONF_W = 52
HEADER_H = 70
BORDER = 9  # the video's frame at the qcamera's own size (526 px wide): ~1.8% of the width, like op-replay-clipper's
BORDER_SHARE = BORDER / 526  # the frame's thickness for any width (border())
VIDEO_SCALE = 1.5  # the Drive videos show the road this much larger than the qcamera (790 x 496), so the picture and
                   # its frame fill ~70% of the width beside the telemetry, as op-replay-clipper's ui-alt does
BORDER_RGB = (172, 182, 184)
# the border's colour by openpilot's state, like the driving screen: green engaged, white-grey while the driver
# overrides (gas or steering), openpilot's dark blue disengaged
BORDER_COLORS = {'engaged': (23, 134, 68), 'override': (215, 218, 220), 'off': (23, 51, 73)}
OVERRIDE_HOLD_NS = int(0.3e9)  # override shown this long after it ends, so a flapping override shows steady (status.py)
DEVICES = {'mici': 'mici (comma 4)', 'tizi': 'tizi (comma 3X)', 'tici': 'tici (comma 3)'}
MS_TO_MPH = 2.23694
HEIGHT_INIT = 1.22  # the camera above the road until calibration says (openpilot's HEIGHT_INIT)
PATH_HALF_W = 0.9  # m, like openpilot's path
PATH_MAX_X = 100.0  # m ahead at most
T_IDXS = [10.0 * (i / 32) ** 2 for i in range(33)]
T_IDXS_MPC = T_IDXS[:17]  # the longitudinal MPC's times (its CONTROL_N), the first 2.5 s  # the model's times (ModelConstants.T_IDXS): the path's polynomial in t
CAMERAS = {'os04c10': (1344, 760, 1141.5)}  # sensor: width, height, focal length of the full road frame
CAMERA_DEFAULT = (1928, 1208, 2648.0)  # ar0231 / ox03c10
QCAM_SIZE = (526, 330)  # loggerd scales the whole road frame to this, whatever its shape
CODEC_OPTIONS = {'preset': 'ultrafast', 'crf': '28', 'maxrate': '550k', 'bufsize': '1100k'}  # ultrafast: the encode is most of the work
ENCODE_THREADS = 2  # the encode is most of the work: two cores (at low priority) about halve the time
WHITE, GREY, BLUE, ORANGE, GREEN, RED = (255, 255, 255), (160, 165, 175), (110, 180, 255), (255, 140, 60), (60, 200, 100), (230, 70, 60)
BG, PANEL_BG = (8, 10, 16), (16, 20, 30)
AMBER, DIM = (255, 176, 70), (70, 78, 96)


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
  mpc_accels: tuple = ()  # the longitudinal MPC's planned acceleration over the next seconds (longitudinalPlan.accels)
  path: tuple = ()  # openpilot's planned path ((x, y, z), ...) in metres, calibrated frame, y right z down (drivingModelData)
  rpy: tuple | None = None  # the camera's calibration (extrinsicsCalibration.rpyCalib)
  height: float = HEIGHT_INIT  # the camera's height above the road (extrinsicsCalibration.height)
  sensor: str = ''  # the road camera's sensor (narrowRoadCameraState.sensor): its focal length and frame size
  blinker_l: bool = False
  blinker_r: bool = False
  accel_out: float | None = None  # what went to the car (carOutput)
  caption: tuple = ()  # the narrator's caption on screen: (title, sub, accent rgb), empty when none (customReservedRawData0)
  stop_sign: bool = False  # the car's sign recognition sees a stop sign (via the narrator's log)
  dm_seen: bool = False  # driver monitoring (driverMonitoringState)
  dm_active: bool = False  # watching the face (not only the hands on the wheel)
  dm_face: bool = False
  dm_distracted: bool = False
  dm_pitch: float = 0.0  # radians, + up
  dm_yaw: float = 0.0  # radians, + left as the UI draws it
  status: str = 'off'  # 'engaged', 'override' (the driver on the gas or steering) or 'off': the border's colour
  wall: float | None = None  # the time of day, if known


@dataclass
class Track:
  """One segment's data: samples by monotonic time, and each video frame's time."""
  times: list[int] = field(default_factory=list)
  samples: list[Sample] = field(default_factory=list)
  frame_times: list[int] = field(default_factory=list)
  name: str = ''
  speech: list = field(default_factory=list)  # the narrator's lines said: (logMonoTime, voice, parts), for the sound track
  gps_offset: float | None = None  # wall - logMonoTime (s) from the GPS fixes logged in this minute: the true time
  info: dict = field(default_factory=dict)  # for the header: device, car, dongle, git remote/branch/commit, steering type

  def at(self, t: int) -> Sample:
    i = bisect.bisect_right(self.times, t) - 1
    return self.samples[max(i, 0)] if self.samples else Sample()


GPS_MIN_MS = 1_600_000_000_000  # a fix's time before 2020 isn't a real time yet


def set_wall(tr: 'Track', offset: float) -> None:
  """Every sample's time of day from this offset (wall - logMonoTime): the GPS's. Without a GPS fix in the video the
  time isn't shown at all (--:--): the comma's own clock can be hours off until GPS sets it."""
  for t, s in zip(tr.times, tr.samples, strict=True):
    s.wall = t / 1e9 + offset


def read_track(msgs, name: str = '') -> Track:
  """Messages of one segment (a LogReader, or anything with which()/logMonoTime) -> Track. A sample is taken every
  carState (10 a second in a qlog) with the latest of everything else."""
  tr = Track(name=name)
  cur = Sample()
  sd_enabled = sd_override = False
  last_override = None
  frames: list[tuple[int, int]] = []
  for m in msgs:
    w = m.which()
    t = m.logMonoTime
    if w == 'carState':
      cs = m.carState
      cur.v_ego, cur.steer_actual, cur.a_ego = cs.vEgo, cs.steeringAngleDeg, cs.aEgo
      cur.v_cruise = getattr(cs, 'vCruise', 0.0) or cs.cruiseState.speed * 3.6
      cur.steering_pressed, cur.gas, cur.brake = cs.steeringPressed, cs.gasPressed, cs.brakePressed
      cur.blinker_l, cur.blinker_r = bool(getattr(cs, 'leftBlinker', False)), bool(getattr(cs, 'rightBlinker', False))
      engaged = sd_enabled or cur.lat_active or cur.long_active  # lateral alone counts (sunnypilot's MADS)
      overriding = sd_override or (engaged and (cur.gas or (cur.lat_active and cur.steering_pressed)))
      if overriding:
        last_override = t
      if overriding or (engaged and last_override is not None and t - last_override < OVERRIDE_HOLD_NS):
        cur.status = 'override'
      else:
        cur.status = 'engaged' if engaged else 'off'
      s = Sample(**vars(cur))
      tr.times.append(t)
      tr.samples.append(s)
    elif w == 'carControl':
      cc = m.carControl
      cur.accel_cmd, cur.lat_active, cur.long_active = cc.actuators.accel, cc.latActive, cc.longActive
      cur.torque = cc.actuators.torque
    elif w == 'carOutput':
      ao = m.carOutput.actuatorsOutput
      cur.steer_applied = ao.steeringAngleDeg if ao.steeringAngleDeg else None
      cur.accel_out = ao.accel
    elif w == 'customReservedRawData0':
      try:
        import json
        c = json.loads(bytes(m.customReservedRawData0))
        if 'say' in c:  # a line the narrator said
          say = c['say']
          tr.speech.append((t, str(say['voice']), [str(x) for x in say['parts']]))
        else:
          cur.caption = (c['title'], c.get('sub', ''), tuple(c.get('accent', WHITE))) if c.get('title') else ()
          cur.stop_sign = bool(c.get('stop_sign'))
      except (ValueError, KeyError, TypeError):
        pass
    elif w == 'driverMonitoringState':
      try:
        dm = m.driverMonitoringState
        vp = dm.visionPolicyState
        cur.dm_seen, cur.dm_active = True, str(dm.activePolicy) == 'vision'
        cur.dm_face, cur.dm_distracted = vp.faceDetected, vp.isDistracted
        cur.dm_pitch, cur.dm_yaw = vp.pose.pitch, vp.pose.yaw * (1 if dm.isRHD else -1)  # as the driving screen draws it
      except (AttributeError, ValueError):
        pass
    elif w == 'carParams':
      cp = m.carParams
      tr.info['car'] = str(getattr(cp, 'carFingerprint', ''))
      tr.info['steer'] = str(getattr(cp, 'steerControlType', '')).upper()
    elif w == 'controlsState':
      lat = m.controlsState.lateralControlState
      st = getattr(lat, lat.which(), None)
      cur.steer_target = getattr(st, 'steeringAngleDesiredDeg', None) if st is not None else None
    elif w == 'longitudinalPlan':
      cur.a_target = m.longitudinalPlan.aTarget
      cur.mpc_accels = tuple(round(a, 2) for a in m.longitudinalPlan.accels)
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
      init = m.initData
      tr.info.update(device=str(init.deviceType), dongle=init.dongleId, remote=init.gitRemote, branch=init.gitBranch,
                     commit=init.gitCommit, commit_date=init.gitCommitDate, dirty=init.dirty)
    elif w == 'selfdriveState':
      sd = m.selfdriveState
      cur.alert, cur.experimental = sd.alertText1, sd.experimentalMode
      sd_enabled = bool(getattr(sd, 'enabled', False))
      sd_override = str(getattr(sd, 'state', '')) in ('overriding', 'preEnabled')
    elif w in ('gpsLocation', 'gpsLocationExternal') and tr.gps_offset is None:
      g = getattr(m, w)
      try:
        if g.hasFix and g.unixTimestampMillis >= GPS_MIN_MS:
          tr.gps_offset = g.unixTimestampMillis / 1000.0 - t / 1e9
      except (AttributeError, ValueError):
        pass
    elif w in ('qNarrowRoadEncodeIdx', 'qRoadEncodeIdx'):
      e = getattr(m, w)
      frames.append((e.frameId, e.timestampEof or t))
  tr.frame_times = [ts for _, ts in sorted(frames)]
  if tr.gps_offset is not None:
    set_wall(tr, tr.gps_offset)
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


BRAKE_HUES = ((0.0, 120.0), (-0.5, 60.0), (-1.0, 30.0), (-2.0, 0.0))  # m/s^2 -> hue: green, yellow, orange, red


def path_color(accel: float) -> tuple[int, int, int]:
  """The path's colour for a planned acceleration, like openpilot's Experimental-mode path: green speeding up or
  holding speed, yellow then orange slowing gently (a curve, slower traffic), red braking hard or stopping."""
  import colorsys
  if accel >= BRAKE_HUES[0][0]:
    hue = BRAKE_HUES[0][1]
  elif accel <= BRAKE_HUES[-1][0]:
    hue = BRAKE_HUES[-1][1]
  else:
    for (a0, h0), (a1, h1) in zip(BRAKE_HUES, BRAKE_HUES[1:], strict=False):
      if a1 <= accel <= a0:
        hue = h0 + (h1 - h0) * (accel - a0) / (a1 - a0)
        break
  return tuple(int(c * 255) for c in colorsys.hls_to_rgb(hue / 360, 0.5, 0.9))


def draw_path(d: ImageDraw.ImageDraw, size: tuple[int, int], s: Sample) -> None:
  """openpilot's planned path on the road, like its driving screen, fading with distance. Coloured along its length by
  the longitudinal MPC's planned acceleration at each point: green speeding up or holding speed, yellow / orange
  slowing gently, red braking hard. Without a plan: green while openpilot steers, grey otherwise."""
  idx = [i for i, p in enumerate(s.path) if 0.0 <= p[0] <= PATH_MAX_X]
  if len(idx) < 2:
    return
  pts = [s.path[i] for i in idx]
  z_off = s.height  # the path is drawn on the road, the camera's height below it (z is down)
  left = project(s, [(x, y - PATH_HALF_W, z + z_off) for x, y, z in pts], size)
  right = project(s, [(x, y + PATH_HALF_W, z + z_off) for x, y, z in pts], size)
  plan = s.mpc_accels[:len(T_IDXS_MPC)]
  flat = GREEN if s.lat_active else (200, 200, 200)
  n = len(pts)
  for j in range(n - 1):
    quad = (left[j], left[j + 1], right[j + 1], right[j])
    if any(q is None for q in quad):
      continue
    if plan:
      t = T_IDXS[idx[j]]
      ts = T_IDXS_MPC[:len(plan)]
      k = bisect.bisect_right(ts, t) - 1
      if k >= len(plan) - 1:
        a = plan[-1]
      else:
        a = plan[k] + (plan[k + 1] - plan[k]) * (t - ts[k]) / (ts[k + 1] - ts[k])
      rgb = path_color(a)
    else:
      rgb = flat
    alpha = int(140 * (1 - j / (n - 1)) + 25)
    d.polygon(quad, fill=(*rgb, alpha))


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
  m0 = border(w) + int(h * 0.03)
  d.rounded_rectangle((m0, m0, m0 + bw, m0 + bh), radius=10, fill=(20, 20, 24, 200), outline=(200, 200, 200, 140), width=2)
  _text_c(d, (m0 + bw / 2, m0 + 4), 'MAX', font(int(bh * 0.22), 'SemiBold'), GREY)
  set_ok = 0 < s.v_cruise < 250
  set_v = (s.v_cruise if metric else s.v_cruise / 1.609344) if set_ok else None
  _text_c(d, (m0 + bw / 2, m0 + 4 + bh * 0.3), f"{set_v:.0f}" if set_v is not None else '–', font(int(bh * 0.45)), WHITE)
  # the speed on top (the narrator's caption is at the bottom, with the alert)
  top = border(w) + int(h * 0.02)
  _text_c(d, (w / 2, top), f"{max(0.0, s.v_ego) * k:.0f}", font(int(h * 0.24)), WHITE)
  _text_c(d, (w / 2, top + h * 0.27), 'km/h' if metric else 'mph', font(int(h * 0.07), 'Medium'), (220, 220, 220))
  # the driving mode at the top right, as on the driving screen: openpilot's atom in Experimental mode, the steering
  # wheel on a dark disc in Chill mode
  r = int(h * 0.105)
  mark = experimental_mark(r) if s.experimental else chill_mark(r)
  o.alpha_composite(mark, (w - m0 - 2 * r, m0))
  if s.stop_sign:  # the car sees a stop sign: a sign pops up under the Experimental mark
    r = int(h * 0.09)
    draw_stop_sign(d, (w - m0 - int(h * 0.105), m0 + int(h * 0.21) + 10 + r), r)
  if s.dm_seen:
    draw_driver(d, (m0 + int(h * 0.1), h - m0 - int(h * 0.1)), int(h * 0.1), s)
  # alert
  if s.alert:
    f = font(int(h * 0.09))
    tw = d.textlength(s.alert, font=f)
    ah = int(h * 0.17)
    x0, x1 = max(8, w / 2 - tw / 2 - 30), min(w - 8, w / 2 + tw / 2 + 30)
    yb = h - border(w) - int(h * 0.03)
    d.rounded_rectangle((x0, yb - ah, x1, yb), radius=10, fill=(24, 24, 26, 225))
    _text_c(d, (w / 2, yb - ah + (ah - f.size) / 2 - 2), s.alert, f, WHITE)
  # the narrator's caption at the bottom, just above the alert when there is one; kept clear of the driver icon
  if s.caption:
    yb = h - border(w) - int(h * 0.03) - (int(h * 0.17) + int(h * 0.02) if s.alert else 0)
    draw_caption(d, w, h, yb, *s.caption, max_w=w - 2 * (m0 + int(h * 0.2) + int(h * 0.03)))
  return o


def draw_caption(d: ImageDraw.ImageDraw, w: int, h: int, yb: int, title: str, sub: str, accent, max_w: float = 0) -> int:
  """The narrator's caption, like the driving screen's: a dark rounded box with an accent outline, the title in
  white, a dot, the rest in the accent colour. Big (scaled to the picture's height), shrinking only to fit max_w;
  its bottom at yb. Returns the box's top."""
  sep = '  ·  '
  accent = tuple(int(c) for c in accent)[:3] or WHITE
  max_w = max_w or w * 0.8
  size, smallest = max(9, int(h * 0.075)), max(9, int(h * 0.04))
  while True:
    pad = max(12, int(size * 0.8))
    ft, fs = font(size), font(size, 'SemiBold')
    tw, sw, ew = d.textlength(title, font=ft), d.textlength(sep, font=fs), d.textlength(sub, font=fs) if sub else 0
    total = tw + (sw + ew if sub else 0)
    if total + 2 * pad <= max_w or size <= smallest:
      break
    size -= 1
  bh = int(size * 1.6)
  y = yb - bh
  x0 = w / 2 - total / 2 - pad
  d.rounded_rectangle((x0, y, x0 + total + 2 * pad, yb), radius=bh // 2, fill=(0, 0, 0, 205), outline=(*accent, 230),
                      width=max(2, size // 10))
  x, ty = x0 + pad, y + (bh - size) / 2 - size * 0.1
  d.text((x, ty), title, font=ft, fill=(*WHITE, 255))
  if sub:
    d.text((x + tw, ty), sep, font=fs, fill=(160, 165, 170, 255))
    d.text((x + tw + sw, ty), sub, font=fs, fill=(*accent, 255))
  return y


def draw_stop_sign(d: ImageDraw.ImageDraw, c: tuple[int, int], r: int) -> None:
  """A stop sign: a red octagon with a white rim and STOP."""
  cx, cy = c
  pts = [(cx + r * math.cos(math.radians(22.5 + 45 * i)), cy + r * math.sin(math.radians(22.5 + 45 * i))) for i in range(8)]
  d.polygon(pts, fill=(*WHITE, 255))
  ri = r * 0.86
  d.polygon([(cx + ri * math.cos(math.radians(22.5 + 45 * i)), cy + ri * math.sin(math.radians(22.5 + 45 * i))) for i in range(8)],
            fill=(200, 16, 30, 255))
  _text_c(d, (cx, cy - r * 0.32), 'STOP', font(max(8, int(r * 0.55))), (*WHITE, 255))


DM_ICONS = FONTS.parent / 'icons_mici' / 'onroad' / 'driver_monitoring'  # the driving screen's own (driver_state.py)
CONE_GREEN, CONE_ORANGE = (0, 255, 64), (255, 115, 0)  # driver_state.py's cone colours


@lru_cache(maxsize=8)
def _dm_png(name: str, size: int) -> Image.Image | None:
  try:
    return Image.open(DM_ICONS / f'{name}.png').convert('RGBA').resize((size, size), Image.LANCZOS)
  except Exception:  # not there (a PC checkout without the LFS files): the drawn face instead
    return None


def _tint(im: Image.Image, rgb: tuple[int, int, int], alpha: float) -> Image.Image:
  """The white icon in this colour, at this opacity (like raylib's tint)."""
  r, g, b, a = im.split()
  k = [c / 255 for c in rgb]
  r, g, b = (ch.point(lambda v, f=f: int(v * f)) for ch, f in zip((r, g, b), k, strict=True))
  return Image.merge('RGBA', (r, g, b, a.point(lambda v: int(v * alpha))))


def dm_icon(r: int, s: Sample) -> Image.Image | None:
  """openpilot's own driver-monitoring icon, as the driving screen draws it (driver_state.py): its dark disc, the
  person, and the cone pointing where the driver looks: green when attentive, orange when distracted (the person
  turns orange too). Faded, without the cone, when it's only watching the hands. None without the icon files."""
  size = 2 * r
  person_size = round(52 / 60 * size)
  bg, person, cone = _dm_png('dm_background', size), _dm_png('dm_person', person_size), _dm_png('dm_cone', person_size)
  if bg is None or person is None or cone is None:
    return None
  active = s.dm_active and s.dm_face
  fade = 1.0 if s.dm_active else 0.35
  im = Image.new('RGBA', (size, size), (0, 0, 0, 0))
  im.alpha_composite(_tint(bg, (255, 255, 255), fade))
  off = (size - person_size) // 2
  im.alpha_composite(_tint(person, CONE_ORANGE if s.dm_distracted else (255, 255, 255), 0.9 * fade), (off, off))
  if active:
    rotation = math.degrees(math.atan2(s.dm_pitch * 2, s.dm_yaw))  # as driver_state.py, which turns it by rotation - 90
    c = _tint(cone, CONE_ORANGE if s.dm_distracted else CONE_GREEN, fade)
    c = c.rotate(-(rotation - 90), resample=Image.BICUBIC, center=(person_size / 2, person_size / 2))  # PIL turns the other way
    im.alpha_composite(c, (off, off))
  return im


def draw_driver(d: ImageDraw.ImageDraw, c: tuple[int, int], r: int, s: Sample) -> None:
  """Driver monitoring, like the driving screen's corner: openpilot's own icon (dm_icon), or, without its files, a
  face that turns with the driver's head, with a cross where they look. Green when watched and attentive, orange
  when distracted, grey when not watching the face."""
  cx, cy = c
  icon = dm_icon(r, s)
  if icon is not None:
    d._image.alpha_composite(icon, (int(cx - r), int(cy - r)))  # the overlay image the ImageDraw draws on
    return
  d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(20, 20, 24, 200))
  col = (GREEN if not s.dm_distracted else ORANGE) if (s.dm_active and s.dm_face) else (150, 150, 150)
  k = r * 0.9
  dx = max(-0.3, min(0.3, s.dm_yaw)) * k
  dy = -max(-0.3, min(0.3, s.dm_pitch)) * k
  fw, fh = r * 0.46, r * 0.6
  d.ellipse((cx - fw + dx * 0.4, cy - fh + dy * 0.4, cx + fw + dx * 0.4, cy + fh + dy * 0.4), outline=(*WHITE, 230), width=2)
  d.line((cx + dx, cy - fh * 0.8 + dy, cx + dx, cy + fh * 0.8 + dy), fill=(*col, 255), width=3)
  d.line((cx - fw * 0.9 + dx, cy + dy, cx + fw * 0.9 + dx, cy + dy), fill=(*col, 255), width=3)


def panel(height: int, s: Sample, steer_type: str = '') -> Image.Image:
  """The telemetry panel on the right, and the confidence column at its right edge."""
  p = Image.new('RGB', (PANEL_W, height), PANEL_BG)
  d = ImageDraw.Draw(p)
  small, val = font(11, 'SemiBold'), font(15, 'Bold')
  cw = PANEL_W - CONF_W  # the telemetry's width
  d.text((14, 8), 'TELEMETRY', font=font(12, 'SemiBold'), fill=GREY)
  if steer_type:
    f = font(9, 'Bold')
    d.text((cw - 14 - d.textlength(steer_type, font=f), 10), steer_type, font=f, fill=BLUE)
  # the steering wheel, turned like the real one; dots on the rim: target (blue), applied (orange), actual (white)
  r = min(34, height // 9)
  cx, cy = cw // 2, 30 + r
  d.ellipse((cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6), outline=(52, 60, 76), width=2)
  wheel = steering_wheel(r, round(s.steer_actual * 2) / 2)
  p.paste(wheel, (cx - r, cy - r), wheel)
  for ang, col, out in ((s.steer_target, BLUE, 15), (s.steer_applied, ORANGE, 9), (s.steer_actual, WHITE, 3)):
    if ang is None:
      continue
    a = math.radians(90 + ang)  # openpilot's angle: + is left, counter-clockwise
    x, y = cx + math.cos(a) * (r + out), cy - math.sin(a) * (r + out)
    d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=col)
  fa = font(24, 'Medium')  # the turn signals, either side
  _text_c(d, (cx - r - 30, cy - 15), '<', fa, GREEN if s.blinker_l else DIM)
  _text_c(d, (cx + r + 30, cy - 15), '>', fa, GREEN if s.blinker_r else DIM)
  y = cy + r + 10
  applied = _deg(s.steer_applied) if s.steer_applied is not None else ('--' if s.torque is None else f"{s.torque * 100:+.0f}% torque")
  delta = None if s.steer_target is None else s.steer_target - s.steer_actual
  rows = [('TARGET', _deg(s.steer_target), BLUE), ('APPLIED', applied, ORANGE), ('DELTA', _deg(delta), BLUE),
          ('ACTUAL', _deg(s.steer_actual), WHITE), ('HANDS', 'ON WHEEL' if s.steering_pressed else 'OFF', WHITE)]
  for label, v, col in rows:
    d.text((14, y + 2), label, font=small, fill=GREY)
    d.text((104, y), v, font=val, fill=col)
    y += 19
  y += 4
  x2 = 140
  d.text((14, y), 'DRIVER', font=small, fill=GREY)
  d.text((x2, y), 'OPENPILOT', font=small, fill=GREY)
  y += 16
  thr = max(0.0, min(1.0, s.accel_cmd / 2.0)) if s.long_active else 0.0
  brk = max(0.0, min(1.0, -s.accel_cmd / 3.5)) if s.long_active else 0.0
  for label, on, op_label, frac, col in (('GAS', s.gas, 'THROTTLE', thr, GREEN), ('BRAKE', s.brake, 'BRAKE', brk, AMBER)):
    d.text((14, y), label, font=small, fill=GREY)
    d.text((14, y + 13), 'ON' if on else 'OFF', font=small, fill=WHITE if on else GREY)
    d.text((x2, y), op_label, font=small, fill=GREY)
    pct = f"{frac * 100:.0f}%"
    d.text((cw - 12 - d.textlength(pct, font=small), y), pct, font=small, fill=WHITE)
    d.rectangle((x2, y + 15, cw - 12, y + 21), fill=(45, 50, 62))
    d.rectangle((x2, y + 15, x2 + (cw - 12 - x2) * frac, y + 21), fill=col)
    y += 30
  fv = font(14, 'Bold')
  for i, (label, v) in enumerate((('A EGO', s.a_ego), ('A TARGET', s.a_target), ('CMD', s.accel_cmd), ('OUT', s.accel_out))):
    x = 14 + i * 70
    d.text((x, y), label, font=small, fill=GREY)
    d.text((x, y + 13), '--' if v is None else f"{v:+.2f}", font=fv, fill=WHITE)
  confidence_column(p, cw, height, s)
  return p


def confidence_column(p: Image.Image, x0: int, height: int, s: Sample) -> None:
  """The driving screen's confidence ball at the panel's right edge. The model's own confidence isn't in the small
  log, so the ball shows openpilot's state: up and green while it drives, white when you override it (steering, gas),
  down and grey when it's off."""
  d = ImageDraw.Draw(p)
  f = font(7, 'SemiBold')
  _text_c(d, (x0 + CONF_W / 2 - 2, 8), 'CONFIDENCE', f, GREY)
  cx, top, bot = x0 + CONF_W // 2, 24, height - 16
  d.line((cx, top, cx, bot), fill=(40, 46, 60), width=3)
  engaged = s.lat_active or s.long_active
  override = engaged and (s.steering_pressed or s.gas)
  level = 1.0 if engaged else 0.0
  hi, lo = ((255, 255, 255), (82, 82, 82)) if override else (((0, 255, 204), (0, 255, 38)) if engaged else ((102, 102, 102), (26, 26, 26)))
  r = 9
  y = bot - r - (bot - top - 2 * r) * level
  ball = Image.new('L', (2 * r, 2 * r), 0)
  ImageDraw.Draw(ball).ellipse((0, 0, 2 * r - 1, 2 * r - 1), fill=255)
  grad = Image.new('RGB', (2 * r, 2 * r))
  gd = ImageDraw.Draw(grad)
  for yy in range(2 * r):
    t = yy / (2 * r - 1)
    gd.line((0, yy, 2 * r, yy), fill=tuple(int(hi[j] * (1 - t) + lo[j] * t) for j in range(3)))
  p.paste(grad, (int(cx - r), int(y - r)), ball)


CHILL_ICONS = (FONTS.parent / 'icons' / 'chffr_wheel.png', FONTS.parent / 'icons_mici' / 'wheel.png')  # openpilot's own


@lru_cache(maxsize=4)
def chill_mark(r: int) -> Image.Image:
  """Chill mode's mark: openpilot's own steering-wheel icon (chffr_wheel.png, as op-replay-clipper's ui-alt shows it,
  else the comma four's wheel.png), white on a dark disc; without the files (a PC checkout without LFS) a drawn wheel."""
  im = Image.new('RGBA', (2 * r, 2 * r), (0, 0, 0, 0))
  ImageDraw.Draw(im).ellipse((0, 0, 2 * r - 1, 2 * r - 1), fill=(14, 14, 16, 235))
  wr = int(r * 0.72)
  wheel = None
  for p in CHILL_ICONS:
    try:
      icon = Image.open(p).convert('RGBA').resize((2 * wr, 2 * wr), Image.LANCZOS)
      wheel = _tint(icon, (255, 255, 255), 1.0)
      break
    except Exception:
      continue
  if wheel is None:
    wheel = steering_wheel(wr, 0.0)
  im.alpha_composite(wheel, (r - wr, r - wr))
  return im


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


def header(width: int, s: Sample, name: str, t_in: float, info: dict | None = None) -> Image.Image:
  """Along the top, like op-replay-clipper's ui-alt: the time and how far into the segment on the left; on the right
  the device and car, the dongle and route, the segment's start and the code's commit date, the code (remote, branch,
  commit, clean or not)."""
  info = info or {}
  hd = Image.new('RGB', (width, HEADER_H), BG)
  d = ImageDraw.Draw(hd)
  d.text((12, 6), 'QCAMERA', font=font(11, 'SemiBold'), fill=BLUE)
  clock = time.strftime('%H:%M', time.localtime(s.wall)) if s.wall else '--:--'
  d.text((12, 22), f"{clock} • {t_in:.0f}s", font=font(22), fill=WHITE)
  route, _, seg = name.rpartition('--')
  device = DEVICES.get(info.get('device', ''), info.get('device', ''))
  start = s.wall - t_in if s.wall else None
  when = time.strftime('%b %d %Y %H:%M UTC', time.gmtime(start)) if start else ''
  commit_date = info.get('commit_date', '')
  import re
  m = re.search(r'\d{4}-\d{2}-\d{2}', commit_date)  # git's "'1796518261 2026-12-05 16:51:01 -0800'": the date in it
  commit_date = time.strftime('%b %d %Y', time.strptime(m.group(0), '%Y-%m-%d')) if m else ''
  lines = [
    (' • '.join(x for x in (device, info.get('car', '')) if x), font(13), WHITE),
    ('|'.join(x for x in (info.get('dongle', ''), route or name) if x), font(11), WHITE),
    (' • '.join(x for x in (f"segment {seg}" if seg else '', when, f"commit {commit_date}" if commit_date else '') if x),
     font(10, 'Medium'), WHITE),
    (' • '.join(x for x in (info.get('remote', ''), info.get('branch', ''), info.get('commit', '')[:8],
                             ('dirty' if info.get('dirty') else 'clean') if info.get('commit') else '') if x), font(10, 'Medium'), WHITE),
  ]
  y = 3
  for text, f, col in lines:
    if text:
      d.text((width - 10 - d.textlength(text, font=f), y), text, font=f, fill=col)
    y += f.size + 1
  return hd


def scaled(im: Image.Image, size: tuple[int, int]) -> Image.Image:
  """The panel or header drawn at the qcamera's size, brought up to the larger video's (VIDEO_SCALE)."""
  return im if im.size == size else im.resize(size, Image.LANCZOS)


def border(w: int) -> int:
  """The frame's thickness for a picture w px wide."""
  return max(BORDER, int(round(w * BORDER_SHARE)))


@lru_cache(maxsize=8)
def video_frame(w: int, h: int, rgb: tuple = BORDER_RGB) -> tuple:
  """The video's frame, like the driving screen's: a border with rounded corners (rgb: BORDER_COLORS by openpilot's
  state), the dark background outside them. As (rows, columns, colours) of the pixels it covers, set over each frame."""
  import numpy as np
  im = Image.new('RGBA', (w, h), (*BG, 255))
  d = ImageDraw.Draw(im)
  b, radius = border(w), int(round(w * 0.05))  # rounded corners like op-replay-clipper's
  d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=(0, 0, 0, 0))
  # from the very edge: drawn inset, a few pixels of picture showed outside the border (comma connect)
  d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, outline=(*rgb, 255), width=b)
  a = np.asarray(im)
  ys, xs = np.nonzero(a[:, :, 3] >= 128)
  return ys, xs, a[ys, xs, :3]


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
    for cseg in np.split(cols, np.flatnonzero(np.diff(cols) > 8) + 1):  # side by side parts (the driver icon, the path) apart
      x0, x1 = int(cseg[0]), int(cseg[-1]) + 1
      al = alpha[y0:y1, x0:x1, None].astype(np.uint16)
      out.append((y0, y1, x0, x1, a[y0:y1, x0:x1, :3].astype(np.uint16) * al, al))
  return out


def _frames(i, vs, timing: dict, ts_path: Path):
  """A minute's frames; a damaged stretch ends it there (what came before is kept), not the whole video."""
  try:
    yield from i.decode(vs)
  except Exception as e:
    timing.setdefault('skipped', []).append(f"{ts_path.parent.name} (part): {e}")


AUDIO_RATE = 24000  # Hz, mono: the narrator's voice


def speech_track(lines: list[tuple[float, str, list[str]]], seconds: float, rate: int = AUDIO_RATE, player=None):
  """The narrator's lines (at seconds into the video, voice, parts) as one float32 sound track, built from the same
  clips soundd plays (audio_routing.NarrationPlayer); like soundd, a new line cuts off the one still playing. None
  when there's nothing to play (or the clips can't be read)."""
  import numpy as np
  if not lines or seconds <= 0:
    return None
  if player is None:
    from openpilot.selfdrive.ui.audio_routing import NarrationPlayer
    player = NarrationPlayer(rate)
  out = np.zeros(int(seconds * rate), np.float32)
  lines = sorted(lines, key=lambda x: x[0])
  any_said = False
  for i, (at, voice, parts) in enumerate(lines):
    try:
      buf = player.build(voice, parts)
    except (OSError, ValueError, EOFError):
      continue  # a missing clip: this line is left out, as soundd would
    a = int(at * rate)
    end = len(out) if i + 1 == len(lines) else min(len(out), int(lines[i + 1][0] * rate))
    n = max(0, min(len(buf), end - a))
    if a < 0 or n == 0:
      continue
    out[a:a + n] = buf[:n]
    any_said = True
  return out if any_said else None


def _mux_audio(o, astream, track, av) -> None:
  import numpy as np
  pcm = (np.clip(track, -1.0, 1.0) * 32767).astype(np.int16)
  step = 1024
  for i in range(0, len(pcm), step):
    af = av.AudioFrame.from_ndarray(pcm[None, i:i + step], format='s16', layout='mono')
    af.sample_rate, af.pts, af.time_base = AUDIO_RATE, i, Fraction(1, AUDIO_RATE)
    o.mux(astream.encode(af))
  o.mux(astream.encode(None))


def render(parts: list[tuple[Path, Track | None]], out: Path, metric: bool = False, timing: dict | None = None) -> bool:
  """qcamera.ts files (with their segment's Track, or None) -> one video with the overlay, as an .mp4 (plays on Google Drive). The picture
  is blended with numpy and only where something is drawn; the header and panel are redrawn only when they change."""
  import numpy as np
  from openpilot.selfdrive.dashcam import small
  av = small._av()
  timing = {} if timing is None else timing  # seconds drawing and encoding, for the log
  tmp = out.with_name(out.name + '.part')
  o = av.open(str(tmp), 'w', format='mp4', options={'movflags': '+faststart'})
  # the narrator's voice: its own sound track, if it said anything in these minutes (the stream must exist up front);
  # with the cabin's sound under it for the minutes the assistant was told to record (selfdrive/voice/cabin.py)
  said = any(tr is not None and tr.speech for _, tr in parts)
  try:
    from openpilot.selfdrive.voice import cabin as voice_cabin
    with_cabin = voice_cabin.has_cabin([(0, tr.frame_times, None) for _, tr in parts if tr is not None])
  except Exception:
    voice_cabin, with_cabin = None, False
  said = said or with_cabin
  cabin_parts: list = []
  # the time of day from GPS: a minute without a fix of its own takes one from its route's other minutes (same boot,
  # same monotonic clock), so the clock is right from the first frame, before the comma's own clock was set
  route_gps = {tr.name.rpartition('--')[0]: tr.gps_offset for _, tr in parts if tr is not None and tr.gps_offset is not None}
  for _, tr in parts:
    if tr is not None and tr.gps_offset is None and (off := route_gps.get(tr.name.rpartition('--')[0])) is not None:
      tr.gps_offset = off
      set_wall(tr, off)
  # when it was filmed, in the file ("Media created" in Explorer, the date editors read): the first minute's GPS time
  first = next((tr for _, tr in parts if tr is not None and tr.gps_offset is not None and tr.frame_times), None)
  if first is not None:
    o.metadata['creation_time'] = time.strftime('%Y-%m-%dT%H:%M:%S.000000Z',
                                                time.gmtime(first.frame_times[0] / 1e9 + first.gps_offset))
  astream = o.add_stream('aac', rate=AUDIO_RATE, layout='mono') if said else None
  lines: list[tuple[float, str, list[str]]] = []
  stream = None
  canvas = None
  n_out = 0
  cache: dict = {}
  timing['draw'] = timing['encode'] = 0.0
  try:
    for ts_path, track in parts:
      track = track or Track(name=ts_path.parent.name)
      base = n_out  # this part's first frame in the video
      try:
        i = av.open(str(ts_path))
      except Exception as e:  # a minute cut off when the power went (no header): left out, not the whole video
        timing.setdefault('skipped', []).append(f"{ts_path.parent.name}: {e}")
        continue
      with i:
        vs = i.streams.video[0]
        vs.thread_type = 'AUTO'
        start = track.frame_times[0] if track.frame_times else (track.times[0] if track.times else 0)
        if with_cabin:
          cabin_parts.append((base, track.frame_times, track.gps_offset))
        for at, voice, said_parts in track.speech:  # log time -> the video's time, by the frame shown then
          k = bisect.bisect_left(track.frame_times, at) if track.frame_times else int((at - start) * FPS / 1e9)
          lines.append(((base + k) / FPS, voice, said_parts))
        for n, frame in enumerate(_frames(i, vs, timing, ts_path)):
          sw, sh = int(frame.width * VIDEO_SCALE) // 2 * 2, int(frame.height * VIDEO_SCALE) // 2 * 2
          img = (frame.reformat(width=sw, height=sh, format='rgb24', interpolation='BICUBIC').to_ndarray()
                 if (sw, sh) != (frame.width, frame.height) else frame.to_ndarray(format='rgb24'))
          vh, vw = img.shape[:2]
          if stream is None:
            pw, hh = int(PANEL_W * VIDEO_SCALE) // 2 * 2, int(HEADER_H * VIDEO_SCALE) // 2 * 2  # all of it larger
            W, H = vw + pw, vh + hh
            stream = o.add_stream('libx264', rate=FPS, options=dict(CODEC_OPTIONS))
            stream.width, stream.height, stream.pix_fmt = W, H, 'yuv420p'
            stream.codec_context.thread_count = ENCODE_THREADS
            canvas = np.zeros((H, W, 3), np.uint8)
            canvas[:] = BG
          t0 = time.monotonic()
          t = track.frame_times[n] if n < len(track.frame_times) else start + int(n * 1e9 / FPS)
          s = track.at(t)
          k = _key(s)
          if cache.get('key') != k:  # redrawn only when what's shown changes (10 times a second at most)
            cache.update(key=k, regions=_alpha_regions(video_overlay((vw, vh), s, metric)))
            canvas[hh:hh + vh, vw:vw + pw] = np.asarray(scaled(panel(int(vh / VIDEO_SCALE), s, track.info.get('steer', '')), (pw, vh)))
          hk = (int((t - start) / 1e9), int(s.wall / 60) if s.wall else None, track.name)
          if cache.get('hkey') != hk:
            cache['hkey'] = hk
            canvas[:hh] = np.asarray(scaled(header(int(W / VIDEO_SCALE), s, track.name, (t - start) / 1e9, track.info), (W, hh)))
          canvas[hh:hh + vh, :vw] = img
          fy, fx, fc = video_frame(vw, vh, BORDER_COLORS.get(s.status, BORDER_RGB))
          canvas[hh + fy, fx] = fc
          for y0, y1, x0, x1, rgb_a, al in cache['regions']:
            view = canvas[hh + y0:hh + y1, x0:x1]
            view[:] = ((view.astype(np.uint16) * (255 - al) + rgb_a) // 255).astype(np.uint8)
          t1 = time.monotonic()
          vf = av.VideoFrame.from_ndarray(canvas, format='rgb24')
          vf.pts, vf.time_base = n_out, Fraction(1, FPS)
          n_out += 1
          o.mux(stream.encode(vf))
          timing['draw'] += t1 - t0
          timing['encode'] += time.monotonic() - t1
    if stream is None:
      return False
    o.mux(stream.encode(None))
    if astream is not None:
      track_audio = speech_track(lines, n_out / FPS)
      if track_audio is None:
        import numpy as np
        track_audio = np.zeros(int(n_out / FPS * AUDIO_RATE), np.float32)  # the stream is there: silence
      if with_cabin and voice_cabin is not None:
        try:
          cab = voice_cabin.cabin_track(cabin_parts, n_out / FPS, AUDIO_RATE)
          if cab is not None:
            n = min(len(cab), len(track_audio))
            track_audio[:n] = np.clip(track_audio[:n] + cab[:n] * 0.8, -1.0, 1.0)  # the cabin under the narrator
        except Exception as e:
          timing.setdefault('skipped', []).append(f"cabin audio: {e}")
      _mux_audio(o, astream, track_audio, av)
  finally:
    o.close()
  if stream is None:
    tmp.unlink(missing_ok=True)
    return False
  tmp.replace(out)
  return True


# ---------------------------------------------------------------- comma connect: the qcamera.ts itself, overlaid

CONNECT_SS = 2  # the drawing is made this many times larger and scaled down: smooth text, lines and path
CONNECT_CODEC = {'preset': 'medium', 'crf': '18', 'g': '40', 'bf': '0', 'profile': 'high'}  # as good as the small video allows


def connect_overlay(size: tuple[int, int], s: Sample, metric: bool = False) -> Image.Image:
  """What's drawn on the road for comma connect: the set speed, the speed, openpilot's path, the alert, the
  Experimental mark and the driver-monitoring icon (video_overlay, no side panel), drawn CONNECT_SS times larger and
  scaled down to the video's size."""
  w, h = size
  big = video_overlay((w * CONNECT_SS, h * CONNECT_SS), s, metric)
  return big.resize(size, Image.LANCZOS)


def render_connect(ts_path: Path, track: 'Track | None', out: Path, metric: bool = False) -> bool:
  """qcamera.ts -> the same video with the overlay and the state-coloured border drawn on, as an MPEG-TS of the same size and frame times (and the
  sound, as it was), for comma connect to play in its place (connect_overlay.py). False if nothing could be read."""
  import numpy as np
  from openpilot.selfdrive.dashcam import small
  av = small._av()
  track = track or Track(name=ts_path.parent.name)
  start = track.frame_times[0] if track.frame_times else (track.times[0] if track.times else 0)
  cache: dict = {}
  n = 0
  with av.open(str(ts_path)) as i:
    if not i.streams.video:
      return False
    vs = i.streams.video[0]
    vs.thread_type = 'AUTO'
    ia = i.streams.audio[0] if i.streams.audio else None
    o = av.open(str(out), 'w', format='mpegts')
    try:
      ov = o.add_stream('libx264', rate=FPS, options=dict(CONNECT_CODEC))
      ov.width, ov.height, ov.pix_fmt = vs.codec_context.width, vs.codec_context.height, 'yuv420p'
      ov.codec_context.time_base = vs.time_base or Fraction(1, 90000)  # the frames keep their own times
      ov.codec_context.thread_count = ENCODE_THREADS
      oa = None
      if ia is not None:  # the sound goes over as it is
        oa = o.add_stream_from_template(ia) if hasattr(o, 'add_stream_from_template') else o.add_stream(template=ia)
      streams = [vs] + ([ia] if ia is not None else [])
      last_pts = None
      for pkt in i.demux(*streams):
        if pkt.stream.type == 'audio':
          if pkt.dts is None or oa is None:
            continue
          pkt.stream = oa
          o.mux(pkt)
          continue
        try:
          frames = pkt.decode()
        except Exception:
          continue  # a damaged frame: skipped, not the minute
        for frame in frames:
          img = frame.to_ndarray(format='rgb24')
          vh, vw = img.shape[:2]
          t = track.frame_times[n] if n < len(track.frame_times) else start + int(n * 1e9 / FPS)
          s = track.at(t)
          k = _key(s)
          if cache.get('key') != k:  # redrawn only when what's shown changes
            cache.update(key=k, regions=_alpha_regions(connect_overlay((vw, vh), s, metric)))
          fy, fx, fc = video_frame(vw, vh, BORDER_COLORS.get(s.status, BORDER_RGB))  # the state's colour, as on Drive
          img[fy, fx] = fc
          for y0, y1, x0, x1, rgb_a, al in cache['regions']:
            view = img[y0:y1, x0:x1]
            view[:] = ((view.astype(np.uint16) * (255 - al) + rgb_a) // 255).astype(np.uint8)
          vf = av.VideoFrame.from_ndarray(img, format='rgb24')
          pts = frame.pts if frame.pts is not None else (0 if last_pts is None else last_pts + int(1 / FPS / ov.codec_context.time_base))
          if last_pts is not None and pts <= last_pts:
            pts = last_pts + 1
          vf.pts, vf.time_base, last_pts = pts, ov.codec_context.time_base, pts
          o.mux(ov.encode(vf))
          n += 1
      if n == 0:
        return False
      o.mux(ov.encode(None))
    finally:
      o.close()
  return n > 0
