"""Pickup learner: learns how the driver picks up from a stop, so a speed lock that comes back after a red light picks up
the same way (speed_lock.PlannerHold).

While driving, every planner cycle (observe()): a pickup is the driver pulling away from a stop on the gas (from under
START_MPH), with no brake, going straight (no turn signal, the wheel under TURN_DEG) and no car close ahead (within
LEAD_GAP_S of following distance + LEAD_M) all through it. It's over when the gas is let go for GAS_GAP_S, the car
stops speeding up (under SETTLE_A for SETTLE_S), the brake, or MAX_S. It counts when it got to MIN_TOP_MPH or more.

From a pickup that counts, two things are learned (the median speeding up, m/s2, in each bin with MIN_SAMPLES or more):
- the curve: how hard by speed (CURVE_EDGES_MPH), while still more than TAPER_MPH under the speed it settled at;
- the taper: how hard by how far under the settled speed (TAPER_EDGES_MPH), easing off as it's reached.
Each is blended into the profile: the first pickup counts most, then each new one moves it by at least LEARN_W (so a
couple of pickups make it yours, and it keeps following you). Learned values stay within A_LIMITS. Bins a pickup didn't
reach keep what they had (the defaults are from the driver's own 24 pickups on Dec 14 2026).

The profile is kept in PATH (JSON); delete it to start over. Each learned pickup is written to the hold log.
Kept free of openpilot imports, like speed_lock.py.
"""
import json
import os
from pathlib import Path

PATH = Path('/data/media/0/speed_lock/pickup.json')
CURVE_EDGES_MPH = (0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70)
TAPER_EDGES_MPH = (0, 2, 4, 6, 8)  # mph under the settled speed
TAPER_MPH = TAPER_EDGES_MPH[-1]
# the driver's own pickups, Dec 14 2026 (24 from a stop to 25+ mph, most of them turns: their straight parts; 3 clean
# straight ones): 1.4-1.9 m/s2 to 20 mph, ~1.2 to 30, holding ~0.7 until a few mph under the speed settled at. Over
# 30 mph there was little: tapered gently. The defaults until it has learned
DEFAULT_CURVE = (1.3, 1.8, 1.6, 1.3, 1.2, 1.1, 1.0, 0.9, 0.8, 0.7, 0.6, 0.6, 0.5, 0.5)
DEFAULT_TAPER = (0.4, 0.7, 0.7, 0.8)
A_LIMITS = (0.3, 2.0)  # m/s2: a learned curve value stays in here
TAPER_MIN = 0.15  # m/s2: the taper's least (so the locked speed is reached)
LEARN_W = 0.3  # each new pickup moves the profile at least this much (the first ones more: 1 / count)
MIN_SAMPLES = 10  # a bin needs this many samples (0.5 s) from a pickup to learn from it

START_MPH = 1.0  # a pickup starts from under this
MIN_TOP_MPH = 20.0  # ... and counts when it got to this or more
TURN_DEG = 30.0
LEAD_GAP_S, LEAD_M = 2.0, 8.0  # a car this close ahead (time gap at our speed + m) limits the pickup: doesn't count
GAS_GAP_S = 1.0  # s off the gas and it's over
SETTLE_A, SETTLE_S = 0.1, 1.5  # m/s2, s: no longer speeding up: it's over
MAX_S = 40.0
MS_TO_MPH = 2.23694


def _median(v: list) -> float:
  s = sorted(v)
  n = len(s)
  return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def _bin(x: float, edges) -> int | None:
  for i in range(len(edges) - 1):
    if edges[i] <= x < edges[i + 1]:
      return i
  return None


def _interp(x: float, edges, values) -> float:
  """values at the bins' centres, straight lines between, flat past the ends."""
  c = [(edges[i] + edges[i + 1]) / 2 for i in range(len(values))]
  if x <= c[0]:
    return values[0]
  for i in range(1, len(c)):
    if x <= c[i]:
      f = (x - c[i - 1]) / (c[i] - c[i - 1])
      return values[i - 1] + f * (values[i] - values[i - 1])
  return values[-1]


