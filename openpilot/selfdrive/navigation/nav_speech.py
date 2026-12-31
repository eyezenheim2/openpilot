"""Spoken directions: what the narrator says about the route, as pre-made clips (like all its lines).

  "In 2 miles, | Turn right."          as soon as a route loads (and after "Rerouting."), however near or far
  "In half a mile, | Turn right."      once, well ahead (half a mile in town, a mile at highway speed)
  "Turn right."                        at the turn (about 5 s before it)
  "Rerouting."                         when navd plans a new route to the same place
  "Your destination is on the right."  at the end

The street name can't be a pre-made clip: it's shown on screen ("Directions · Turn right onto Blackstone Avenue") and
not spoken. The clips (NAV_CLIPS: every distance and action this can say) are made on the comma like the narrator's
other on-device clips (narration_text.ON_DEVICE_CLIPS, make_clips.py, made by clip_maker.py while parked); until then a
direction is a chime. DriveNarrator._update_nav calls Directions.update() with each navInstruction and plays the parts.
"""
import math
import re
from pathlib import Path

REROUTE_FILE = Path('/dev/shm/nav_reroute')  # navd writes the time here when it re-plans a route it already had

FT, MI = 0.3048, 1609.344
HIGHWAY_MS = 20.0  # m/s (45 mph): above this the first call comes a mile ahead, else half a mile
EARLY_HIGHWAY_M, EARLY_TOWN_M = 1.0 * MI, 0.5 * MI
NOW_S, NOW_MIN_M = 5.0, 40.0  # the "now" line: this many seconds ahead, never closer than this
EARLY_GAP_M = 150.0  # no "in ..." line this close to the "now" one: just the "now" one
NEW_MANEUVER_JUMP_M = 200.0  # the distance going up this much: a new maneuver (or a new route)
ARRIVE_M = 60.0
MAX_MILES = 30  # further than this, the opening line is just the action


# ---------------------------------------------------------------- wording
ABBREV = {
  'st': 'Street', 'ave': 'Avenue', 'av': 'Avenue', 'blvd': 'Boulevard', 'rd': 'Road', 'dr': 'Drive', 'ln': 'Lane',
  'ct': 'Court', 'pl': 'Place', 'pkwy': 'Parkway', 'hwy': 'Highway', 'fwy': 'Freeway', 'expy': 'Expressway',
  'cir': 'Circle', 'trl': 'Trail', 'ter': 'Terrace', 'sq': 'Square', 'mt': 'Mount', 'ft': 'Fort', 'jct': 'Junction',
  'n': 'North', 's': 'South', 'e': 'East', 'w': 'West', 'ne': 'Northeast', 'nw': 'Northwest', 'se': 'Southeast',
  'sw': 'Southwest',
}
STATES = {'CA': 'California', 'NV': 'Nevada', 'OR': 'Oregon', 'AZ': 'Arizona', 'SR': 'State Route'}


def street(text: str) -> str:
  """A sign's text as Piper should say it: "N Blackstone Ave" -> "North Blackstone Avenue", "I-5 S" -> "I 5 South"."""
  text = " ".join(str(text or "").replace('/', ' / ').split())
  if not text:
    return ""
  text = re.sub(r'\bI-(\d+)', r'I \1', text)
  text = re.sub(r'\bUS[- ](\d+)', r'U.S. \1', text)
  text = re.sub(r'\b([A-Z]{2})-(\d+)', lambda m: f"{STATES.get(m.group(1), m.group(1))} {m.group(2)}", text)
  words = text.split(' ')
  out = []
  for i, w in enumerate(words):
    core = w.rstrip(',')
    if core.endswith('.') and core.count('.') == 1:  # "Ave." -> "Ave", but "U.S." stays
      core = core[:-1]
    full = ABBREV.get(core.lower())
    # a direction letter only on its own ("N Main", "Main St N"), "St" first is Saint
    if full and not (core.lower() == 'st' and i == 0) and (len(core) > 2 or core.isupper() or core.istitle()):
      out.append(full)
    elif core.lower() == 'st' and i == 0:
      out.append('Saint')
    else:
      out.append(core)
  return " ".join(out)


