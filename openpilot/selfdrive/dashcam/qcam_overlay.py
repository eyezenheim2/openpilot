"""The comma's own road video (qcamera.ts) with openpilot's data drawn on it, for the dashcam's qcamera uploads
(dashcam.py): the video on top in a frame coloured by openpilot's state, with the set speed, the speed, the driver
monitoring icon, the Experimental-mode mark, the alert ("Changing Lanes") and openpilot's planned path on the road;
under it three cards: STEERING (the wheel turned to match, desired and actual lateral acceleration, target and
applied torque, the angle, the lateral error, hands on the wheel), LONGITUDINAL (acceleration, openpilot's command,
throttle and brake, the driver's gas and brake) and MODEL CONFIDENCE (the driving screen's confidence, the learned
stiffness and steer ratio, the date, route and branch).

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
PAD, GAP = 14, 12  # px round the Drive video's picture, and between it and the cards
CARDS_H = 236  # the cards' row under the picture (px, drawn at the video's own size)
DRIVE_KEEP = 0.78  # the Drive video keeps the top of the picture and trims the hood off the bottom: ~2:1, wider
DRIVE_BORDER_SHARE, DRIVE_RADIUS_SHARE = 0.005, 0.016  # the Drive video's frame: thin, rounded like the driving screen
BORDER = 9  # the video's frame at the qcamera's own size (526 px wide): ~1.8% of the width, like op-replay-clipper's
BORDER_SHARE = BORDER / 526  # the frame's thickness for any width (border())
VIDEO_SCALE = 2.0  # the Drive videos show the road this much larger than the qcamera (1052 x 660), the cards under it
BORDER_RGB = (172, 182, 184)
# the border's colour by openpilot's state, like the driving screen: green engaged, white-grey while the driver
# overrides (gas or steering), openpilot's dark blue disengaged
BORDER_COLORS = {'engaged': (23, 134, 68), 'override': (215, 218, 220), 'off': (23, 51, 73)}
SPEED_LOCK_RGB = (170, 80, 255)  # the speed lock border's purple (ui/mici/onroad/speed_lock_border.py)
OVERRIDE_HOLD_NS = int(0.3e9)  # override shown this long after it ends, so a flapping override shows steady (status.py)
CAPTION_TOP_DEVICES = ('tizi',)  # the narrator's caption goes above the speed in these commas' videos, at the bottom in the others'
CAPTION_TOP_SIZE = 0.06  # a bit smaller there than at the bottom (0.075), so it covers less of the road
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
BG, CARD_BG, CARD_LINE, INSET = (11, 13, 18), (19, 22, 29), (36, 40, 50), (13, 15, 20)
AMBER, DIM, LAVENDER, MINT, LABEL = (255, 184, 60), (70, 78, 96), (168, 160, 255), (70, 220, 160), (140, 146, 160)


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
  torque_out: float | None = None  # the steering torque that went to the car, -1..1 (carOutput)
  des_lat: float | None = None  # m/s^2, the torque controller's desired and actual lateral acceleration (controlsState)
  act_lat: float | None = None
  stiffness: float | None = None  # the learned tire stiffness factor and steer ratio (vehicleParameters)
  steer_ratio: float | None = None
  confidence: float | None = None  # 0..1, the driving screen's confidence ball (modelDataV2SP.modelConfidence)
  caption: tuple = ()  # the narrator's caption on screen: (title, sub, accent rgb), empty when none (customReservedRawData0)
  stop_sign: bool = False  # the car's sign recognition sees a stop sign (via the narrator's log)
  lock: float = 0.0  # the speed lock border: 0 none, 0.4 locked but a car ahead holds you under it, 1 locked (narrator's log)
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
  clock_offset: float | None = None  # the same from the comma's own clock (clocks), for when there's no GPS fix
  info: dict = field(default_factory=dict)  # for the header: device, car, dongle, git remote/branch/commit, steering type

  def at(self, t: int) -> Sample:
    i = bisect.bisect_right(self.times, t) - 1
    return self.samples[max(i, 0)] if self.samples else Sample()


GPS_MIN_MS = 1_600_000_000_000  # a fix's time before 2020 isn't a real time yet


def set_wall(tr: 'Track', offset: float) -> None:
  """Every sample's time of day from this offset (wall - logMonoTime): the GPS's, or without a GPS fix anywhere in the
  drive the comma's own clock (set over Wi-Fi / cellular; it can be off until then). Neither: no time shown (--)."""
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
      cur.torque_out = getattr(ao, 'torque', None)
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
          cur.lock = min(max(float(c.get('lock', 0.0)), 0.0), 1.0)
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
      cur.des_lat = getattr(st, 'desiredLateralAccel', None) if st is not None else None
      cur.act_lat = getattr(st, 'actualLateralAccel', None) if st is not None else None
      if cur.des_lat is None:  # PID steering (the Accord): from the planned and actual curvature, a = k v^2
        cs = m.controlsState
        v2 = cur.v_ego ** 2
        dk, k = getattr(cs, 'desiredCurvature', None), getattr(cs, 'curvature', None)
        cur.des_lat = None if dk is None else dk * v2
        cur.act_lat = None if k is None else k * v2
    elif w == 'vehicleParameters':
      vp = m.vehicleParameters
      cur.stiffness, cur.steer_ratio = vp.stiffnessFactor or None, vp.steerRatio or None
    elif w == 'modelDataV2SP':
      c = getattr(m.modelDataV2SP, 'modelConfidence', -1.0)  # -1: not logged (before it was, or an older model daemon)
      cur.confidence = c if 0.0 <= c <= 1.0 else None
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
    elif w == 'clocks' and tr.clock_offset is None:
      try:
        wall = m.clocks.wallTimeNanos
        if wall >= GPS_MIN_MS * 1_000_000:  # before 2020: the clock isn't set yet
          tr.clock_offset = wall / 1e9 - t / 1e9
      except (AttributeError, ValueError):
        pass
    elif w in ('qNarrowRoadEncodeIdx', 'qRoadEncodeIdx'):
      e = getattr(m, w)
      frames.append((e.frameId, e.timestampEof or t))
  tr.frame_times = [ts for _, ts in sorted(frames)]
  backfill(tr.samples)
  if tr.gps_offset is not None:
    set_wall(tr, tr.gps_offset)
  elif tr.clock_offset is not None:  # no GPS fix in this minute: the comma's clock, unless another minute has GPS (render)
    set_wall(tr, tr.clock_offset)
  return tr