class PickupLearner:
  def __init__(self, path: Path | None = PATH, dt: float = 0.05, log=None):
    self.path, self.dt, self.log = path, dt, log
    self.curve = list(DEFAULT_CURVE)
    self.taper = list(DEFAULT_TAPER)
    self.count = 0
    self.run: dict | None = None
    self._load()

  def _load(self) -> None:
    if self.path is None:
      return
    try:
      d = json.loads(self.path.read_text())
      if len(d['curve']) == len(DEFAULT_CURVE) and len(d['taper']) == len(DEFAULT_TAPER):
        self.curve = [min(A_LIMITS[1], max(A_LIMITS[0], float(x))) for x in d['curve']]
        self.taper = [min(A_LIMITS[1], max(TAPER_MIN, float(x))) for x in d['taper']]
        self.count = int(d.get('count', 0))
    except (OSError, ValueError, KeyError, TypeError):
      pass  # none yet (or unreadable): the defaults

  def _save(self) -> None:
    if self.path is None:
      return
    try:
      self.path.parent.mkdir(parents=True, exist_ok=True)
      tmp = self.path.with_name(self.path.name + '.tmp')
      tmp.write_text(json.dumps({'count': self.count, 'curve': [round(x, 3) for x in self.curve],
                                 'taper': [round(x, 3) for x in self.taper]}))
      os.replace(tmp, self.path)
    except OSError:
      pass

  def a_max(self, v_ego: float, v_hold: float) -> float:
    """The most speeding up on the way back up to v_hold (m/s): the driver's own."""
    mph, under = v_ego * MS_TO_MPH, (v_hold - v_ego) * MS_TO_MPH
    a = _interp(mph, CURVE_EDGES_MPH, self.curve)
    if under < TAPER_MPH:
      a = min(a, _interp(max(under, 0.0), TAPER_EDGES_MPH, self.taper))
    return a

  def observe(self, v_ego: float, a_ego: float, gas: bool, brake: bool, steer_deg: float = 0.0, blinker: bool = False,
              lead_present: bool = False, d_rel: float = 0.0) -> None:
    mph = v_ego * MS_TO_MPH
    r = self.run
    if r is None:
      if mph < START_MPH and gas and not brake:
        self.run = {'s': 0.0, 'pts': [], 'off': 0.0, 'flat': 0.0, 'bad': None}
      return
    r['s'] += self.dt
    if brake:
      self.run = None  # braked: not a pickup
      return
    if blinker or abs(steer_deg) > TURN_DEG:
      r['bad'] = r['bad'] or 'turned'
    if lead_present and d_rel <= LEAD_GAP_S * v_ego + LEAD_M:
      r['bad'] = r['bad'] or 'car close ahead'
    r['off'] = 0.0 if gas else r['off'] + self.dt
    r['flat'] = r['flat'] + self.dt if (a_ego < SETTLE_A and mph > MIN_TOP_MPH / 2) else 0.0
    if gas:
      r['pts'].append((mph, a_ego))
    if r['off'] >= GAS_GAP_S or r['flat'] >= SETTLE_S or r['s'] >= MAX_S:
      self.run = None
      self._learn(r)

  def _learn(self, r: dict) -> None:
    pts = r['pts']
    top = max((p[0] for p in pts), default=0.0)
    if r['bad'] or top < MIN_TOP_MPH:
      return
    curve_s = [[] for _ in self.curve]
    taper_s = [[] for _ in self.taper]
    for mph, a in pts:
      if top - mph > TAPER_MPH:
        i = _bin(mph, CURVE_EDGES_MPH)
        if i is not None:
          curve_s[i].append(a)
      else:
        i = _bin(top - mph, TAPER_EDGES_MPH)
        if i is not None:
          taper_s[i].append(a)
    w = max(1.0 / (self.count + 1), LEARN_W)
    learned = 0
    for vals, samples, lo in ((self.curve, curve_s, A_LIMITS[0]), (self.taper, taper_s, TAPER_MIN)):
      for i, s in enumerate(samples):
        if len(s) >= MIN_SAMPLES:
          vals[i] = min(A_LIMITS[1], max(lo, (1 - w) * vals[i] + w * _median(s)))
          learned += 1
    if not learned:
      return
    self.count += 1
    self._save()
    if self.log is not None:
      t = {m: next((round(i * self.dt, 1) for i, p in enumerate(pts) if p[0] >= m), None) for m in (15, 25)}
      self.log({'ev': 'pickup learned', 'count': self.count, 'top_mph': round(top), 'to_15_s': t[15], 'to_25_s': t[25],
                'curve': [round(x, 2) for x in self.curve], 'taper': [round(x, 2) for x in self.taper]})
