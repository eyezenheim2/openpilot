#!/usr/bin/env python3
"""Red light recorder: every approach to a red light, saved on the comma for tuning how the car slows and stops.

Unlike the stop recorder (stop_recorder.py: openpilot's own clean stops, the reference for other models), this keeps
the driver's stops too, and the slowdowns that never became a stop. Whoever drives, every SAMPLE_HZ, from the cruise
before the slowdown to the stop (and the move-off after it): speed, the car's acceleration, distance, what the model
asked for, what was sent, the model's stop point and slowest planned speed, a car ahead, the red light detector,
engaged, gas, brake.

An event is one of:
  stop         the car came to a standstill from at least MIN_FROM_V, the red light detector saw a red on the way
               or there, or no car was close ahead (a red the detector missed, a stop line)
  slowdown     the detector saw a red, the car slowed below SLOW_SHARE of its speed and drove on (the light went green,
               or the driver went)
  no_slowdown  the detector saw a red and the car kept its speed (a false red, or a light that went green): the
               detector's misses to look at

Each is tagged with who drove (driver: no openpilot through the braking; openpilot; mixed), whether a car was close
ahead, GPS, the map's speed limit and road name when there is one, how long the car stayed stopped and the model.
Snapshots of the light are the detector's own (stopsignd.py: /data/media/0/yolo_lights/snaps, by time).

  /data/media/0/red_light_rec/YYYY-MM-DD.jsonl    one event a line, kept on the comma, never uploaded

  python3 -m openpilot.selfdrive.controls.lib.redlight_recorder              the events saved
  python3 -m openpilot.selfdrive.controls.lib.redlight_recorder 12           event 12 in detail
  python3 -m openpilot.selfdrive.controls.lib.redlight_recorder curve        the driver's braking curve from their
                                                                             red-light stops (stop_line_assist's
                                                                             RED_DRIVER_CURVE format)
  python3 -m openpilot.selfdrive.controls.lib.redlight_recorder train        learn it now (it also learns by itself)

The trainer: after every clean red-light stop of the driver's (they braked all the way, a red seen, no car close
ahead) the curve is learned again from their last TRAIN_LAST such stops and saved in CURVE_FILE. stop_line_assist
picks it up within a minute (DriverCurveWatch) and its red-light stops then brake like the driver; until there are
TRAIN_MIN stops reaching TRAIN_MIN_TOP_V, or with a file that doesn't pass load_driver_curve's checks, it keeps its
built-in curve. A learned curve never brakes firmer than TRAIN_MAX_BRAKE. Delete the file to go back to the built-in one.
All of it only with the RedLightLearner switch on (off: nothing learned, the built-in curve; recording goes on).
"""
import json
import sys
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

OUT_DIR = Path('/data/media/0/red_light_rec')
MAX_FILES = 60  # days kept: the oldest go first
SAMPLE_HZ = 20  # carState comes 100 times a second: every 5th
KEEP_S = 45.0  # s of samples kept: the cruise, the coast and the braking before a stop
STANDSTILL_V = 0.15  # m/s
MOVING_V = 0.5  # m/s: moving off again after a stop
MIN_FROM_V = 3.0  # m/s (~7 mph): an event from at least this fast
CRUISE_A = -0.25  # m/s2: softer than this is cruising (the event starts at the last cruise before the slowdown)
SLOW_SHARE = 0.75  # a slowdown: below this share of the speed before the red
RED_GONE_S = 6.0  # s without a red: the red light is over (a slowdown or no_slowdown is saved then)
STOPPED_MAX_S = 180.0  # s stopped: saved even if the car hasn't moved off (parked)
AFTER_S = 8.0  # s of the move-off kept after a stop (how the driver or openpilot goes on the green)
LEAD_CLOSE = 30.0  # m: a car this close ahead at the stop: the stop was probably behind it
YOLO_VERSION = 1  # stopsignd.py's message: byte 4 is a confirmed red light, byte 5 its score in %
MPH = 2.23694
LEARNER_PARAM = 'RedLightLearner'  # the switch: off, nothing is learned and the built-in curve is used
CURVE_FILE = 'driver_curve.json'  # in OUT_DIR: the learned curve
TRAIN_LAST = 40  # the driver's newest clean red-light stops learned from (older ones age out: the style can change)
TRAIN_MIN = 5  # stops needed before a learned curve is used
TRAIN_MIN_TOP_V = 9.0  # m/s (~20 mph): ... and they must reach this fast (slower stops say nothing about a stop from 25)
TRAIN_MAX_BRAKE = 2.5  # m/s2: a learned curve is never firmer than this (stop_line_assist's RED_DRIVER_MAX)
TRAIN_MIN_BRAKE = 0.3  # m/s2: nor softer than this anywhere (a curve that hardly brakes can't stop the car)
CURVE_RELOAD_S = 60.0  # s between stop_line_assist's looks at the file
COLS = ['t', 'v', 'a', 'odo', 'model_a', 'sent_a', 'model_stop_x', 'model_min_v', 'model_min_x', 'lead_d', 'red',
        'engaged', 'gas', 'brake']


