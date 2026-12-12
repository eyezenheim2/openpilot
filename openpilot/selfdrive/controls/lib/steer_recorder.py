#!/usr/bin/env python3
"""Steering recorder: every time the driver takes the wheel in a bend and lets go, saved on the comma, so we can see
what the wheel did afterwards (stayed, sprang back out of the turn, or overshot past center) and tune planted steering's
release hold (latcontrol_pid.ReleaseHold) from real drives.

An event is the driver pressing the wheel (one press, or several close together: re-grabs within AFTER_S) while
openpilot steers, from PRE_S before the first press to AFTER_S after the last let-go, SAMPLE_HZ times a second:
speed, the wheel's angle and rate, the angle the model asked for, the angle openpilot actually steered to (the release
hold's target shows here: it differs from the model's after a let-go), openpilot's torque (share of its maximum), the
driver's torque, pressed, openpilot steering. Only events in a bend (the wheel MIN_ANGLE or more off center) or where
the wheel moved MOVE_DEG or more after a let-go are kept: straight-road lane nudges aren't.

Each let-go is summed up in 'releases': the wheel, the model's and the target angle at that moment, whether the driver
was helping into the turn, how far the wheel moved in the next RELEASE_LOOK_S (out of the turn is negative, into it
positive), whether it swung past center, whether the release hold was holding, and how soon the driver grabbed it
again. Tagged with GPS, the map's road name and speed limit when there is one, planted steering on or off and the model.

  /data/media/0/steer_rec/YYYY-MM-DD.jsonl    one event a line, kept on the comma, never uploaded

  python3 -m openpilot.selfdrive.controls.lib.steer_recorder              the events saved
  python3 -m openpilot.selfdrive.controls.lib.steer_recorder 12           event 12 in detail
"""
import json
import math
import sys
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

OUT_DIR = Path('/data/media/0/steer_rec')
MAX_FILES = 60  # days kept: the oldest go first
SAMPLE_HZ = 50  # carState comes 100 times a second: every 2nd (a spring back takes a few tenths of a second)
PRE_S = 1.5  # s kept before the first press
AFTER_S = 3.0  # s after the last let-go; a press again within this is the same event (a re-grab)
MAX_EVENT_S = 40.0  # s: a longer event keeps its last MAX_EVENT_S (a long manual stretch)
MIN_V = 2.0  # m/s: moving
MIN_PRESS_S = 0.2  # s: a shorter press is a brush (not counted as a press of its own)
MIN_ANGLE = 10.0  # deg: a bend (ReleaseHold's RELEASE_MIN_ANGLE)
MOVE_DEG = 5.0  # deg the wheel moved after a let-go: kept even off a bend
RELEASE_LOOK_S = 2.0  # s after a let-go summed up
CENTER_DEG = 3.0  # deg past center the other way: swung past center
HOLD_DEG = 2.0  # deg between the target and the model's angle after a let-go: the release hold was holding
MPH = 2.23694
COLS = ['t', 'v', 'wheel', 'rate', 'model', 'target', 'out', 'drv', 'pressed', 'lat']


@dataclass
class Sample:
  t: float  # s (monotonic)
  v: float  # m/s
  wheel: float  # deg
  rate: float  # deg/s
  model: float  # deg: the angle the model asked for (pidState.steeringAngleDesiredDeg)
  target: float  # deg: the angle openpilot steered to (wheel + pidState.angleError)
  out: float  # openpilot's torque, share of its maximum (-1..1)
  drv: float  # the driver's torque (the car's units)
  pressed: bool
  lat: bool  # openpilot steering