def distance_words(m: float, metric: bool) -> str | None:
  """How far, the way a person says it: "500 feet", "a quarter mile", "half a mile", "2 miles"."""
  if metric:
    if m < 925:
      return f"{max(50, int(m / 50.0 + 0.5) * 50)} meters"
    km = m / 1000.0
    if km > MAX_MILES + 0.5:
      return None
    r = round(km * 2) / 2 if km < 5.25 else float(int(km + 0.5))
    return "1 kilometer" if r == 1 else f"{r:g} kilometers"
  mi = m / MI
  if mi < 0.15:
    ft = m / FT
    step = 50 if ft < 500 else 100  # "250 feet" up close, "600 feet" further out
    return f"{max(50, int(ft / step + 0.5) * step)} feet"
  if mi < 0.35:
    return "a quarter mile"
  if mi < 0.65:
    return "half a mile"
  if mi < 0.85:
    return "three quarters of a mile"
  if mi > MAX_MILES + 0.5:
    return None
  r = round(mi * 2) / 2 if mi < 5.25 else float(int(mi + 0.5))
  return "1 mile" if r == 1 else f"{r:g} miles"


SIDES = {'right': 'right', 'slight right': 'right', 'sharp right': 'right',
         'left': 'left', 'slight left': 'left', 'sharp left': 'left'}
TURNS = {'right': "Turn right", 'left': "Turn left", 'slight right': "Slight right", 'slight left': "Slight left",
         'sharp right': "Sharp right", 'sharp left': "Sharp left", 'uturn': "Make a U-turn",
         'straight': "Continue straight"}  # Google Maps' words
TURN_TEXTS = {t.lower() for t in TURNS.values()}  # Mapbox's text in place of the name of an unnamed street
ROUNDABOUT = "At the roundabout,"
REROUTING = "Rerouting."
ARRIVED = "You have arrived at your destination."


def action(kind: str, modifier: str) -> list[str] | None:
  """What to do, in Google Maps' words, as clip texts (no period): ["Turn right"], ["Keep left"], ["Take the exit on the
  right"], ["At the roundabout,", "Turn left"]. From Mapbox's maneuver type and modifier; None for nothing to say."""
  kind, mod = (kind or "").lower(), (modifier or "").lower()
  side, turn = SIDES.get(mod), TURNS.get(mod)
  if kind in ('depart', 'arrive', ''):
    return None if kind in ('depart', 'arrive') else ([turn] if turn else None)
  if kind == 'merge':
    return [f"Merge {side}" if side else "Merge"]
  if kind == 'on ramp':
    return [f"Take the ramp on the {side}" if side else "Take the ramp"]
  if kind == 'off ramp':
    return [f"Take the exit on the {side}" if side else "Take the exit"]
  if kind == 'fork':
    return [f"Keep {side}" if side else "Continue straight"]
  if kind in ('roundabout', 'rotary', 'roundabout turn'):
    return [ROUNDABOUT, turn or "Continue straight"]
  if kind in ('exit roundabout', 'exit rotary'):
    return ["Exit the roundabout"]
  if kind in ('continue', 'new name'):
    return [turn if turn and mod != 'straight' else "Continue"]
  return [turn or "Continue"]


ACTION_CLIPS = sorted({f"{x}." for x in (
  list(TURNS.values()) + ["Merge", "Merge left", "Merge right", "Take the ramp", "Take the ramp on the left",
                          "Take the ramp on the right", "Take the exit", "Take the exit on the left",
                          "Take the exit on the right", "Keep left", "Keep right", "Exit the roundabout", "Continue"])})


def caption(kind: str, modifier: str, primary: str) -> str:
  """"Turn right onto Blackstone Avenue" for the screen: the street is shown, not spoken."""
  what = action(kind, modifier) or []
  text = " ".join(w if i == 0 else w[:1].lower() + w[1:] for i, w in enumerate(what)).rstrip(',')
  name = street(primary)
  if not (text and name) or primary.strip().lower() in TURN_TEXTS:
    return text
  joiner = " toward " if (kind or "").lower() in ('on ramp', 'off ramp', 'fork') else " onto "
  return text + (" on " if text == "Continue" else joiner) + name


