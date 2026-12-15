#!/usr/bin/env python3
"""Stop recorder: every clean stop openpilot makes is saved on the comma, to compare how each driving model stops (the
coast, the braking at each speed and distance, the ending) and tune stop-line assist.

A stop counts when openpilot was braking for it in Experimental Mode: from above MIN_FROM_V to a standstill, no lead
car before the stop. Clean stops (no pedal, engaged throughout) and, since Dec 15 2026, the stops where the driver
stepped in: 'driver' says how ('brake', 'gas' or 'brake+gas'; None for a clean stop) and 'driver_t' when (s before the
stop). Those are what a model's profile gets tuned from (model_profiles.py), and they fill its learning bar
(learning.py). Each is saved with the model that drove, whether it
was a stop sign (the car's sign camera) or a light / line (the model planned the stop), and, every SAMPLE_HZ, from
where the model first planned to slow (the coast) to the stop: speed, distance left to where it stopped, the car's
braking, what the model asked for, what was sent (with the assist) and the model's own stop point.

  /data/stop_ref/stops.jsonl     one stop a line (the newest MAX_STOPS)

  python3 -m openpilot.selfdrive.controls.lib.stop_recorder          the stops saved, by model
  python3 -m openpilot.selfdrive.controls.lib.stop_recorder 12       stop 12 in detail
"""
import json
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path

OUT = Path('/data/stop_ref/stops.jsonl')
MAX_STOPS = 500
SAMPLE_HZ = 20  # carState comes 100 times a second: every 5th
KEEP_S = 30.0  # s of samples kept: the coast and the braking before a stop
STANDSTILL_V = 0.15  # m/s
MIN_FROM_V = 3.0  # m/s (~7 mph): a stop from at least this fast
BRAKING_A = -0.25  # m/s2: firmer than this is braking, softer is cruising or coasting
COAST_RATIO = 0.8  # the model plans to slow when its slowest planned speed is under this share of ours
LEAD_CLEARANCE = 5.0  # m: a lead within the stop + this means the stop was for the lead
TSR_VERSION, TSR_STOP = 2, 121  # the car's sign camera (honda_objectd): a stop sign
MPH = 2.23694


@dataclass
class Sample:
  t: float
  v: float  # m/s
  a: float  # the car's acceleration
  model_a: float | None  # what the model asked for
  sent_a: float | None  # what was sent, with the assist (longitudinalPlan.aTarget)
  stop_x: float | None  # the model's planned stop point (m ahead), if it plans one
  min_v: float | None  # the model's slowest planned speed ...
  min_x: float | None  # ... and where
  clean: bool  # openpilot driving in Experimental Mode, no pedals
  lead_d: float | None  # a lead car this far ahead, if any
  sign: bool  # the car's sign camera sees a stop sign
  brake: bool = False  # the driver's brake pedal
  gas: bool = False  # the driver's gas pedal


class StopRecorder:
  def __init__(self, out: Path = OUT, model_name=lambda: ''):
    self.out = out
    self.model_name = model_name
    self.buf: deque[Sample] = deque(maxlen=int(KEEP_S * SAMPLE_HZ))
    self.saved = 0

  def add(self, s: Sample) -> dict | None:
    """One sample; returns the stop saved, if this one ends a clean stop."""
    prev = self.buf[-1] if self.buf else None
    self.buf.append(s)
    if prev is None or not (s.v < STANDSTILL_V <= prev.v):
      return None
    stop = self.make_stop(list(self.buf))
    if stop is not None:
      self.save(stop)
    return stop

  def make_stop(self, b: list[Sample]) -> dict | None:
    i = len(b) - 1
    j = i  # where the braking started: walk back over the braking (and any crawl) to the last cruising sample
    while j > 0 and b[j - 1].v >= STANDSTILL_V and not (b[j - 1].v > MIN_FROM_V and b[j - 1].a > BRAKING_A):
      j -= 1
    if b[j].v <= MIN_FROM_V:
      return None
    k = j  # where the coast started: back while the model was already planning to slow (and openpilot drove: the
    # coast starts when the driver lets go of the gas)
    while k > 0 and b[k - 1].clean and b[k - 1].v >= STANDSTILL_V and b[k - 1].min_v is not None and \
        b[k - 1].min_v < COAST_RATIO * b[k - 1].v:
      k -= 1
    seg = b[k:i + 1]
    # openpilot drove it until the driver stepped in (if they did): clean up to the first pedal, then anything
    first = next((n for n, x in enumerate(seg) if not x.clean), None)
    if first is not None and not (seg[first].brake or seg[first].gas):
      return None  # openpilot was off (or not in Experimental Mode) with no pedal: not its stop
    if first is not None and first <= 0:
      return None
    pedals = seg[first:] if first is not None else []
    how = '+'.join(p for p, on in (('brake', any(x.brake for x in pedals)), ('gas', any(x.gas for x in pedals))) if on)
    left = [0.0] * len(seg)  # metres to where it stopped
    for n in range(len(seg) - 2, -1, -1):
      left[n] = left[n + 1] + seg[n + 1].v * (seg[n + 1].t - seg[n].t)
    if any(x.lead_d is not None and x.lead_d < d + LEAD_CLEARANCE for x, d in zip(seg, left, strict=True)):
      return None
    kind = 'sign' if any(x.sign for x in seg) else 'light'
    rows = [[round(x.t - seg[-1].t, 2), round(x.v, 2), round(d, 2), round(x.a, 3), _r(x.model_a), _r(x.sent_a),
             _r(x.stop_x, 1)] for x, d in zip(seg, left, strict=True)]
    return {'time': round(time.time()), 'model': self.model_name(), 'kind': kind,  # noqa: TID251
            'driver': how or None, 'driver_t': round(seg[first].t - seg[-1].t, 2) if first is not None else None,
            'from_mph': round(b[j].v * MPH, 1), 'dist_m': round(left[j - k], 1), 'brake_s': round(seg[-1].t - b[j].t, 1),
            'coast_s': round(b[j].t - seg[0].t, 1), 'peak_a': round(min(x.a for x in seg), 2),
            'cols': ['t', 'v', 'to_stop', 'a', 'model_a', 'sent_a', 'model_stop_x'], 'rows': rows}

  def save(self, stop: dict) -> None:
    try:
      self.out.parent.mkdir(parents=True, exist_ok=True)
      lines = self.out.read_text().splitlines() if self.out.exists() else []
      lines = (lines + [json.dumps(stop)])[-MAX_STOPS:]
      self.out.write_text('\n'.join(lines) + '\n')
      self.saved += 1
    except OSError:
      pass