@dataclass
class Sample:
  t: float  # s (monotonic)
  v: float  # m/s
  a: float  # the car's acceleration
  model_a: float | None  # what the model asked for
  sent_a: float | None  # what was sent (longitudinalPlan.aTarget, stop-line assist included)
  stop_x: float | None  # the model's planned stop point (m ahead), if it plans one
  min_v: float | None  # the model's slowest planned speed ...
  min_x: float | None  # ... and where
  lead_d: float | None  # a car ahead this far, if any
  red: bool  # the red light detector reports a confirmed red
  engaged: bool  # openpilot driving (longitudinal) in Experimental Mode
  gas: bool
  brake: bool


def parse_red(raw: bytes) -> bool:
  return len(raw) >= 5 and raw[0] == YOLO_VERSION and raw[4] == 1


class RedLightRecorder:
  def __init__(self, out_dir: Path = OUT_DIR, context=lambda: {}, learn=lambda: True):
    self.out_dir = out_dir
    self.learn = learn  # -> the RedLightLearner switch: learn the driver's curve after their stops
    self.context = context  # -> {'model', 'gps', 'speed_limit_mph', 'road'}: filled in when an event is saved
    self.buf: deque[Sample] = deque(maxlen=int((KEEP_S + STOPPED_MAX_S + AFTER_S) * SAMPLE_HZ))
    self.stop_i: int | None = None  # index (in samples seen) where the car came to a standstill
    self.move_i: int | None = None  # ... and where it moved off again
    self.n = 0  # samples seen
    self.last_red_t: float | None = None
    self.red_start_n: int | None = None  # samples-seen index of the first red of this red light
    self.saved = 0

  # ------------------------------------------------------------ events
  def add(self, s: Sample) -> dict | None:
    """One sample; returns the event saved, if this one ends one."""
    prev = self.buf[-1] if self.buf else None
    self.buf.append(s)
    self.n += 1
    if s.red:
      if self.last_red_t is None or s.t - self.last_red_t > RED_GONE_S:
        self.red_start_n = self.n - 1
      self.last_red_t = s.t
    event = None
    if self.stop_i is None:
      if prev is not None and s.v < STANDSTILL_V <= prev.v:
        self.stop_i = self.n - 1
      elif self.last_red_t is not None and s.t - self.last_red_t > RED_GONE_S and self.red_start_n is not None:
        event = self._red_without_stop()
        self.red_start_n = None
    else:
      if self.move_i is None and s.v > MOVING_V:
        self.move_i = self.n - 1
      stopped_for = (self._at(self.move_i).t if self.move_i is not None else s.t) - self._at(self.stop_i).t
      if (self.move_i is not None and s.t - self._at(self.move_i).t >= AFTER_S) or stopped_for > STOPPED_MAX_S:
        event = self._stop()
        self.stop_i = self.move_i = None
        self.red_start_n = None
        self.last_red_t = None if not s.red else self.last_red_t
    if event is not None:
      self.save(event)
    return event

  def _at(self, n: int) -> Sample:
    return self.buf[n - (self.n - len(self.buf))]

  def _first(self) -> int:
    return self.n - len(self.buf)

  def _approach_start(self, end: int) -> int:
    """The last cruising sample (faster than MIN_FROM_V, not slowing) before `end`, within KEEP_S."""
    lo = max(self._first(), end - int(KEEP_S * SAMPLE_HZ))
    j = end
    while j > lo and not (self._at(j - 1).v > MIN_FROM_V and self._at(j - 1).a > CRUISE_A):
      j -= 1
    cruise_end = j
    while j > lo and self._at(j - 1).v > MIN_FROM_V and self._at(j - 1).a > CRUISE_A and \
        self._at(j - 1).v >= self._at(j).v - 0.05 and cruise_end - j < int(4 * SAMPLE_HZ):
      j -= 1  # and a few seconds of the cruise itself (where the driver lets go of the gas)
    return j

  def _stop(self) -> dict | None:
    k = self._approach_start(self.stop_i)
    seg = [self._at(i) for i in range(k, self.n)]
    stop = self.stop_i - k
    if max(x.v for x in seg[:stop + 1]) < MIN_FROM_V:
      return None  # a creep, not a stop
    red_seen = any(x.red for x in seg)
    lead = seg[stop].lead_d
    lead_close = lead is not None and lead < LEAD_CLOSE
    if not red_seen and lead_close:
      return None  # stop-and-go behind a car: nothing to learn about lights
    end = self.move_i if self.move_i is not None else self.n - 1
    # while stopped, one sample a second is plenty (the approach and the move-off keep all of theirs)
    keep = [i for i, x in enumerate(seg) if not (stop < i < end - k and x.v < STANDSTILL_V) or (i - stop) % SAMPLE_HZ == 0]
    seg = [seg[i] for i in keep]
    return self._event('stop', seg, stop, red_seen, lead_close,
                       stopped_s=round(self._at(end).t - self._at(self.stop_i).t, 1), moved_off=self.move_i is not None)

  def _red_without_stop(self) -> dict | None:
    self.red_start_n = max(self.red_start_n, self._first())  # a red seen longer ago than the samples kept
    k = self._approach_start(self.red_start_n)
    seg = [self._at(i) for i in range(k, self.n)]
    v0 = max(x.v for x in seg[:max(1, self.red_start_n - k + 1)])
    if v0 < MIN_FROM_V:
      return None
    lo = min(range(len(seg)), key=lambda i: seg[i].v)
    kind = 'slowdown' if seg[lo].v < SLOW_SHARE * v0 else 'no_slowdown'
    if kind == 'no_slowdown':
      seg = seg[::4]  # the detector's miss: a coarser record is enough
    return self._event(kind, seg, lo if kind == 'slowdown' else None, True,
                       any(x.lead_d is not None and x.lead_d < LEAD_CLOSE for x in seg))

  def _event(self, kind: str, seg: list[Sample], stop: int | None, red_seen: bool, lead_close: bool, **extra) -> dict:
    odo = [0.0]
    for p, q in zip(seg, seg[1:], strict=False):
      odo.append(odo[-1] + q.v * (q.t - p.t))
    ref = odo[stop] if stop is not None else 0.0
    rows = [[round(x.t - seg[0].t, 2), round(x.v, 2), round(x.a, 3), round(o - ref, 2), _r(x.model_a), _r(x.sent_a),
             _r(x.stop_x, 1), _r(x.min_v, 2), _r(x.min_x, 1), _r(x.lead_d, 1), int(x.red), int(x.engaged), int(x.gas),
             int(x.brake)] for x, o in zip(seg, odo, strict=True)]
    upto = seg[:stop + 1] if stop is not None else seg
    braking = [x for x in upto if x.a < CRUISE_A] or upto
    eng = sum(x.engaged and not x.gas and not x.brake for x in braking) / len(braking)
    first_red = next((i for i, x in enumerate(seg) if x.red), None)
    ev = {'time': round(time.time()), 'kind': kind,  # noqa: TID251
          'driver': 'openpilot' if eng > 0.95 else ('driver' if eng < 0.05 else 'mixed'),
          'from_mph': round(max(x.v for x in upto) * MPH, 1), 'min_mph': round(min(x.v for x in upto) * MPH, 1),
          'peak_a': round(min(x.a for x in upto), 2), 'red_seen': red_seen, 'lead_close': lead_close,
          'red_first_m': round(odo[first_red] - ref, 1) if first_red is not None and stop is not None else None,
          'cols': COLS, 'rows': rows, **extra}
    try:
      ev.update(self.context() or {})
    except Exception:
      pass
    return ev

  # ------------------------------------------------------------ files
  def save(self, ev: dict) -> None:
    try:
      self.out_dir.mkdir(parents=True, exist_ok=True)
      with open(self.out_dir / time.strftime('%Y-%m-%d.jsonl'), 'a') as f:
        f.write(json.dumps(ev) + '\n')
      self.saved += 1
      for old in sorted(self.out_dir.glob('*.jsonl'))[:-MAX_FILES]:
        old.unlink(missing_ok=True)
    except OSError:
      return  # a full disk: the drive goes on
    if driver_stops([ev]) and self.learn():
      try:
        train(self.out_dir)
      except Exception:
        pass  # learning never gets in the way of recording


