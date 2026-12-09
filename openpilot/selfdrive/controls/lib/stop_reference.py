"""Stop reference: make every driving model stop like the reference model (Fairy Tale + stop-line assist).

The stop recorder (stop_recorder.py) saves each clean stop: speed, distance left to where the car stopped (on the
line) and what was sent to the car, from the coast to the stop. From the reference model's stops this builds, for each
kind of stop (light / line, stop sign), the reference as two curves over speed:
  d_ref(v)  how far from the stop the reference was at speed v while braking
  a_ref(v)  how hard it braked there (what was sent, the assist included)
plus how it coasted before braking (a_coast).

With another model, stop-line assist steers that model's stops onto these curves (match_accel): at speed v with d
metres left,
  r = d_ref(v) / d
  r >= 1  behind the reference (less room): proportionally firmer, a_ref(v) * r (the physics of stopping in less room)
  r < 1   ahead of it (more room than the reference had): coast like the reference did, blending into its braking as
          the car reaches its curve (R_COAST..1), so the brake comes in where Fairy Tale's did
On the last ~7 mph the reference's own gentle ending is followed (never softer than TAIL_MIN of it).

Files (on the comma, next to the stops):
  /data/stop_ref/stops.jsonl      the recorder's stops
  /data/stop_ref/reference.json   optional: {"model": "<display name>", "enabled": true, "offsets": {"<model>": m}}
    model    the reference (default: Fairy Tale: the Fairy Tale with the most saved stops, else DEFAULT_MODEL).
             Stops saved with any other model (a drive on another one) never become the reference.
    enabled  false: every model stops its own way (the assist as before)
    offsets  metres short of a model's own stop point to aim (a model that stops past the line: e.g. 2.5)
"""
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

DIR = Path('/data/stop_ref')
STOPS = DIR / 'stops.jsonl'
CONFIG = DIR / 'reference.json'
# Fairy Tale + the assist: the stops the driver collects as right (coast, then brake). Always the reference unless
# reference.json says otherwise, so a drive on another model can never make its stops the reference.
DEFAULT_MODEL = 'Fairy Tale Model v1.1 (November 20, 2026)'
RELOAD_S = 60.0  # s between looks at the files
V_STEP = 0.5  # m/s: the curves' bins
MIN_BIN_SAMPLES = 2
S_COAST = 0.85  # coast while slower than this share (squared) of the reference's speed at the same distance; the
                # braking blends in up to 1
TAIL_V = 3.0  # m/s (~7 mph): the reference's own ending below this
TAIL_MIN = 0.7  # share of the reference's ending braking kept on the tail even with spare room (no creeping in)
A_COAST_DEFAULT = -0.15  # m/s2
MAX_R = 2.0  # never more than twice the reference's braking for being behind it (the assist's floor still applies)
TOP_SHARE = 0.6
RAMP_S = 1.0  # s: each stop's first second of braking (the brake coming in) is left out of the curves: the coast
              # blend and the assist's jerk limit make that ramp, and the curves hold the braking once it's in


@dataclass
class Curve:
  v: np.ndarray  # bin centres (m/s)
  d: np.ndarray  # distance to the stop (m), rising with v
  a: np.ndarray  # braking sent (m/s2, negative)
  a_coast: float = A_COAST_DEFAULT
  stops: int = 0

  def v_at(self, d: float) -> float:
    """The reference's speed d metres from the stop (the curves read the other way)."""
    if d <= self.d[-1]:
      return float(np.interp(d, self.d, self.v))
    k = int(np.argmin(self.a))
    a_pk = min(float(self.a[k]), -0.5)
    return float(np.sqrt(self.v[k] ** 2 + 2.0 * -a_pk * max(d - self.d[k], 0.0)))

  @property
  def peak(self) -> float:
    """The reference's firmest braking (positive m/s2)."""
    return float(-self.a.min())

  def at(self, v: float) -> tuple[float, float]:
    """(d_ref, a_ref) at speed v; above the fastest reference speed, its firmest braking held (until there are
    reference stops from faster)."""
    if v <= self.v[-1]:
      return float(np.interp(v, self.v, self.d)), float(np.interp(v, self.v, self.a))
    k = int(np.argmin(self.a))
    a_pk = min(float(self.a[k]), -0.5)
    d = self.d[k] + (v * v - self.v[k] ** 2) / (2.0 * -a_pk)
    return float(max(d, self.d[-1])), a_pk