def arrival(modifier: str) -> str:
  side = SIDES.get((modifier or "").lower())
  return f"Your destination is on the {side}." if side else ARRIVED


def distance_clip(m: float, metric: bool) -> str | None:
  """"In 250 feet," / "In half a mile," / "In 2 miles,": None past MAX_MILES."""
  words = distance_words(m, metric)
  return f"In {words}," if words else None


def distance_clips() -> list[str]:
  """Every distance clip distance_clip() can name, both units (for make_clips.py): every 5 m out to past MAX_MILES."""
  out: list[str] = []
  for metric in (False, True):
    for m in range(0, int((MAX_MILES + 1) * MI), 5):
      c = distance_clip(float(m), metric)
      if c and c not in out:
        out.append(c)
  return out


NAV_CLIPS = distance_clips() + ACTION_CLIPS + [ROUNDABOUT, REROUTING, ARRIVED, "Your destination is on the right.",
                                               "Your destination is on the left."]


class Say:
  """One thing to say: its clips, and its caption for the screen."""
  def __init__(self, parts: list[str], text: str):
    self.parts, self.text = parts, text

  def __eq__(self, other):
    return isinstance(other, Say) and (self.parts, self.text) == (other.parts, other.text)

  def __repr__(self):
    return f"Say({self.parts!r}, {self.text!r})"


# ---------------------------------------------------------------- when
class Directions:
  """Decides what to say, from each navInstruction: update() returns what to say now (usually nothing).
  Each maneuver (type, modifier, street) gets one early line and one "now" line; a route's first maneuver is said as soon
  as the route loads, however near or far."""

  def __init__(self):
    self.key = None
    self.last_dist = None
    self.said_early = self.said_now = False
    self.arrived = False
    self.started = False

  def reset(self):
    self.__init__()

  def _now(self, what: list[str], text: str) -> Say:
    return Say([f"{w}." if not w.endswith(',') else w for w in what], text)

  def _ahead(self, dist: float, metric: bool, what: list[str], text: str) -> Say:
    d = distance_clip(dist, metric)
    say = self._now(what, text)
    if d:
      say.parts.insert(0, d)
      say.text = f"{d} {text[:1].lower()}{text[1:]}"
    return say

  def update(self, kind: str, modifier: str, primary: str, dist: float, v_ego: float, metric: bool) -> list[Say]:
    if not math.isfinite(dist):
      return []
    key = ((kind or "").lower(), (modifier or "").lower(), primary or "")
    if key != self.key or (self.last_dist is not None and dist > self.last_dist + NEW_MANEUVER_JUMP_M):
      self.key, self.said_early, self.said_now = key, False, False
    self.last_dist = dist
    v = max(0.0, v_ego)
    now_m = max(NOW_MIN_M, v * NOW_S)
    early_m = EARLY_HIGHWAY_M if v > HIGHWAY_MS else EARLY_TOWN_M

    if key[0] == 'arrive':
      self.started = True
      if not self.arrived and dist <= max(ARRIVE_M, now_m):
        self.arrived = self.said_now = True
        line = arrival(modifier)
        return [Say([line], line.rstrip('.'))]
      return []
    self.arrived = False
    what = action(kind, modifier)
    if what is None:
      return []
    text = caption(kind, modifier, primary)
    if not self.started:  # the route just loaded: its first direction now ("In 250 feet, turn left")
      self.started = True
      if dist <= now_m:
        self.said_now = self.said_early = True
        return [self._now(what, text)]
      self.said_early = dist <= early_m
      return [self._ahead(dist, metric, what, text)]
    if not self.said_now and dist <= now_m:
      self.said_now = self.said_early = True
      return [self._now(what, text)]
    if not self.said_early and dist <= early_m and dist > now_m + EARLY_GAP_M:
      self.said_early = True
      return [self._ahead(dist, metric, what, text)]
    return []


def reroute_time(path: Path = REROUTE_FILE) -> float:
  try:
    return float(path.read_text())
  except (OSError, ValueError):
    return 0.0