BACKFILL = ('steer_target', 'steer_applied', 'torque', 'torque_out', 'a_target', 'accel_out', 'des_lat', 'act_lat',
            'stiffness', 'steer_ratio', 'confidence', 'rpy')


def backfill(samples: list[Sample]) -> None:
  """Each minute is read on its own, from nothing: its first samples come before the slower messages (the learned
  stiffness and steer ratio 4 a second, the confidence 2) and showed "--" for a moment at every minute's start. Those
  first samples take the minute's first value instead."""
  for f in BACKFILL:
    first = next((getattr(s, f) for s in samples if getattr(s, f) is not None), None)
    if first is None:
      continue
    for s in samples:
      if getattr(s, f) is not None:
        break
      setattr(s, f, first)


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


def video_overlay(size: tuple[int, int], s: Sample, metric: bool = False, b: int | None = None, keep: float = 1.0,
                  caption_top: bool = False) -> Image.Image:
  """What goes over the video, transparent: openpilot's path, the set speed (MAX) at the top left, the speed at the
  top, the driver-monitoring icon at the top right, the
  alert and the narrator's caption at the bottom (caption_top: the caption smaller, at the top above the speed instead,
  between the MAX box and the driver icon; the speed stays lower all the time, so it doesn't jump when one shows).
  b: the frame's thickness (border(w) by default). keep: the share of
  the picture's height shown (the Drive video trims the bottom): the overlay is that tall, sized for the whole picture."""
  w, h = size
  vis = h if keep >= 1.0 else int(h * keep) // 2 * 2
  o = Image.new('RGBA', (w, vis), (0, 0, 0, 0))
  d = ImageDraw.Draw(o)
  draw_path(d, size, s)  # projected on the whole picture; what's below the trim is cut off
  k = 3.6 if metric else MS_TO_MPH
  m0 = (border(w) if b is None else b) + int(h * 0.03)
  # MAX box
  bw, bh = int(h * 0.19), int(h * 0.22)
  set_ok = 0 < s.v_cruise < 250
  d.rounded_rectangle((m0, m0, m0 + bw, m0 + bh), radius=max(6, int(bh * 0.14)), fill=(14, 16, 20, 215),
                      outline=(70, 74, 84, 170), width=max(1, int(h * 0.003)))
  _text_c(d, (m0 + bw / 2, m0 + bh * 0.1), 'MAX', font(int(bh * 0.2), 'SemiBold'), (*MINT, 255) if set_ok else GREY)
  set_v = (s.v_cruise if metric else s.v_cruise / 1.609344) if set_ok else None
  _text_c(d, (m0 + bw / 2, m0 + bh * 0.36), f"{set_v:.0f}" if set_v is not None else '–', font(int(bh * 0.46)), WHITE)
  # the speed on top
  top = m0 - int(h * 0.01) + (int(h * 0.11) if caption_top else 0)
  _text_c(d, (w / 2, top), f"{max(0.0, s.v_ego) * k:.0f}", font(int(h * 0.24)), WHITE)
  _text_c(d, (w / 2, top + h * 0.25), 'km/h' if metric else 'mph', font(int(h * 0.07), 'Medium'), (225, 225, 225))
  # the driver-monitoring icon at the top right
  if s.dm_seen:
    r = int(h * 0.11)
    draw_driver(d, (w - m0 - r, m0 + r), r, s)
  # alert
  yb = vis - (border(w) if b is None else b) - int(h * 0.03)
  if s.alert:
    f = font(int(h * 0.09))
    tw = d.textlength(s.alert, font=f)
    ah = int(h * 0.17)
    x0, x1 = max(8, w / 2 - tw / 2 - 30), min(w - 8, w / 2 + tw / 2 + 30)
    d.rounded_rectangle((x0, yb - ah, x1, yb), radius=10, fill=(24, 24, 26, 225))
    _text_c(d, (w / 2, yb - ah + (ah - f.size) / 2 - 2), s.alert, f, WHITE)
  # the narrator's caption: above the speed, or at the bottom, just above the alert when there is one
  if s.caption:
    if caption_top:
      draw_caption(d, w, h, 0, *s.caption, max_w=w - 2 * (m0 + int(h * 0.24)), y_top=m0, size=CAPTION_TOP_SIZE)
    else:
      draw_caption(d, w, h, yb - (int(h * 0.17) + int(h * 0.02) if s.alert else 0), *s.caption, max_w=w - 2 * (m0 + int(h * 0.03)))
  return o