def _r(x: float | None, n: int = 3) -> float | None:
  return None if x is None else round(x, n)


def load(out: Path = OUT) -> list[dict]:
  try:
    return [json.loads(line) for line in out.read_text().splitlines() if line.strip()]
  except (OSError, ValueError):
    return []


def share(stop: dict) -> tuple[float, float]:
  """(model's share, assist's share) of the braking over the stop."""
  model = assist = 0.0
  for _t, _v, _d, _a, ma, sa, _x in stop['rows']:
    if ma is None or sa is None:
      continue
    model += max(0.0, -ma)
    assist += max(0.0, ma - sa)
  total = model + assist
  return (model / total, assist / total) if total > 0 else (1.0, 0.0)


def report(stops: list[dict], n: int | None = None) -> str:
  if not stops:
    return "no stops saved yet"
  if n is not None:
    s = stops[n - 1]
    out = [f"stop {n}: {s['model']}, {s['kind']}, from {s['from_mph']} mph, {s['dist_m']} m, coast {s['coast_s']} s, "
           f"braking {s['brake_s']} s, peak {s['peak_a']}",
           "    mph  to_stop   car_a  model_a  sent_a   added  model_stop   (added: the assist, and the set speed's limit)"]
    rows = s['rows']
    for r in rows[::max(1, len(rows) // 30)] + [rows[-1]]:
      _t, v, d, a, ma, sa, x = r
      add = (sa - ma) if ma is not None and sa is not None else None
      out.append(f"  {v * MPH:5.1f} {d:8.1f} {a:7.2f} {_f(ma):>7} {_f(sa):>7} {_f(add):>7} {_f(x, 1):>10}")
    return '\n'.join(out)
  out = ["  #  model                                  kind   from mph  dist m  coast s  peak  model/assist  driver"]
  for k, s in enumerate(stops, 1):
    m, a = share(s)
    out.append(f"{k:3d}  {s['model'][:37]:37}  {s['kind']:5}  {s['from_mph']:8.1f}  {s['dist_m']:6.1f}  {s['coast_s']:7.1f}  "
               f"{s['peak_a']:5.2f}  {m:.0%}/{a:.0%}  {s.get('driver') or ''}")
  return '\n'.join(out)


def _f(x, n: int = 2) -> str:
  return '-' if x is None else f"{x:.{n}f}"


def _model_name(big: bool) -> str:
  try:
    from openpilot.sunnypilot.models.helpers import get_active_bundle
    bundle = get_active_bundle(chestnut=big)
    if not bundle:
      return 'default big model' if big else 'default model'
    from openpilot.selfdrive.controls.lib.model_profiles import stops_name
    return stops_name(bundle.internalName, bundle.displayName)  # a model the same as another: that one's stops
  except Exception:
    return ''


def main() -> None:
  import numpy as np
  import openpilot.cereal.messaging as messaging
  from openpilot.common.swaglog import cloudlog
  sm = messaging.SubMaster(['carState', 'modelV2', 'longitudinalPlan', 'selfdriveState', 'radarState',
                            'customReservedRawData1'], poll='carState')
  big = [False]
  rec = StopRecorder(model_name=lambda: _model_name(big[0]))
  n, sign_t = 0, -1e9
  while True:
    sm.update()
    n += 1
    try:
      now = sm.logMonoTime['carState'] / 1e9
      if sm.updated['customReservedRawData1']:
        raw = bytes(sm['customReservedRawData1'])
        if len(raw) >= 2 and raw[0] == TSR_VERSION and raw[1] == TSR_STOP:
          sign_t = now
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
                 clean=bool(sd.enabled and sd.experimentalMode and not cs.gasPressed and not cs.brakePressed),
                 lead_d=float(lead.dRel) if lead.present else None, sign=now - sign_t < 3.0,
                 brake=bool(cs.brakePressed), gas=bool(cs.gasPressed))
      stop = rec.add(s)
      if stop is not None:
        cloudlog.event("stop_recorder: saved a stop", model=stop['model'], kind=stop['kind'], from_mph=stop['from_mph'])
    except Exception as e:
      cloudlog.warning(f"stop_recorder: {e}")


if __name__ == "__main__":
  if len(sys.argv) > 1 and sys.argv[1] != '--run':
    print(report(load(), int(sys.argv[1])))
  elif len(sys.argv) > 1:
    main()
  else:
    print(report(load()))