def build_curve(stops: list[dict]) -> Curve | None:
  """The reference curves from its saved stops (all of one kind)."""
  vs, ds, as_, coast = [], [], [], []
  for s in stops:
    cols = s.get('cols', [])
    try:
      it, iv, idd, ia, isa = (cols.index(c) for c in ('t', 'v', 'to_stop', 'a', 'sent_a'))
    except ValueError:
      continue
    brake_d = float(s.get('dist_m', 1e9))
    t0 = next((r[it] for r in s['rows'] if r[idd] <= brake_d + 0.5), None)
    for r in s['rows']:
      v, d = r[iv], r[idd]
      a = r[isa] if r[isa] is not None else r[ia]
      if d > brake_d + 0.5:
        coast.append(a)
      elif v > 0.2 and t0 is not None and r[it] >= t0 + RAMP_S:
        vs.append(v)
        ds.append(d)
        as_.append(a)
  if len(vs) < 10:
    return None
  vs, ds, as_ = np.array(vs), np.array(ds), np.array(as_)
  edges = np.arange(0.0, vs.max() + V_STEP, V_STEP)
  cv, cd, ca = [0.0], [0.0], [None]
  for lo in edges:
    m = (vs >= lo) & (vs < lo + V_STEP)
    if m.sum() >= MIN_BIN_SAMPLES:
      cv.append(lo + V_STEP / 2)
      cd.append(float(np.median(ds[m])))
      ca.append(float(np.median(as_[m])))
  if len(cv) < 4:
    return None
  ca[0] = ca[1]
  # the fastest bins come from few stops and can still be gentle (a late sign, braking only coming in): from the top
  # down, drop bins braking under TOP_SHARE of the firmest, and extrapolate at the firmest instead (Curve.at)
  firmest = min(ca[1:])
  while len(cv) > 4 and ca[-1] > TOP_SHARE * firmest:
    cv, cd, ca = cv[:-1], cd[:-1], ca[:-1]
  cd = np.maximum.accumulate(np.array(cd))  # further out the faster: one curve
  ca = np.convolve(np.pad(np.array(ca), 1, mode='edge'), np.ones(3) / 3, mode='valid')  # light smoothing
  a_coast = float(np.median(coast)) if coast else A_COAST_DEFAULT
  return Curve(np.array(cv), cd, np.minimum(ca, -0.05), min(a_coast, 0.0), len(stops))


def match_accel(curve: Curve, v: float, d: float) -> float:
  """The acceleration that puts this stop on the reference: v m/s with d metres left to the stop.

  s = (v / v_ref(d))^2, how fast we are against the reference at this distance (squared: braking scales with it).
  s >= 1: on or behind the reference: its braking there, times s (firmer the further behind)
  s < 1:  more room than it had: coast like it did, the braking blending in from S_COAST, so the brake comes in where
          Fairy Tale's did and then holds its braking (not a long gentle brake from far out)
  On the last ~7 mph the reference's ending is followed, never softer than TAIL_MIN of it (no creeping in)."""
  d = max(d, 0.3)
  v_r = curve.v_at(d)
  a_r = curve.at(v_r)[1]
  s = (v / max(v_r, 0.3)) ** 2
  if v <= TAIL_V:
    return a_r * float(np.clip(s, TAIL_MIN, MAX_R))
  if s >= 1.0:
    return a_r * min(s, MAX_R)
  w = float(np.clip((s - S_COAST) / (1.0 - S_COAST), 0.0, 1.0))
  return curve.a_coast + w * (a_r * s - curve.a_coast)


@dataclass
class Reference:
  model: str = ''
  enabled: bool = True
  offsets: dict = field(default_factory=dict)
  curves: dict = field(default_factory=dict)  # kind -> Curve

  def curve(self, kind: str) -> Curve | None:
    return self.curves.get(kind) or self.curves.get('light' if kind == 'sign' else 'sign')

  def offset(self, model: str) -> float:
    try:
      return float(self.offsets.get(model, 0.0))
    except (TypeError, ValueError):
      return 0.0


def _read_stops(path: Path) -> list[dict]:
  out = []
  try:
    for line in path.read_text().splitlines():
      if line.strip():
        try:
          out.append(json.loads(line))
        except ValueError:
          continue  # a line cut short (power off mid-write): the rest still count
  except OSError:
    pass
  return out


def _is_fairy_tale(model: str) -> bool:
  return 'fairy tale' in model.lower()


def load_reference(stops_path: Path = STOPS, config_path: Path = CONFIG) -> Reference:
  """The reference: the configured model, else Fairy Tale (the one with the most saved stops, else DEFAULT_MODEL),
  its curves from its own saved stops. Until it has some, there are none: every model stops its own way."""
  try:
    cfg = json.loads(config_path.read_text())
  except (OSError, ValueError):
    cfg = {}
  stops = _read_stops(stops_path)
  counts: dict[str, int] = {}
  for s in stops:
    m = s.get('model', '')
    if _is_fairy_tale(m):
      counts[m] = counts.get(m, 0) + 1
  model = cfg.get('model') or (max(counts, key=lambda k: counts[k]) if counts else DEFAULT_MODEL)
  ref = Reference(model=model, enabled=bool(cfg.get('enabled', True)), offsets=cfg.get('offsets', {}) or {})
  own = [s for s in stops if s.get('model') == model]
  for kind in ('light', 'sign'):
    c = build_curve([s for s in own if s.get('kind') == kind])
    if c is not None:
      ref.curves[kind] = c
  return ref


def active_model_name(params, big: bool) -> str:
  """The driving model's display name, as the stop recorder saves it."""
  try:
    from openpilot.sunnypilot.models.helpers import get_active_bundle
    bundle = get_active_bundle(params, chestnut=big)
    return bundle.displayName if bundle else ('default big model' if big else 'default model')
  except Exception:
    return ''


class ReferenceWatch:
  """The reference, reloaded when the files change (looked at every RELOAD_S)."""
  def __init__(self, stops_path: Path = STOPS, config_path: Path = CONFIG, clock=time.monotonic):
    self.stops_path, self.config_path, self.clock = stops_path, config_path, clock
    self.ref = Reference(enabled=False)
    self._stamp = None
    self._next = -1e9

  def get(self) -> Reference:
    now = self.clock()
    if now >= self._next:
      self._next = now + RELOAD_S
      stamp = tuple(p.stat().st_mtime if p.exists() else 0 for p in (self.stops_path, self.config_path))
      if stamp != self._stamp:
        self._stamp = stamp
        self.ref = load_reference(self.stops_path, self.config_path)
    return self.ref