def draw_caption(d: ImageDraw.ImageDraw, w: int, h: int, yb: int, title: str, sub: str, accent, max_w: float = 0,
                 y_top: int | None = None, size: float = 0.075) -> int:
  """The narrator's caption, like the driving screen's: a dark rounded box with an accent outline, the title in
  white, a dot, the rest in the accent colour. Big (scaled to the picture's height), shrinking only to fit max_w;
  its bottom at yb, or its top at y_top; size: the text's share of the picture's height. Returns the box's top."""
  sep = '  ·  '
  accent = tuple(int(c) for c in accent)[:3] or WHITE
  max_w = max_w or w * 0.8
  size, smallest = max(9, int(h * size)), max(9, int(h * 0.04))
  while True:
    pad = max(12, int(size * 0.8))
    ft, fs = font(size), font(size, 'SemiBold')
    tw, sw, ew = d.textlength(title, font=ft), d.textlength(sep, font=fs), d.textlength(sub, font=fs) if sub else 0
    total = tw + (sw + ew if sub else 0)
    if total + 2 * pad <= max_w or size <= smallest:
      break
    size -= 1
  bh = int(size * 1.6)
  y = yb - bh if y_top is None else y_top
  yb = y + bh
  x0 = w / 2 - total / 2 - pad
  d.rounded_rectangle((x0, y, x0 + total + 2 * pad, yb), radius=bh // 2, fill=(0, 0, 0, 205), outline=(*accent, 230),
                      width=max(2, size // 10))
  x, ty = x0 + pad, y + (bh - size) / 2 - size * 0.1
  d.text((x, ty), title, font=ft, fill=(*WHITE, 255))
  if sub:
    d.text((x + tw, ty), sep, font=fs, fill=(160, 165, 170, 255))
    d.text((x + tw + sw, ty), sub, font=fs, fill=(*accent, 255))
  return y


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


@lru_cache(maxsize=64)
def drawn_dm_icon(r: int, active: bool, distracted: bool, faded: bool, cone_deg: int) -> Image.Image:
  """openpilot's driver-monitoring icon drawn, for when its files aren't there: the dark disc, the grey person (head
  and shoulders), and the cone as an arc round the rim where the driver looks (green, orange when distracted).
  Drawn 4x larger and scaled down."""
  k = 4
  R = r * k
  im = Image.new('RGBA', (2 * R, 2 * R), (0, 0, 0, 0))
  d = ImageDraw.Draw(im)
  fade = 0.35 if faded else 1.0
  d.ellipse((0, 0, 2 * R - 1, 2 * R - 1), fill=(12, 13, 16, int(235 * fade)))
  d.ellipse((R * 0.06, R * 0.06, 2 * R - R * 0.06, 2 * R - R * 0.06), outline=(40, 42, 48, int(255 * fade)), width=max(2, int(R * 0.03)))
  if active:
    col = CONE_ORANGE if distracted else (40, 200, 70)
    ring, wd = R * 0.80, int(R * 0.22)
    d.arc((R - ring, R - ring, R + ring, R + ring), -cone_deg - 30, -cone_deg + 30, fill=(*col, int(255 * fade)), width=wd)
  person = (*(CONE_ORANGE if distracted else (218, 218, 222)), int(255 * 0.9 * fade))
  hr = R * 0.23
  body = Image.new('RGBA', im.size, (0, 0, 0, 0))
  bd = ImageDraw.Draw(body)
  bd.ellipse((R - hr, R * 0.80 - hr, R + hr, R * 0.80 + hr), fill=person)  # the head
  bd.ellipse((R - R * 0.48, R * 1.14, R + R * 0.48, R * 1.90), fill=person)  # the shoulders: a dome ...
  bd.rectangle((0, int(R * 1.50), 2 * R, 2 * R), fill=(0, 0, 0, 0))  # ... cut flat across the bottom
  im.alpha_composite(body)
  return im.resize((2 * r, 2 * r), Image.LANCZOS)


def draw_driver(d: ImageDraw.ImageDraw, c: tuple[int, int], r: int, s: Sample) -> None:
  """Driver monitoring, like the driving screen's corner: openpilot's own icon (dm_icon), or, without its files, the
  same icon drawn (drawn_dm_icon). The cone points where the driver looks: green when attentive, orange when
  distracted; faded and without the cone when it's only watching the hands."""
  cx, cy = c
  icon = dm_icon(r, s)
  if icon is None:
    rotation = math.degrees(math.atan2(s.dm_pitch * 2, s.dm_yaw))  # as dm_icon: the cone turned by rotation - 90 from up
    icon = drawn_dm_icon(r, s.dm_active and s.dm_face, s.dm_distracted, not s.dm_active, round(180 - rotation) // 5 * 5)
  d._image.alpha_composite(icon, (int(cx - r), int(cy - r)))  # the overlay image the ImageDraw draws on


@lru_cache(maxsize=256)
def steering_wheel(r: int, angle: float) -> Image.Image:
  """A white steering wheel with three openings (a long one over the top, two ovals below), turned by angle
  (degrees, + to the left). Drawn 4x larger and scaled down, so the edges are smooth."""
  k = 4
  R = r * k
  im = Image.new('RGBA', (2 * R, 2 * R), (0, 0, 0, 0))
  d = ImageDraw.Draw(im)
  d.ellipse((0, 0, 2 * R - 1, 2 * R - 1), fill=WHITE)
  hole = (*CARD_BG, 255)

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


SUNNYLINK_ICON = FONTS.parents[2] / 'sunnypilot' / 'selfdrive' / 'assets' / 'icons_mici' / 'sunnylink.png'
TORQUE_FULL = 100.0  # % of the car's steering torque


def _pill(d: ImageDraw.ImageDraw, x1: float, y: float, text: str, fg, bg) -> float:
  """A small rounded tag, its right edge at x1; returns its left edge."""
  f = font(10, 'Bold')
  w = d.textlength(text, font=f) + 18
  d.rounded_rectangle((x1 - w, y, x1, y + 20), radius=10, fill=bg)
  d.text((x1 - w + 9, y + 4), text, font=f, fill=fg)
  return x1 - w


def _card(d: ImageDraw.ImageDraw, box, title: str) -> None:
  x0, y0, x1, y1 = box
  d.rounded_rectangle(box, radius=12, fill=CARD_BG, outline=CARD_LINE, width=1)
  d.text((x0 + 16, y0 + 14), title, font=font(11, 'SemiBold'), fill=LABEL)


def _value(d: ImageDraw.ImageDraw, x: float, y: float, label: str, v: float | None, fmt: str, unit: str, col) -> None:
  """A label over a value, the unit smaller after it ('--' without a value)."""
  d.text((x, y), label, font=font(10, 'SemiBold'), fill=LABEL)
  if v is None:
    d.text((x, y + 15), '--', font=font(18), fill=GREY)
    return
  num = format(v, fmt)
  d.text((x, y + 15), num, font=font(18), fill=col)
  if unit:
    d.text((x + d.textlength(num, font=font(18)) + 3, y + 21), unit, font=font(10, 'Medium'), fill=col)


def _bar(d: ImageDraw.ImageDraw, x0: float, x1: float, y: float, frac: float, col, h: int = 6) -> None:
  d.rounded_rectangle((x0, y, x1, y + h), radius=h // 2, fill=(40, 44, 56))
  if frac > 0.005:
    d.rounded_rectangle((x0, y, x0 + max(h, (x1 - x0) * min(1.0, frac)), y + h), radius=h // 2, fill=col)


def _tiles(d: ImageDraw.ImageDraw, box, items) -> None:
  """Values side by side in a dark inset, a thin line between them: (label, text, colour)."""
  x0, y0, x1, y1 = box
  d.rounded_rectangle(box, radius=8, fill=INSET)
  cw = (x1 - x0) / len(items)
  for i, (label, text, col) in enumerate(items):
    cx = x0 + cw * (i + 0.5)
    if i:
      d.line((x0 + cw * i, y0 + 10, x0 + cw * i, y1 - 10), fill=CARD_LINE, width=1)
    _text_c(d, (cx, y0 + 11), label, font(10, 'SemiBold'), LABEL)
    _text_c(d, (cx, y0 + 28), text, font(20), col)


def steering_card(d: ImageDraw.ImageDraw, im: Image.Image, box, s: Sample, steer_type: str = '') -> None:
  """The wheel turned like the real one in a ring (blinkers either side), the controller's lateral acceleration,
  target and applied torque, the angle and the lateral error; tags: the steering type, hands on the wheel."""
  x0, y0, x1, y1 = box
  _card(d, box, 'STEERING')
  x = _pill(d, x1 - 14, y0 + 11, 'HANDS ON' if s.steering_pressed else 'HANDS OFF',
            MINT if s.steering_pressed else AMBER, (18, 64, 46) if s.steering_pressed else (78, 58, 18))
  if steer_type:
    _pill(d, x - 6, y0 + 11, steer_type, LAVENDER, (44, 42, 86))
  d.line((x0 + 14, y0 + 40, x1 - 14, y0 + 40), fill=CARD_LINE, width=1)
  r = 36
  ring = r + 10
  cx, cy = x0 + 30 + ring, (y0 + 40 + y1) // 2 + 4
  d.arc((cx - ring, cy - ring, cx + ring, cy + ring), 0, 360, fill=(40, 44, 56), width=5)
  ang = max(-180.0, min(180.0, s.steer_actual))
  if abs(ang) >= 0.5:  # the angle along the ring from the top: + to the left
    d.arc((cx - ring, cy - ring, cx + ring, cy + ring), *((270 - ang, 270) if ang > 0 else (270, 270 - ang)), fill=WHITE, width=5)
  if s.steer_target is not None:  # angle cars: where openpilot wants the wheel
    a = math.radians(90 + s.steer_target)
    tx, ty = cx + math.cos(a) * ring, cy - math.sin(a) * ring
    d.ellipse((tx - 4, ty - 4, tx + 4, ty + 4), fill=LAVENDER)
  wheel = steering_wheel(r, round(s.steer_actual * 2) / 2)
  im.paste(wheel, (cx - r, cy - r), wheel)
  for sign, on in ((-1, s.blinker_l), (1, s.blinker_r)):  # the turn signals
    bx = cx + sign * (ring + 14)
    d.polygon([(bx - sign * 5, cy - 8), (bx - sign * 5, cy + 8), (bx + sign * 6, cy)], fill=MINT if on else DIM)  # outward
  gx = cx + ring + 26
  col2 = gx + (x1 - gx) / 2 - 2
  err = None if s.des_lat is None or s.act_lat is None else s.des_lat - s.act_lat
  if s.torque is not None or s.torque_out is not None:
    tgt = ('TGT %', None if s.torque is None else s.torque * TORQUE_FULL, '+.0f', '%')
    app = ('APP %', None if s.torque_out is None else s.torque_out * TORQUE_FULL, '+.0f', '%')
  else:  # angle cars
    tgt = ('TARGET', s.steer_target, '+.1f', 'deg')
    app = ('APPLIED', s.steer_applied, '+.1f', 'deg')
  rows = (((('DES LAT', s.des_lat, '+.2f', 'm/s²'), LAVENDER), (('ACT LAT', s.act_lat, '+.2f', 'm/s²'), MINT)),
          ((tgt, AMBER), (app, AMBER)),
          ((('ACTUAL', s.steer_actual, '+.1f', 'deg'), WHITE), (('LAT ERR', err, '+.2f', 'm/s²'), WHITE)))
  for i, row in enumerate(rows):
    for j, ((label, v, fmt, unit), col) in enumerate(row):
      _value(d, gx if j == 0 else col2, y0 + 54 + i * 58, label, v, fmt, unit, col)


def longitudinal_card(d: ImageDraw.ImageDraw, box, s: Sample) -> None:
  """openpilot's command on a scale (red braking, green speeding up; the car's acceleration as a mark), the
  accelerations, openpilot's throttle and brake; tags: the driver's gas and brake."""
  x0, y0, x1, y1 = box
  _card(d, box, 'LONGITUDINAL')
  x = _pill(d, x1 - 14, y0 + 11, 'DRV BRK', WHITE if s.brake else LABEL, (150, 40, 40) if s.brake else (34, 38, 48))
  _pill(d, x - 6, y0 + 11, 'DRV GAS', WHITE if s.gas else LABEL, (24, 120, 70) if s.gas else (34, 38, 48))
  d.line((x0 + 14, y0 + 40, x1 - 14, y0 + 40), fill=CARD_LINE, width=1)
  # the scale: -3.5 .. +2 m/s^2 (openpilot's limits), 0 where it is
  lo, hi = -3.5, 2.0
  bx0, bx1, by = x0 + 16, x1 - 16, y0 + 58
  pos = lambda a: bx0 + (bx1 - bx0) * (max(lo, min(hi, a)) - lo) / (hi - lo)  # noqa: E731
  d.rounded_rectangle((bx0, by, bx1, by + 8), radius=4, fill=(40, 44, 56))
  z = pos(0.0)
  if s.long_active and abs(s.accel_cmd) > 0.01:
    c = pos(s.accel_cmd)
    d.rounded_rectangle((min(z, c), by, max(z, c), by + 8), radius=4, fill=(240, 96, 96) if s.accel_cmd < 0 else GREEN)
  d.line((z, by - 3, z, by + 11), fill=GREY, width=1)
  e = pos(s.a_ego)
  d.rounded_rectangle((e - 2, by - 5, e + 2, by + 13), radius=2, fill=LAVENDER)
  fmt = lambda v: '--' if v is None else f"{v:+.2f}"  # noqa: E731
  _tiles(d, (x0 + 16, y0 + 80, x1 - 16, y0 + 140), (('A EGO', fmt(s.a_ego), WHITE), ('A TARGET', fmt(s.a_target), LAVENDER),
                                                     ('CMD', fmt(s.accel_cmd), WHITE), ('OUT', fmt(s.accel_out), WHITE)))
  thr = max(0.0, min(1.0, s.accel_cmd / 2.0)) if s.long_active else 0.0
  brk = max(0.0, min(1.0, -s.accel_cmd / 3.5)) if s.long_active else 0.0
  half = (x1 - x0 - 32 - 16) / 2
  small = font(10, 'SemiBold')
  for i, (label, frac, col) in enumerate((('OP THROTTLE', thr, GREEN), ('OP BRAKE', brk, AMBER))):
    lx = x0 + 16 + i * (half + 16)
    pct = f"{frac * 100:.0f}%"
    d.text((lx, y0 + 158), label, font=small, fill=LABEL)
    d.text((lx + half - d.textlength(pct, font=font(11)), y0 + 157), pct, font=font(11), fill=col if frac > 0.005 else WHITE)
    _bar(d, lx, lx + half, y0 + 178, frac, col)


@lru_cache(maxsize=2)
def sunnylink_mark(size: int) -> Image.Image:
  """sunnylink's icon, white; without the file (a PC checkout without LFS) a drawn ring."""
  try:
    return _tint(Image.open(SUNNYLINK_ICON).convert('RGBA').resize((size, size), Image.LANCZOS), (230, 232, 240), 1.0)
  except Exception:
    im = Image.new('RGBA', (size * 4, size * 4), (0, 0, 0, 0))
    ImageDraw.Draw(im).arc((2, 2, size * 4 - 3, size * 4 - 3), 200, 520, fill=(230, 232, 240, 255), width=size // 2)
    return im.resize((size, size), Image.LANCZOS)


def _fit(d: ImageDraw.ImageDraw, text: str, f, max_w: float) -> str:
  if d.textlength(text, font=f) <= max_w:
    return text
  while len(text) > 1 and d.textlength(text + '…', font=f) > max_w:
    text = text[:-1]
  return text + '…'


def confidence_card(d: ImageDraw.ImageDraw, im: Image.Image, box, s: Sample, name: str = '', info: dict | None = None) -> None:
  """The driving screen's confidence (green over 50%, amber over 20%, red under), the learned stiffness and steer
  ratio, and where the video is from: the date and time (GPS), the route and segment, the branch and commit."""
  info = info or {}
  x0, y0, x1, y1 = box
  _card(d, box, 'MODEL CONFIDENCE')
  c = s.confidence
  col = GREY if c is None else (GREEN if c > 0.5 else AMBER if c > 0.2 else RED)
  pct = '--' if c is None else f"{c * 100:.0f}%"
  f = font(14)
  d.text((x1 - 16 - d.textlength(pct, font=f), y0 + 12), pct, font=f, fill=col)
  _bar(d, x0 + 16, x1 - 16, y0 + 42, c or 0.0, col, h=8)
  _tiles(d, (x0 + 16, y0 + 62, x1 - 16, y0 + 122),
         (('STIFFNESS', '--' if s.stiffness is None else f"{s.stiffness * 100:.1f}%", WHITE),
          ('STEER RATIO', '--' if s.steer_ratio is None else f"{s.steer_ratio:.2f}", WHITE)))
  mark = sunnylink_mark(18)
  im.paste(mark, (x0 + 16, y0 + 136), mark)
  d.text((x0 + 40, y0 + 137), 'sunnypilot · sunnylink', font=font(12), fill=WHITE)
  when = (time.strftime('%b %d %Y  %H:%M', time.localtime(s.wall)) if s.wall else '--')
  fl, fv, fd = font(9, 'SemiBold'), font(11, 'Medium'), font(10, 'Medium')
  d.text((x1 - 16 - d.textlength(when, font=fd), y0 + 139), when, font=fd, fill=WHITE)
  d.text((x1 - 16 - d.textlength(when, font=fd) - 5 - d.textlength('DATE', font=fl), y0 + 140), 'DATE', font=fl, fill=LABEL)
  d.text((x0 + 16, y0 + 172), 'ROUTE', font=fl, fill=LABEL)
  d.text((x1 - 16 - d.textlength('BRANCH', font=fl), y0 + 172), 'BRANCH', font=fl, fill=LABEL)
  half = (x1 - x0 - 32) / 2 - 6
  d.text((x0 + 16, y0 + 188), _fit(d, name or '--', fv, half), font=fv, fill=WHITE)
  branch = info.get('branch', '') + (f"@{info['commit'][:7]}" if info.get('commit') else '')
  branch = _fit(d, branch or '--', fv, half)
  d.text((x1 - 16 - d.textlength(branch, font=fv), y0 + 188), branch, font=fv, fill=LAVENDER)


def cards(width: int, s: Sample, name: str = '', info: dict | None = None) -> Image.Image:
  """The three cards under the Drive video's picture: STEERING, LONGITUDINAL, MODEL CONFIDENCE (CARDS_H tall)."""
  info = info or {}
  im = Image.new('RGB', (width, CARDS_H), BG)
  d = ImageDraw.Draw(im)
  gap = 12
  cw = (width - 2 * gap) / 3
  boxes = [(round(i * (cw + gap)), 0, round(i * (cw + gap) + cw) - 1, CARDS_H - 1) for i in range(3)]
  steering_card(d, im, boxes[0], s, info.get('steer', ''))
  longitudinal_card(d, boxes[1], s)
  confidence_card(d, im, boxes[2], s, name, info)
  return im


def border(w: int) -> int:
  """The frame's thickness for a picture w px wide."""
  return max(BORDER, int(round(w * BORDER_SHARE)))


@lru_cache(maxsize=8)
def video_frame(w: int, h: int, rgb: tuple = BORDER_RGB, b: int | None = None, radius: int | None = None,
                outer: tuple | None = None) -> tuple:
  """The video's frame, like the driving screen's: a border with rounded corners (rgb: BORDER_COLORS by openpilot's
  state), the dark background outside them. As (rows, columns, colours) of the pixels it covers, set over each frame.
  b, radius: the border's thickness and corners (comma connect's by default: border(w), 5% of the width).
  outer: a speed lock's colour: the frame is then two rings, each the frame's thickness, that colour outside, a thin
  dark line, and openpilot's state (rgb) inside."""
  import numpy as np
  im = Image.new('RGBA', (w, h), (*BG, 255))
  d = ImageDraw.Draw(im)
  b = border(w) if b is None else b
  radius = int(round(w * 0.05)) if radius is None else radius  # rounded corners like op-replay-clipper's
  d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=(0, 0, 0, 0))
  # from the very edge: drawn inset, a few pixels of picture showed outside the border (comma connect)
  if outer is None:
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, outline=(*rgb, 255), width=b)
  else:
    g = max(1, b // 3)  # the outside ring (b), a dark line (g), the inside ring (b)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, outline=(*outer, 255), width=b)
    d.rounded_rectangle((b, b, w - 1 - b, h - 1 - b), radius=max(radius - b, 0), outline=(*BG, 255), width=g)
    d.rounded_rectangle((b + g, b + g, w - 1 - b - g, h - 1 - b - g), radius=max(radius - b - g, 0),
                        outline=(*rgb, 255), width=b)
  a = np.asarray(im)
  ys, xs = np.nonzero(a[:, :, 3] >= 128)
  return ys, xs, a[ys, xs, :3]


def frame_rgb(s: Sample) -> tuple:
  """The frame's colours, (inside, outside): inside always openpilot's state (BORDER_COLORS); outside, while a speed lock
  is on and openpilot engaged, the speed lock's purple (dimmer, lock 0.4, while a car close ahead holds you under the
  locked speed), else None: one ring in openpilot's state colour, as without a lock."""
  rgb = BORDER_COLORS.get(s.status, BORDER_RGB)
  if s.status == 'engaged' and s.lock > 0.0:
    return rgb, tuple(int(round(b + (p - b) * s.lock)) for b, p in zip(BG, SPEED_LOCK_RGB, strict=True))
  return rgb, None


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


class Layout:
  """The Drive video's picture and cards at a scale: 1.0 is the Google Drive video's size (the road VIDEO_SCALE times
  the qcamera, 1080 x 790); comma connect's is CONNECT_SCALE, the same layout smaller. Below 1 everything is drawn at
  the Drive size and scaled down once per change, so the text stays sharp."""

  def __init__(self, src: tuple[int, int], scale: float = 1.0):
    self.scale = scale
    k = VIDEO_SCALE * scale
    self.vw, self.full_h = int(src[0] * k) // 2 * 2, int(src[1] * k) // 2 * 2  # the whole road picture, scaled
    self.vh = int(self.full_h * DRIVE_KEEP) // 2 * 2  # the hood trimmed off the bottom
    self.pad, self.gap, self.cards_h = round(PAD * scale), round(GAP * scale), round(CARDS_H * scale)
    self.W, self.H = (self.vw + 2 * self.pad) // 2 * 2, (self.pad + self.vh + self.gap + self.cards_h + self.pad) // 2 * 2
    self.cy = self.pad + self.vh + self.gap  # the cards' top
    self.fb, self.fr = max(2, round(self.vw * DRIVE_BORDER_SHARE)), round(self.vw * DRIVE_RADIUS_SHARE)  # the thin frame
    # the design size the overlay and cards are drawn at
    self.dw, self.dh = int(src[0] * VIDEO_SCALE) // 2 * 2, int(src[1] * VIDEO_SCALE) // 2 * 2
    self.canvas = None
    self.cache: dict = {}

  def frame(self, img, s: Sample, name: str = '', info: dict | None = None, metric: bool = False):
    """One video frame (the road already at (vw, full_h)) -> the whole picture, cards and all (an RGB array)."""
    import numpy as np
    if self.canvas is None:
      self.canvas = np.zeros((self.H, self.W, 3), np.uint8)
      self.canvas[:] = BG
    c, cache, p = self.canvas, self.cache, self.pad
    k = _key(s)
    if cache.get('key') != k:  # redrawn only when what's shown changes (10 times a second at most)
      ov = video_overlay((self.dw, self.dh), s, metric, b=max(3, round(self.dw * DRIVE_BORDER_SHARE)), keep=DRIVE_KEEP,
                         caption_top=(info or {}).get('device') in CAPTION_TOP_DEVICES)
      if ov.size != (self.vw, self.vh):
        ov = ov.resize((self.vw, self.vh), Image.LANCZOS)
      cache.update(key=k, regions=_alpha_regions(ov))
    ck = (k, int(s.wall / 60) if s.wall else None, name)  # the cards: the data, the minute, the segment
    if cache.get('ckey') != ck:
      cache['ckey'] = ck
      cd = cards(self.dw, s, name, info)
      if cd.size != (self.vw, self.cards_h):
        cd = cd.resize((self.vw, self.cards_h), Image.LANCZOS)
      c[self.cy:self.cy + self.cards_h, p:p + self.vw] = np.asarray(cd)
    c[p:p + self.vh, p:p + self.vw] = img[:self.vh]
    inner, outer = frame_rgb(s)
    fy, fx, fc = video_frame(self.vw, self.vh, inner, self.fb, self.fr, outer)
    c[p + fy, p + fx] = fc
    for y0, y1, x0, x1, rgb_a, al in cache['regions']:
      view = c[p + y0:p + y1, p + x0:p + x1]
      view[:] = ((view.astype(np.uint16) * (255 - al) + rgb_a) // 255).astype(np.uint8)
    return c


def _road(frame, lay: 'Layout'):
  """A decoded frame as an RGB array at the layout's road size."""
  if (lay.vw, lay.full_h) != (frame.width, frame.height):
    return frame.reformat(width=lay.vw, height=lay.full_h, format='rgb24', interpolation='BICUBIC').to_ndarray()
  return frame.to_ndarray(format='rgb24')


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
  lay: Layout | None = None
  n_out = 0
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
          if lay is None:
            lay = Layout((frame.width, frame.height))
            stream = o.add_stream('libx264', rate=FPS, options=dict(CODEC_OPTIONS))
            stream.width, stream.height, stream.pix_fmt = lay.W, lay.H, 'yuv420p'
            stream.codec_context.thread_count = ENCODE_THREADS
          t0 = time.monotonic()
          t = track.frame_times[n] if n < len(track.frame_times) else start + int(n * 1e9 / FPS)
          canvas = lay.frame(_road(frame, lay), track.at(t), track.name, track.info, metric)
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

CONNECT_SCALE = 0.5  # connect's video: the Drive video's layout at half its size (540 x 396), the road at the qcamera's own pixels
CONNECT_CODEC = {'preset': 'medium', 'crf': '18', 'g': '40', 'bf': '0', 'profile': 'high'}  # as good as the small video allows


def render_connect(ts_path: Path, track: 'Track | None', out: Path, metric: bool = False) -> bool:
  """qcamera.ts -> the Google Drive video's layout (the trimmed picture with the overlay, the cards under it) at
  connect's lower resolution (CONNECT_SCALE), as an MPEG-TS with the same frame times (and the sound, as it was), for
  comma connect to play in its place (connect_overlay.py). False if nothing could be read."""
  from openpilot.selfdrive.dashcam import small
  av = small._av()
  track = track or Track(name=ts_path.parent.name)
  start = track.frame_times[0] if track.frame_times else (track.times[0] if track.times else 0)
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
      lay = Layout((vs.codec_context.width, vs.codec_context.height), CONNECT_SCALE)
      ov.width, ov.height, ov.pix_fmt = lay.W, lay.H, 'yuv420p'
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
          t = track.frame_times[n] if n < len(track.frame_times) else start + int(n * 1e9 / FPS)
          img = lay.frame(_road(frame, lay), track.at(t), track.name, track.info, metric)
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