class SteerRecorder:
  def __init__(self, out_dir: Path = OUT_DIR, context=dict):
    self.out_dir = out_dir
    self.context = context  # -> {'model', 'planted', 'gps', 'speed_limit_mph', 'road'}: filled in when saved
    self.pre: deque[Sample] = deque(maxlen=int(PRE_S * SAMPLE_HZ))
    self.seg: deque[Sample] | None = None  # the event being recorded
    self.last_press_t = -1e9
    self.press_t: float | None = None  # this press started
    self.saved = 0

  def add(self, s: Sample) -> dict | None:
    """One sample; returns the event saved, if this one ends one."""
    pressing = s.pressed and s.lat and s.v > MIN_V
    if pressing:
      self.press_t = s.t if self.press_t is None else self.press_t
      if self.seg is None and s.t - self.press_t >= MIN_PRESS_S:  # a real press: an event starts (with what led up)
        self.seg = deque(self.pre, maxlen=int(MAX_EVENT_S * SAMPLE_HZ))
      self.last_press_t = s.t
    else:
      self.press_t = None
    if self.seg is None:
      self.pre.append(s)
      return None
    self.seg.append(s)
    if pressing or s.t - self.last_press_t < AFTER_S:
      return None
    seg, self.seg = list(self.seg), None
    self.pre.clear()
    ev = self._event(seg)
    if ev is not None:
      self.save(ev)
    return ev

  # ------------------------------------------------------------ events
  @staticmethod
  def _releases(seg: list[Sample]) -> list[dict]:
    out = []
    for i in range(1, len(seg)):
      p, s = seg[i - 1], seg[i]
      if not (p.pressed and not s.pressed and s.lat):
        continue
      j = i - 1
      while j > 0 and seg[j - 1].pressed:
        j -= 1
      held_s = p.t - seg[j].t
      if held_s < MIN_PRESS_S:
        continue
      turn = math.copysign(1., p.wheel) if abs(p.wheel) >= MIN_ANGLE else 0.
      helped = sum(x.drv for x in seg[j:i]) / (i - j)
      after = []
      regrab = None
      for x in seg[i:]:
        if x.t - p.t > RELEASE_LOOK_S:
          break
        if x.pressed:
          regrab = round(x.t - p.t, 2)
          break
        after.append(x)
      far = max(after, key=lambda x: abs(x.wheel - p.wheel)) if after else p
      side = turn or (math.copysign(1., p.wheel) if p.wheel else 1.)
      out.append({
        't': round(p.t - seg[0].t, 2), 'mph': round(p.v * MPH, 1), 'held_s': round(held_s, 2),
        'wheel': round(p.wheel, 1), 'model': round(p.model, 1), 'target': round(after[0].target if after else p.target, 1),
        'helping': bool(turn and helped * turn > 0),  # the driver's torque into the turn
        'moved': round((far.wheel - p.wheel) * side, 1),  # in the next RELEASE_LOOK_S: < 0 out of the turn
        'past_center': bool(abs(p.wheel) >= CENTER_DEG and any(x.wheel * side < -CENTER_DEG for x in after)),
        'holding': any(abs(x.target - x.model) > HOLD_DEG for x in after[:SAMPLE_HZ // 2]),  # the release hold
        'regrab_s': regrab,
      })
    return out

  def _event(self, seg: list[Sample]) -> dict | None:
    rels = self._releases(seg)
    in_bend = max(abs(x.wheel) for x in seg) >= MIN_ANGLE
    if not rels or not (in_bend or any(abs(r['moved']) >= MOVE_DEG for r in rels)):
      return None
    t0 = seg[0].t
    rows = [[round(x.t - t0, 2), round(x.v, 2), round(x.wheel, 1), round(x.rate, 1), round(x.model, 1), round(x.target, 1),
             round(x.out, 3), round(x.drv), int(x.pressed), int(x.lat)] for x in seg]
    ev = {'time': round(time.time()), 'mph': round(max(x.v for x in seg) * MPH, 1),  # noqa: TID251
          'max_wheel': round(max((x.wheel for x in seg), key=abs), 1), 'releases': rels, 'cols': COLS, 'rows': rows}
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
      pass  # a full disk: the drive goes on


def load(out_dir: Path = OUT_DIR) -> list[dict]:
  evs = []
  for p in sorted(out_dir.glob('*.jsonl')):
    try:
      evs += [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
      continue
  return evs


def _release_line(r: dict) -> str:
  flags = ('  helping' if r['helping'] else '') + ('  PAST CENTER' if r['past_center'] else '') + \
    ('  held' if r['holding'] else '') + (f"  re-grab {r['regrab_s']} s" if r['regrab_s'] is not None else '')
  return (f"  let go at {r['t']:5.1f} s  {r['mph']:4.1f} mph  wheel {r['wheel']:6.1f}  model {r['model']:6.1f}  " +
          f"target {r['target']:6.1f}  moved {r['moved']:+6.1f}{flags}")


def report(evs: list[dict], n: int | None = None) -> str:
  if n is not None:
    if not 0 <= n < len(evs):
      return f"no event {n} ({len(evs)} saved)"
    ev = evs[n]
    when = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ev['time']))
    lines = [f"event {n}: {when}  up to {ev['mph']} mph  {ev.get('road', '')}  planted {'on' if ev.get('planted') else 'off'}"]
    lines += [_release_line(r) for r in ev['releases']]
    lines.append('    ' + '  '.join(f"{c:>7}" for c in ev['cols']))
    lines += ['    ' + '  '.join(f"{v:>7}" for v in row) for row in ev['rows'][::5]]  # every 0.1 s
    return '\n'.join(lines)
  rels = [r for ev in evs for r in ev['releases']]
  back = sum(r['moved'] <= -MOVE_DEG for r in rels)
  past = sum(r['past_center'] for r in rels)
  held = sum(r['holding'] for r in rels)
  lines = [f"{len(evs)} events, {len(rels)} let-gos: {back} sprang back {MOVE_DEG:.0f} deg or more out of the turn, " +
           f"{past} swung past center, {held} held"]
  for i, ev in enumerate(evs):
    worst = min(r['moved'] for r in ev['releases'])
    when = time.strftime('%m-%d %H:%M', time.localtime(ev['time']))
    flag = '  PAST CENTER' if any(r['past_center'] for r in ev['releases']) else ''
    lines.append(f"{i:3d}  {when}  {ev['mph']:4.1f} mph  wheel up to {ev['max_wheel']:6.1f}  " +
                 f"{len(ev['releases'])} let-go(s), worst moved {worst:+6.1f}{flag}  {ev.get('road', '')}")
  return '\n'.join(lines)


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.gps import get_gps_location_service
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.controls.lib.stop_recorder import _model_name
  params = Params()
  gps_service = get_gps_location_service(params)
  sm = messaging.SubMaster(['carState', 'controlsState', 'carControl', 'modelV2', 'liveMapDataSP', gps_service],
                           poll='carState', ignore_alive=['liveMapDataSP', gps_service])
  planted = [params.get_bool('PlantedSteering')]

  def context() -> dict:
    ctx: dict = {'model': _model_name(bool(getattr(sm['modelV2'], 'big', False))), 'planted': planted[0]}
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

  rec = SteerRecorder(context=context)
  n = 0
  cloudlog.info("steer_recorder: started")
  while True:
    sm.update()
    n += 1
    try:
      if n % 500 == 0:  # ~5 s
        planted[0] = params.get_bool('PlantedSteering')
      if n % (100 // SAMPLE_HZ):
        continue
      cs = sm['carState']
      lcs = sm['controlsState'].lateralControlState
      pid = lcs.pidState if lcs.which() == 'pidState' else None
      model = float(pid.steeringAngleDesiredDeg) if pid is not None else float(cs.steeringAngleDeg)
      target = float(cs.steeringAngleDeg + pid.angleError) if pid is not None else model
      s = Sample(t=sm.logMonoTime['carState'] / 1e9, v=cs.vEgo, wheel=cs.steeringAngleDeg, rate=cs.steeringRateDeg,
                 model=model, target=target, out=float(pid.output) if pid is not None else 0.0,
                 drv=float(cs.steeringTorque), pressed=bool(cs.steeringPressed), lat=bool(sm['carControl'].latActive))
      ev = rec.add(s)
      if ev is not None:
        worst = min(ev['releases'], key=lambda r: r['moved'])
        cloudlog.event("steer_recorder: saved", let_gos=len(ev['releases']), worst_moved=worst['moved'])
    except Exception as e:
      cloudlog.warning(f"steer_recorder: {e}")


if __name__ == "__main__":
  if len(sys.argv) > 1 and sys.argv[1] == '--run':
    main()
  elif len(sys.argv) > 1:
    print(report(load(), int(sys.argv[1])))
  else:
    print(report(load()))