def _r(x: float | None, n: int = 3) -> float | None:
  return None if x is None else round(x, n)


def load(out_dir: Path = OUT_DIR) -> list[dict]:
  evs = []
  for p in sorted(out_dir.glob('*.jsonl')):
    try:
      evs += [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
      continue
  return evs


def report(evs: list[dict], n: int | None = None) -> str:
  if not evs:
    return "no red light events saved yet"
  if n is not None:
    e = evs[n - 1]
    c = e['cols']
    out = [f"event {n}: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(e['time']))} {e['kind']}, {e['driver']}, "
           f"from {e['from_mph']} mph to {e['min_mph']}, peak {e['peak_a']} m/s2, red first seen "
           f"{e.get('red_first_m')} m, road {e.get('road') or '?'}, limit {e.get('speed_limit_mph') or '?'}",
           "     t    mph   car_a    odo  model_a  sent_a  red eng gas brk  lead"]
    rows = e['rows']
    for r in rows[::max(1, len(rows) // 40)] + [rows[-1]]:
      d = dict(zip(c, r, strict=True))
      out.append(f"{d['t']:6.1f} {d['v'] * MPH:5.1f} {d['a']:7.2f} {d['odo']:6.1f} {_f(d['model_a']):>8} {_f(d['sent_a']):>7}"
                 f"  {d['red']}   {d['engaged']}   {d['gas']}   {d['brake']}  {_f(d['lead_d'], 0):>5}")
    return '\n'.join(out)
  out = ["  #  when                 kind         who        from mph  to mph  peak   red  lead<30m  stopped s"]
  for k, e in enumerate(evs, 1):
    out.append(f"{k:3d}  {time.strftime('%m-%d %H:%M:%S', time.localtime(e['time']))}       {e['kind']:12} {e['driver']:10} "
               f"{e['from_mph']:8.1f}  {e['min_mph']:6.1f}  {e['peak_a']:5.2f}  {'yes' if e['red_seen'] else 'no ':3}  "
               f"{'yes' if e['lead_close'] else 'no ':8}  {e.get('stopped_s', '-')}")
  return '\n'.join(out)


def driver_stops(evs: list[dict]) -> list[dict]:
  """The driver's own red-light stops, clean: a red seen, no car close ahead, the driver braking all the way."""
  return [e for e in evs if e['kind'] == 'stop' and e['driver'] == 'driver' and e['red_seen'] and not e['lead_close']]


def curve_from(evs: list[dict]):
  """The driver's braking curve (stop_reference.Curve) from their red-light stops, or None with too few."""
  from openpilot.selfdrive.controls.lib import stop_reference as sr
  stops = []
  for e in driver_stops(evs):
    d = [dict(zip(e['cols'], r, strict=True)) for r in e['rows']]
    stop = next(i for i, x in enumerate(d) if x['odo'] >= 0)  # rows up to the stop (odo 0 there)
    gas = [i for i in range(stop) if d[i]['gas']]
    lift = gas[-1] + 1 if gas else 0
    brake = next((i for i in range(lift, stop) if d[i]['brake']), None)
    if brake is None:
      continue
    rows = [[x['t'], x['v'], -x['odo'], x['a'], x['a']] for x in d[lift:stop + 1]]
    stops.append({'cols': ['t', 'v', 'to_stop', 'a', 'sent_a'], 'rows': rows, 'dist_m': -d[brake]['odo']})
  top, sr.TOP_SHARE = sr.TOP_SHARE, 0.0  # the driver's gentle braking from speed is real: keep it
  try:
    return sr.build_curve(stops)
  finally:
    sr.TOP_SHARE = top


def curve_report(evs: list[dict]) -> str:
  c = curve_from(evs)
  n = len(driver_stops(evs))
  if c is None:
    return f"{n} clean driver red-light stops: not enough for a curve yet"
  f = lambda xs: ', '.join(f'{x:g}' for x in (round(float(v), 2) for v in xs))  # noqa: E731
  lines = [f"{c.stops} driver red-light stops used ({n} clean), coast {c.a_coast:.2f} m/s2", "  mph   m out   braking"]
  lines += [f"{v * MPH:5.1f}  {d:6.1f}  {a:+.2f}" for v, d, a in zip(c.v, c.d, c.a, strict=True)]
  lines += ["", "for stop_line_assist.py:", f"_RED_V = [{f(c.v)}]", f"_RED_D = [{f(c.d)}]", f"_RED_A = [{f(c.a)}]",
            f"a_coast={c.a_coast:.2f}, stops={c.stops}"]
  return '\n'.join(lines)


def train(out_dir: Path = OUT_DIR) -> dict | None:
  """Learn the driver's curve from their newest TRAIN_LAST clean red-light stops and save it (CURVE_FILE), if it passes
  the checks; returns what was saved, or None (not enough stops yet, or a curve that doesn't pass: the file is left)."""
  stops = driver_stops(load(out_dir))[-TRAIN_LAST:]
  if len(stops) < TRAIN_MIN:
    return None
  c = curve_from(stops)
  if c is None:
    return None
  data = {'v': [round(float(x), 2) for x in c.v], 'd': [round(float(x), 2) for x in c.d],
          'a': [round(min(max(float(x), -TRAIN_MAX_BRAKE), -TRAIN_MIN_BRAKE), 2) for x in c.a],
          'a_coast': round(float(c.a_coast), 2), 'stops': int(c.stops),
          'time': round(time.time())}  # noqa: TID251
  if curve_problem(data) is not None:
    return None
  out_dir.mkdir(parents=True, exist_ok=True)
  tmp = out_dir / (CURVE_FILE + '.tmp')
  tmp.write_text(json.dumps(data))
  tmp.replace(out_dir / CURVE_FILE)
  return data


def curve_problem(data: dict) -> str | None:
  """Why a learned curve mustn't be used, or None if it's fine."""
  try:
    v, d, a = (list(map(float, data[k])) for k in ('v', 'd', 'a'))
    if not (len(v) == len(d) == len(a) >= 6):
      return 'too few points'
    if int(data.get('stops', 0)) < TRAIN_MIN:
      return f"from {data.get('stops')} stops (needs {TRAIN_MIN})"
    if v[-1] < TRAIN_MIN_TOP_V:
      return f'only up to {v[-1] * MPH:.0f} mph'
    if any(q < p for p, q in zip(v, v[1:], strict=False)) or any(q < p for p, q in zip(d, d[1:], strict=False)):
      return 'not one curve (speed or distance falls)'
    if min(a) < -TRAIN_MAX_BRAKE - 1e-6 or max(a) > -TRAIN_MIN_BRAKE + 1e-6:
      return f'braking {min(a):.2f}..{max(a):.2f} m/s2 outside {-TRAIN_MAX_BRAKE}..{-TRAIN_MIN_BRAKE}'
    if not -1.0 <= float(data.get('a_coast', 0.0)) <= 0.0:
      return 'coast out of range'
  except (KeyError, TypeError, ValueError):
    return 'unreadable'
  return None


def load_driver_curve(path: Path):
  """The learned curve (stop_reference.Curve) from the file, or None (none yet, or it doesn't pass curve_problem)."""
  try:
    data = json.loads(path.read_text())
  except (OSError, ValueError):
    return None
  if curve_problem(data) is not None:
    return None
  import numpy as np
  from openpilot.selfdrive.controls.lib.stop_reference import Curve
  return Curve(np.array(data['v'], float), np.array(data['d'], float), np.array(data['a'], float),
               a_coast=float(data['a_coast']), stops=int(data['stops']))


class DriverCurveWatch:
  """stop_line_assist's view of the learned curve: the file looked at every CURVE_RELOAD_S, read again when it changes."""
  def __init__(self, path: Path = OUT_DIR / CURVE_FILE, clock=time.monotonic):
    self.path, self.clock = path, clock
    self.next_look, self.mtime, self.curve = -1e9, None, None

  def get(self):
    now = self.clock()
    if now >= self.next_look:
      self.next_look = now + CURVE_RELOAD_S
      try:
        mtime = self.path.stat().st_mtime_ns
      except OSError:
        mtime = None
      if mtime != self.mtime:
        self.mtime = mtime
        self.curve = load_driver_curve(self.path) if mtime is not None else None
    return self.curve


def _f(x, n: int = 2) -> str:
  return '-' if x is None else f"{x:.{n}f}"


def main() -> None:
  import numpy as np
  import openpilot.cereal.messaging as messaging
  from openpilot.common.gps import get_gps_location_service
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.controls.lib.stop_recorder import _model_name
  params = Params()
  gps_service = get_gps_location_service(params)
  sm = messaging.SubMaster(['carState', 'modelV2', 'longitudinalPlan', 'selfdriveState', 'radarState', 'carControl',
                            'customReservedRawData2', 'liveMapDataSP', gps_service], poll='carState',
                           ignore_alive=['customReservedRawData2', 'liveMapDataSP', gps_service])
  big = [False]

  def context() -> dict:
    ctx: dict = {'model': _model_name(big[0])}
    g = sm[gps_service]
    if sm.recv_frame[gps_service] > 0 and g.hasFix:
      ctx['gps'] = [round(g.latitude, 5), round(g.longitude, 5)]
    if sm.recv_frame['liveMapDataSP'] > 0:
      m = sm['liveMapDataSP']
      if m.speedLimitValid:
        ctx['speed_limit_mph'] = round(m.speedLimit * MPH)
      if m.roadName:
        ctx['road'] = str(m.roadName)
    return ctx

  learner = [params.get_bool(LEARNER_PARAM)]
  rec = RedLightRecorder(context=context, learn=lambda: learner[0])
  n, red_t = 0, -1e9
  cloudlog.info("redlight_recorder: started")
  while True:
    sm.update()
    n += 1
    try:
      now = sm.logMonoTime['carState'] / 1e9
      if sm.updated['customReservedRawData2'] and parse_red(bytes(sm['customReservedRawData2'])):
        red_t = now
      if n % 500 == 0:  # ~5 s: the switch
        on = params.get_bool(LEARNER_PARAM)
        if on and not learner[0]:  # just turned on: learn from the stops recorded so far
          train(rec.out_dir)
        learner[0] = on
      if n % (100 // SAMPLE_HZ):
        continue
      cs, md, sd, lead = sm['carState'], sm['modelV2'], sm['selfdriveState'], sm['radarState'].leadOne
      big[0] = bool(getattr(md, 'big', False))
      v, x = np.asarray(md.velocity.x), np.asarray(md.position.x)
      stop_x = min_v = min_x = None
      if v.size and v.size == x.size:
        idx = np.nonzero(v < 0.3)[0]
        stop_x = float(x[idx[0]]) if idx.size else None
        m = int(np.argmin(v))
        min_v, min_x = float(v[m]), float(x[m])
      s = Sample(t=now, v=cs.vEgo, a=cs.aEgo, model_a=float(md.action.desiredAcceleration),
                 sent_a=float(sm['longitudinalPlan'].aTarget), stop_x=stop_x, min_v=min_v, min_x=min_x,
                 lead_d=float(lead.dRel) if lead.present else None, red=now - red_t < 1.5,
                 engaged=bool(sd.enabled and sm['carControl'].longActive), gas=bool(cs.gasPressed),
                 brake=bool(cs.brakePressed))
      ev = rec.add(s)
      if ev is not None:
        cloudlog.event("redlight_recorder: saved", kind=ev['kind'], driver=ev['driver'], from_mph=ev['from_mph'])
    except Exception as e:
      cloudlog.warning(f"redlight_recorder: {e}")


if __name__ == "__main__":
  if len(sys.argv) > 1 and sys.argv[1] == '--run':
    main()
  elif len(sys.argv) > 1 and sys.argv[1] == 'curve':
    print(curve_report(load()))
  elif len(sys.argv) > 1 and sys.argv[1] == 'train':
    saved = train()
    have = load_driver_curve(OUT_DIR / CURVE_FILE)
    print(f"learned from {saved['stops']} stops: stop_line_assist uses it within a minute" if saved else
          f"not learned: {len(driver_stops(load()))} clean driver red-light stops (needs {TRAIN_MIN} reaching "
          f"{TRAIN_MIN_TOP_V * MPH:.0f} mph). In use: {'the learned curve' if have else 'the built-in curve'}")
  elif len(sys.argv) > 1:
    print(report(load(), int(sys.argv[1])))
  else:
    print(report(load()))
