"""Hold the gas to set the speed (GasHoldSetSpeed): keep the gas down for HOLD_S seconds (TIME_PARAM) and let go,
and openpilot keeps that speed, even where the driving model would rather go slower. City streets too (MIN_MPH).

card's side (SpeedLock, from selfdrive/car/cruise.py, openpilot's own cruise only): while engaged at MIN_MPH or more,
the gas held long enough and then let go raises the set speed to the speed at that moment (to the nearest mph or
km/h, or 5 with ROUND5_PARAM; never over CEILING_MPH), and starts a hold. It only ever raises it: let go under the
set speed (the gas used to get up to it) and the set speed stays, with the hold at it. A press during which the car
slowed (COAST_MPH) is a foot resting on the pedal: no hold. The hold ends (the set speed stays) on:
- the brake, disengaging, or any cruise button (or a set speed by voice)
- the set speed changed by anything else (speed limit assist)
Holding the gas again while a hold is on raises it again when you let go.

card writes the hold to HOLD_PATH (in memory) on each change and every REFRESH_S while it's on, with when it
started and why the last one ended; the planner (HoldReader) only believes a fresh one, so a hold can't outlive card.

The planner's side (PlannerHold, lift): in Experimental Mode the driving model is one of the limits on the speed, and
it often holds back below the traffic. While a hold is on, the model's mild holding back is lifted to the cruise
accel toward the held speed. Everything else still slows the car: a lead car (radar, the MPC), the model braking
firmly (MODEL_FIRM_A) or planning a real slowdown in the next PLAN_S seconds (PLAN_SLACK below the held speed: a
curve, a turn, an exit), curve speed and stop-line assist. It blends in over a band (no step).
- The held speed is never passed: a faster car ahead is let go.
- Speeding up stays gentle all through the hold, the model's own too (HOLD_A_MAX, gentler still with a car close
  ahead: FOLLOW_A_MAX), and it rises to that gradually (HOLD_JERK), not in one step: a car ahead that slowed you is
  followed back up to the held speed without chasing it, at the driver's own follow distance.
- Falling DROP_MPH below the held speed, or under MIN_MPH, with no car close ahead (within FOLLOW_GAP_S of following
  distance), is a real slowdown (a stop, a turn, an exit, traffic the radar hasn't got): the hold ends there
  (ENDED_PATH tells the screen), and it never pulls the car back up after one. Decided when the speed falls past
  that line; under it, the hold stays as it was until the speed is back over it.
- People ahead (PEOPLE_PARAM): a person, a bicycle or a motorcycle near the road ahead, seen by the comma's camera
  (stopsignd's YOLO, with YoloStopSign on: people_ahead()), ends the hold for good (the brake's way, not a slowdown's).
- Back on after a red light (RESUME_PARAM): a hold a real slowdown ended comes back by itself once the car is going
  again, only when all of these hold: openpilot made the stop itself (the brake, a button or disengaging end the hold
  in card, and nothing comes back), the car stood still (STOPPED_V) and no stop was longer than RESUME_STOP_MAX_S,
  no turn signal and no turn of the wheel past RESUME_TURN_DEG since it ended (a turn onto another street), it's
  back to RESUME_MPH, no car close ahead, the model isn't slowing (its plan stays within RESUME_PLAN_SLACK of the
  speed now, no planned stop), no person or bike seen for PEOPLE_CLEAR_S, the held speed isn't over the map's speed
  limit, and it happens within RESUME_WINDOW_S of moving off. Then it picks back up as Chronos pulled away from a stop
  (PICKUP_A by speed, PICKUP_A_CLOSE with a car close ahead; PICKUP_JERK) until it's within PICKUP_DONE_MPH of the held speed,
  then as gently as any hold; until the speed is back over the slowdown line a fall under RESUME_AGAIN_MPH ends it
  again (the next light).

The hold log (LOG_PATH, one JSON a line): every let go (held or not, and why), every hold's end and why, and the
planner's numbers for each hold: how long the model's holding back was lifted, and how firmly it braked where it
wasn't (firm_model_a: seconds per 0.1 m/s2), to tune MODEL_FIRM_A from real drives.

The screen and the narrator (HoldWatch, drive_narrator.py): "Speed lock 65" while a lock is on, said when it starts,
"Speed lock off" with the reason when it ends. The border (border_level, ui/mici/onroad/speed_lock_border.py, BORDER_PARAM):
the stock driving view's edge glows purple while a lock is on, dimmer while a car ahead holds you under the locked
speed, and fades out when it ends.

Kept free of openpilot imports: card runs it at 100 Hz.
"""
import json
import os
import time
from pathlib import Path

PARAM = "GasHoldSetSpeed"
TIME_PARAM = "GasHoldTime"  # how long the gas has to stay down: an index into HOLD_TIMES
HOLD_TIMES = (2.0, 3.0, 4.0, 5.0)  # s
ROUND5_PARAM = "GasHoldRound5"  # round the held speed to 5 mph (km/h)
HOLD_PATH = Path('/dev/shm/speed_lock.json')
ENDED_PATH = Path('/dev/shm/speed_lock_ended.json')  # the planner's note: the hold a real slowdown ended (for the screen)
HOLD_S = 3.0  # s the gas has to stay down (the default; TIME_PARAM)
MIN_MPH = 25.0  # a hold only starts at this speed or more (city streets too), and a real slowdown under it ends it
CEILING_MPH = 80  # never held over this (the most the driving model handles): let go faster and the set speed is 80
CEILING_KPH = 128  # ... the same in km/h
COAST_MPH = 1.0  # the car slowing more than this while the gas is "down" is a foot resting on the pedal: no hold
DROP_MPH = 10.0  # ... as does a real slowdown this far below the held speed (not one a car ahead made)
REFRESH_S = 0.5  # s between card's writes while a hold is on
FRESH_S = 1.5  # s a written hold stays good for the planner
POLL_S = 0.25  # s between the planner's looks at the file
PARAM_S = 2.0  # s between card's looks at the settings

MODEL_FIRM_A = -1.0  # m/s2: the model braking this firmly is braking for something: not lifted. Its holding back
                     # (drifting down to its own, slower speed) is gentler; a real slowdown also shows in its plan
MODEL_FIRM_BAND = 0.4  # m/s2: ... fully lifted from this much above it, -0.6 (blended in between)
PLAN_S = 6.0  # s of the model's plan looked at ...
PLAN_SLACK = 4.5  # m/s (~10 mph): ... a planned speed this far below the held one is a real slowdown: not lifted
PLAN_BAND = 1.5  # m/s: ... fully lifted from this much above it
# A red light: the model plans a full stop (STOP_V) from far out and starts with gentle slowing, which looked like its
# holding back and was lifted until it braked firmly or the stop came within PLAN_S: a later, harder stop. Now nothing
# is lifted while its plan has a full stop anywhere in it (stop-line assist uses the same STOP_V).
STOP_V = 0.3  # m/s: a planned speed under this is a planned full stop

FOLLOW_GAP_S = 3.0  # s: a car ahead this close (time gap at our speed, plus FOLLOW_GAP_M) counts as close ...
KEEP_GAP_S = 4.0  # s: ... and stays close until it's this far ahead
FOLLOW_GAP_M = 5.0
FOLLOW_A_MAX = 0.25  # m/s2: the most speeding up in hold while a car is close ahead (no chasing) ...
HOLD_A_MAX = 0.3  # m/s2: ... and with no car close ahead. It caps everything (the model too). Dec 13 drive, 6:38:04:
                  # a car ahead moved over, the old 0.8 cap asked for 0.8 at once and the Accord overshot to 1.58
                  # m/s2 (about double what was asked); the driver took over. 50 to 65 mph now takes ~22 s
HOLD_JERK = 0.15  # m/s3: and the speeding up in hold rises to that cap at most this fast (0 to 0.3 in 2 s), not
                  # in one step (6:38:04 and 6:51:52 went from -0.15 to 0.8 at once; the car overshot to 1.3-1.6).
                  # The smoothest pickup of the drive (6:51:35, behind a car) built up like this: 0 to 0.36 in ~2.4 s,
                  # and the car followed it without overshooting
# Back on after a red light (at RESUME_MPH), picking back up to the held speed: as Chronos pulled away from a stop.
# Dec 14 drive, 9:34:19: back on at 15 mph under a 35 lock, the model asked 1.0-1.5 but the 0.3 hold cap crawled
# 15 to 23 mph in 12 s and the driver pressed the gas ("people will honk"). PICKUP_A: the median Chronos asked pulling
# away by itself (Dec 2-12, 24 drives; a clear, straight road; the car followed it within ~0.1), by speed; _CLOSE:
# with a car close ahead. Launch assist (controls/lib/launch_assist.py) uses the same push from the stop on.
PICKUP_MPH = (0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 35.0)
PICKUP_A = (1.0, 1.6, 1.55, 1.1, 0.9, 0.7, 0.5)  # m/s2
PICKUP_A_CLOSE = (0.6, 1.4, 1.3, 1.2, 0.7, 0.4, 0.4)  # m/s2
PICKUP_JERK = 1.5  # m/s3: it builds up this fast at most (Chronos went 0 to ~1.2 in the first second)
PICKUP_DONE_MPH = 3.0  # ... until this close to the held speed: the last of it is as gentle as any hold


def pickup_a(v_ego: float, close: bool = False) -> float:
  """Chronos's push pulling away at this speed (m/s), PICKUP_A_CLOSE with a car close ahead."""
  ys = PICKUP_A_CLOSE if close else PICKUP_A
  mph = v_ego * 2.23694
  if mph <= PICKUP_MPH[0]:
    return ys[0]
  for (x0, y0), (x1, y1) in zip(zip(PICKUP_MPH, ys), zip(PICKUP_MPH[1:], ys[1:])):
    if mph <= x1:
      return y0 + (y1 - y0) * (mph - x0) / (x1 - x0)
  return ys[-1]

RESUME_PARAM = "SpeedLockResume"  # a hold a red-light stop ended comes back on when the car goes again
PEOPLE_PARAM = "SpeedLockPedestrian"  # a person or bike ahead ends the hold
STOPPED_V = 0.3  # m/s: standing still
RESUME_STOP_MAX_S = 120.0  # s: a longer stop and it doesn't come back
RESUME_WINDOW_S = 60.0  # s after moving off: not back on by then, it stays off
RESUME_MPH = 15.0  # back on at this speed or more ...
RESUME_TURN_DEG = 30.0  # ... unless the wheel turned this far (or a turn signal was on) since it ended
RESUME_PLAN_SLACK = 2.0  # m/s: ... or the model plans slowing more than this in the next PLAN_S s
RESUME_AGAIN_MPH = 10.0  # back on and still under the slowdown line: falling under this ends it again
SPEED_LIMIT_MARGIN = 0.5  # m/s: a held speed more than this over the map's speed limit doesn't come back
PEOPLE_CLEAR_S = 5.0  # s with no person or bike seen before it comes back
PEOPLE_RECENT_S = 1.0  # s a sighting counts for (stopsignd sends ~2 a second)
PEOPLE_SERVICE = 'customReservedRawData2'  # stopsignd (selfdrive/dashcam/stopsignd.py)
YOLO_VERSION = 1  # stopsignd's message: (version, stop 0/1, score %, box height / 4, people flags)


def people_ahead(raw: bytes) -> bool:
  """stopsignd's message says a person, bicycle or motorcycle is ahead near the road (confirmed)."""
  return len(raw) >= 5 and raw[0] == YOLO_VERSION and raw[4] != 0


LOG_PATH = Path('/data/media/0/speed_lock/locks.jsonl')  # the hold log: every let go, hold, end and why, one JSON a line
LOG_MAX_BYTES = 2_000_000  # then it's moved to locks.jsonl.1 (one old file kept)

MS_TO_MPH = 2.23694
MPH_TO_KPH = 1.609344


def append_log(event: dict, path: Path | None = LOG_PATH) -> None:
  """One line in the hold log (best effort: never in the way of driving)."""
  if path is None:
    return
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
      os.replace(path, path.with_name(path.name + '.1'))
    line = json.dumps({'time': time.strftime('%Y-%m-%d %H:%M:%S'), **event})
    with open(path, 'a') as f:
      f.write(line + '\n')
  except OSError:
    pass


def hold_time(index) -> float:
  """TIME_PARAM's index -> seconds (the default for anything else)."""
  try:
    return HOLD_TIMES[int(index)]
  except (TypeError, ValueError, IndexError):
    return HOLD_S


class SpeedLock:
  """card's side. update() every card cycle; returns a new set speed (km/h) when a hold raises it, else None.
  settings(): (on, hold seconds, round to 5 mph), read every PARAM_S. log(event): a hold event for the hold log."""
  def __init__(self, settings=lambda: (True, HOLD_S, False), path: Path | None = HOLD_PATH, clock=time.monotonic,
               log=lambda event: None):
    self.settings, self.path, self.clock, self.log = settings, path, clock, log
    self.on, self.hold_s, self.round5 = False, HOLD_S, False
    self.next_param = 0.0
    self.gas_since: float | None = None  # when the gas went down (engaged, fast enough) ...
    self.gas_v0 = 0.0  # ... and the speed then (m/s)
    self.active = False
    self.hold_kph = 0.0
    self.since = 0.0  # when the hold started: tells the planner one hold from the next
    self.why = ''  # why the last hold ended
    self.next_write = 0.0

  def _read_settings(self, now: float) -> None:
    if now < self.next_param:
      return
    self.next_param = now + PARAM_S
    try:
      on, hold_s, round5 = self.settings()
      self.on, self.hold_s, self.round5 = bool(on), min(max(float(hold_s), 1.0), 10.0), bool(round5)
    except Exception:
      self.on = False

  def update(self, engaged: bool, v_ego: float, gas: bool, brake: bool, button: bool, v_cruise_kph: float,
             is_metric: bool) -> float | None:
    now = self.clock()
    self._read_settings(now)
    mph = v_ego * MS_TO_MPH
    new_kph = None
    if not self.on or not engaged or brake or button:
      self.gas_since = None
      self._end(now, 'switched off' if not self.on else 'disengaged' if not engaged else 'brake' if brake else 'cruise button')
    else:
      if gas and mph >= MIN_MPH:
        if self.gas_since is None:
          self.gas_since, self.gas_v0 = now, v_ego
      else:
        if gas is False and self.gas_since is not None and now - self.gas_since >= self.hold_s and mph >= MIN_MPH:
          new_kph = self._let_go(now, v_ego, v_cruise_kph, is_metric)
        self.gas_since = None
      if self.active and new_kph is None and abs(v_cruise_kph - self.hold_kph) > 0.6:  # set by something else since
        self._end(now, 'set speed changed')
    if self.active and now >= self.next_write:
      self._write(now)
    return new_kph

  def _let_go(self, now: float, v_ego: float, v_cruise_kph: float, is_metric: bool) -> float | None:
    """The gas held long enough and let go: a new set speed (km/h) if it's raised, else None. Starts the hold."""
    mph = v_ego * MS_TO_MPH
    event = {'ev': 'let go', 'mph': round(mph, 1), 'held_s': round(now - self.gas_since, 1),
             'set_before': round(v_cruise_kph / (3.6 if is_metric else MPH_TO_KPH), 1)}
    if (self.gas_v0 - v_ego) * MS_TO_MPH > COAST_MPH:  # the car slowed with the gas "down": a foot resting on it
      self.log({**event, 'result': 'not held: coasted down (foot resting on the pedal?)'})
      return None
    step = 5 if self.round5 else 1
    if is_metric:
      let_go_kph = float(min(round(v_ego * 3.6 / step) * step, CEILING_KPH))
    else:
      let_go_kph = min(round(mph / step) * step, CEILING_MPH) * MPH_TO_KPH
    raised = let_go_kph > v_cruise_kph + 0.6
    hold_kph = let_go_kph if raised else v_cruise_kph  # never lowered
    if hold_kph > (CEILING_KPH if is_metric else CEILING_MPH * MPH_TO_KPH) + 0.6:  # the set speed is over the ceiling already (buttons): no hold
      self.log({**event, 'result': 'not held: set speed over the ceiling'})
      return None
    self.active, self.hold_kph, self.since = True, float(hold_kph), now
    self._write(now)
    self.log({**event, 'result': 'raised' if raised else 'held at the set speed', 'hold': self._shown(is_metric)})
    return let_go_kph if raised else None

  def _shown(self, is_metric: bool) -> int:
    return round(self.hold_kph if is_metric else self.hold_kph / MPH_TO_KPH)

  def _end(self, now: float, why: str) -> None:
    if self.active:
      self.active = False
      self.why = why
      self._write(now)
      self.log({'ev': 'end', 'why': why, 'held_for_s': round(now - self.since, 1)})

  def _write(self, now: float) -> None:
    self.next_write = now + REFRESH_S
    if self.path is None:
      return
    try:
      tmp = self.path.with_name(self.path.name + '.tmp')
      tmp.write_text(json.dumps({'active': self.active, 'kph': self.hold_kph, 'since': self.since, 't': now,
                                 'why': self.why}))
      os.replace(tmp, self.path)
    except OSError:
      pass


class HoldReader:
  """The planner's side: the held speed (m/s) while a fresh hold is on, else None (hold(): with when it started)."""
  def __init__(self, path: Path = HOLD_PATH, clock=time.monotonic):
    self.path, self.clock = path, clock
    self.next_look = 0.0
    self.data: dict | None = None
    self.why = ''  # why card's last hold ended

  def speed(self) -> float | None:
    h = self.hold()
    return None if h is None else h[0]

  def hold(self) -> tuple[float, float] | None:
    now = self.clock()
    if now >= self.next_look:
      self.next_look = now + POLL_S
      try:
        self.data = json.loads(self.path.read_text())
      except (OSError, ValueError):
        self.data = None
    d = self.data
    try:
      self.why = str(d.get('why', '')) if d else ''
      if d and d['active'] and 0.0 <= now - float(d['t']) <= FRESH_S:
        return float(d['kph']) / 3.6, float(d.get('since', 0.0))
    except (KeyError, TypeError, ValueError):
      pass
    return None


def _clip01(x: float) -> float:
  return min(1.0, max(0.0, x))


def lift(a_model: float, a_cruise: float, plan_min_v: float, v_hold: float, plan_stops: bool = False) -> float:
  """The model's accel with its mild holding back lifted toward the cruise accel (a_cruise, toward the held speed).
  plan_min_v: the slowest speed in the model's plan over the next PLAN_S s. plan_stops: the model plans a full stop
  anywhere in its plan (a red light, a stop line): never lifted, so its early, gentle slowing for it goes through."""
  if a_cruise <= a_model or plan_stops:
    return a_model
  w = _clip01((a_model - MODEL_FIRM_A) / MODEL_FIRM_BAND) * _clip01((plan_min_v - (v_hold - PLAN_SLACK)) / PLAN_BAND)
  return a_model + w * (a_cruise - a_model)


class PlannerHold:
  """The planner's side of a hold. update() every planner cycle: the held speed (m/s) while it's on, else None.
  close: a car is close ahead (the speeding up is capped at FOLLOW_A_MAX then, HOLD_A_MAX otherwise; a_max()).
  lift(): the model's accel lifted (lift()), with the numbers for the hold log kept. Each hold's numbers go in the
  hold log when it ends: how much of it was lifted, and how the model braked where it wasn't (to tune MODEL_FIRM_A)."""
  def __init__(self, reader: HoldReader | None = None, dt: float = 0.05, log=append_log,
               ended_path: Path | None = ENDED_PATH, settings=lambda: (True, True)):
    self.reader = reader if reader is not None else HoldReader()
    self.dt, self.log, self.ended_path, self.settings = dt, log, ended_path, settings
    self.t = 0.0
    self.next_param = 0.0
    self.resume_on, self.people_on = True, True
    self.people_t = -1e9  # when a person or bike ahead was last seen
    self.pending: dict | None = None  # a hold a slowdown ended that may come back (resume)
    self.resumed = False  # back on, still under the slowdown line
    self.pickup_since: float | None = None  # the hold (its start) back on after a light, still picking back up (a_max)
    self.close = False
    self.ended: float | None = None  # the hold (its start) a real slowdown ended
    self.below = False  # under the slowdown line, kept through it (a car ahead made it)
    self.current: float | None = None  # the hold (its start) the numbers are for
    self.stats: dict = {}

  def reset(self) -> None:
    self.close = self.below = False
    self._finish(self.reader.why or 'disengaged')

  def _read_settings(self) -> None:
    if self.t < self.next_param:
      return
    self.next_param = self.t + PARAM_S
    try:
      resume_on, people_on = self.settings()
      self.resume_on, self.people_on = bool(resume_on), bool(people_on)
    except Exception:
      self.resume_on, self.people_on = False, True  # can't read them: the safe way (no coming back, people still end it)

  def observe(self, v_ego: float, steer_deg: float = 0.0, blinker: bool = False, people: bool = False) -> None:
    """Every planner cycle, engaged or not (the gas pressed at the light resets the rest): the clock, the settings, people
    ahead, and, for a hold that may come back, the stop and any turn."""
    self.t += self.dt
    self._read_settings()
    if people:
      self.people_t = self.t
    p = self.pending
    if p is None:
      return
    if blinker or abs(steer_deg) > RESUME_TURN_DEG:
      p['no'] = p['no'] or 'turned'
    if v_ego < STOPPED_V:
      p['stopped_at'] = self.t if p['stopped_at'] is None else p['stopped_at']
      p['moving_at'] = None
      if self.t - p['stopped_at'] > RESUME_STOP_MAX_S:
        p['no'] = p['no'] or 'long stop'
    elif p['stopped_at'] is not None:
      if p['moving_at'] is None:
        p['moving_at'], p['stop_s'] = self.t, round(self.t - p['stopped_at'], 1)
        p['stopped_at'] = None  # a stop-and-go's next stop is timed on its own
      elif self.t - p['moving_at'] > RESUME_WINDOW_S:
        p['no'] = p['no'] or 'took too long'

  def _people_recent(self, s: float) -> bool:
    return self.people_on and self.t - self.people_t <= s

  def _try_resume(self, v_ego: float, v_hold: float, since: float, plan_min_v: float | None, plan_stops: bool,
                  speed_limit: float | None) -> bool:
    """The hold a slowdown ended comes back now (all the rules in the module's notes), or not yet."""
    p = self.pending
    if p is None or p['since'] != since or not self.resume_on:
      return False
    if p['no']:
      self.log({'ev': 'not back on', 'why': p['no']})
      self.pending = None
      return False
    if speed_limit is not None and speed_limit > 0 and v_hold > speed_limit + SPEED_LIMIT_MARGIN:
      self.log({'ev': 'not back on', 'why': f'over the speed limit ({speed_limit * MS_TO_MPH:.0f} mph)'})
      self.pending = None
      return False
    if p['moving_at'] is None or v_ego * MS_TO_MPH < RESUME_MPH or self.close or plan_stops or plan_min_v is None:
      return False
    if plan_min_v < v_ego - RESUME_PLAN_SLACK or self._people_recent(PEOPLE_CLEAR_S):
      return False
    self.ended, self.pending, self.resumed, self.below = None, None, True, False
    self.pickup_since = since
    self._note_ended(None, 'back on')
    self.log({'ev': 'back on', 'mph': round(v_ego * MS_TO_MPH, 1), 'held_mph': round(v_hold * MS_TO_MPH),
              'stop_s': p.get('stop_s')})
    return True

  def update(self, v_ego: float, gas: bool, lead_present: bool, d_rel: float, plan_min_v: float | None = None,
             plan_stops: bool = False, speed_limit: float | None = None) -> float | None:
    gap_s = KEEP_GAP_S if self.close else FOLLOW_GAP_S
    self.close = bool(lead_present) and d_rel <= gap_s * max(v_ego, 0.0) + FOLLOW_GAP_M
    h = self.reader.hold()
    if h is None:
      self.below = self.resumed = False
      self.pending = None  # card ended it (the brake, a button, disengaged): it doesn't come back
      self._finish(self.reader.why or 'ended')
      return None
    if h[1] == self.ended and not self._try_resume(v_ego, h[0], h[1], plan_min_v, plan_stops, speed_limit):
      self.below = False
      self._finish(self.reader.why or 'ended')
      return None
    v_hold, since = h
    if since != self.current:
      self._finish('held again')
      self.current, self.stats = since, {'held_mph': round(v_hold * MS_TO_MPH), 's': 0.0, 'lifted_s': 0.0,
                                         'firm_s': 0.0, 'plan_s': 0.0, 'close_s': 0.0, 'firm_model_a': {}}
    self.stats['s'] += self.dt
    self.stats['close_s'] += self.dt if self.close else 0.0
    mph = v_ego * MS_TO_MPH
    if self._people_recent(PEOPLE_RECENT_S):  # a person or bike ahead: off for good
      self.ended, self.below, self.resumed, self.pending = since, False, False, None
      self._finish('person or bike ahead')
      self._note_ended(since, 'pedestrian')
      return None
    line = max(MIN_MPH, v_hold * MS_TO_MPH - DROP_MPH)
    if self.resumed:  # back on after a light: until it's over the usual line, only a fall under RESUME_AGAIN_MPH counts
      if mph >= line:
        self.resumed = False
      else:
        line = RESUME_AGAIN_MPH
    below = mph < line
    if below and not self.below and not gas and not self.close:
      self.ended, self.below, self.resumed = since, False, False  # a real slowdown: an exit, a curve, a stop, traffic
      self._finish(f'real slowdown, no car close ahead ({mph:.0f} mph)')
      self._note_ended(since, 'slowdown')
      if self.resume_on:  # it may come back after the stop (observe(), _try_resume())
        self.pending = {'since': since, 'stopped_at': None, 'moving_at': None, 'no': None}
      return None
    self.below = below and (self.below or not gas)  # crossed with a car close ahead (or the gas down): kept
    if self.pickup_since is not None and (since != self.pickup_since or mph >= v_hold * MS_TO_MPH - PICKUP_DONE_MPH):
      self.pickup_since = None  # picked back up (or a new hold): gentle from here
    return v_hold

  @property
  def picking_up(self) -> bool:
    """Back on after a red light and still picking back up to the held speed (a_max: pickup_a)."""
    return self.pickup_since is not None and self.pickup_since == self.current

  def a_max(self, a_prev: float | None = None, v_ego: float = 0.0) -> float:
    """The most speeding up in hold: picking back up after a red light, Chronos's push at v_ego (pickup_a), else
    FOLLOW_A_MAX behind a close car, HOLD_A_MAX otherwise. With a_prev (the planner's last output), it also rises from
    there (from 0 when braking) at most HOLD_JERK (PICKUP_JERK picking back up)."""
    if self.picking_up:
      cap, jerk = pickup_a(v_ego, self.close), PICKUP_JERK
    elif self.close:
      cap, jerk = FOLLOW_A_MAX, HOLD_JERK
    else:
      cap, jerk = HOLD_A_MAX, HOLD_JERK
    if a_prev is None:
      return cap
    return min(cap, max(a_prev, 0.0) + jerk * self.dt)

  def lift(self, a_model: float, a_cruise: float, plan_min_v: float, v_hold: float, plan_stops: bool = False) -> float:
    out = lift(a_model, a_cruise, plan_min_v, v_hold, plan_stops)
    st = self.stats
    if st and a_cruise > a_model:  # the model was holding back: lifted, or why not
      if plan_stops:
        st['stop_s'] = round(st.get('stop_s', 0.0) + self.dt, 2)  # slowing for a planned stop (a red light)
      elif out > a_model + 0.5 * (a_cruise - a_model):
        st['lifted_s'] += self.dt
      elif a_model < MODEL_FIRM_A + MODEL_FIRM_BAND:
        st['firm_s'] += self.dt
        key = f"{max(a_model, -3.0):.1f}"  # how firmly the model braked where it wasn't lifted
        st['firm_model_a'][key] = round(st['firm_model_a'].get(key, 0.0) + self.dt, 2)
      else:
        st['plan_s'] += self.dt  # a real slowdown in the model's plan
    return out

  def _note_ended(self, since: float | None, why: str) -> None:
    """Tell the screen (HoldWatch) and the black box the planner ended the hold since started (why), or None: it's back."""
    if self.ended_path is None:
      return
    try:
      tmp = self.ended_path.with_name(self.ended_path.name + '.tmp')
      tmp.write_text(json.dumps({'since': since, 'why': why}))
      os.replace(tmp, self.ended_path)
    except OSError:
      pass

  def _finish(self, why: str) -> None:
    if self.current is None:
      return
    st = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in self.stats.items()}
    self.log({'ev': 'hold done', 'why': why, **st})
    self.current, self.stats = None, {}


BORDER_PARAM = "SpeedLockBorder"  # a purple border round the driving view while a speed lock is on (speed_lock_border.py)
BORDER_DIM = 0.4  # the border's brightness while a car close ahead holds you under the locked speed
BORDER_SLOWED = 1.0  # m/s (~2 mph): this far under the locked speed behind a close car counts as held back by it


def border_level(held_kph: float | None, v_ego: float, lead: bool, d_rel: float) -> float:
  """The border's brightness: 0 = no lock, BORDER_DIM = locked but a car close ahead (same gap as the planner's,
  FOLLOW_GAP_S) is holding you under the locked speed, 1 = locked and keeping your speed."""
  if held_kph is None:
    return 0.0
  close = lead and d_rel <= FOLLOW_GAP_S * max(v_ego, 0.0) + FOLLOW_GAP_M
  return BORDER_DIM if close and v_ego < held_kph / 3.6 - BORDER_SLOWED else 1.0


class HoldWatch:
  """For the screen and the narrator: update() -> (held km/h or None, events). Events: ('start', km/h) when a hold
  starts, ('end', why) when it ends: why is 'brake', 'cruise button', 'disengaged', 'set speed changed',
  'switched off' (card's) or 'slowdown', 'pedestrian' (the planner's). A hold back on after a light starts again."""
  def __init__(self, reader: HoldReader | None = None, ended_path: Path | None = ENDED_PATH):
    self.reader = reader if reader is not None else HoldReader()
    self.ended_path = ended_path
    self.since: float | None = None  # the hold on now (its start)
    self.kph = 0.0

  def _planner_ended(self) -> tuple[float | None, str]:
    """The hold the planner ended (its start) and why, or (None, '')."""
    try:
      d = json.loads(self.ended_path.read_text()) if self.ended_path is not None else None
      return (None if d.get('since') is None else float(d['since'])), str(d.get('why', 'slowdown'))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
      return None, ''

  def update(self) -> tuple[float | None, list[tuple[str, object]]]:
    events: list[tuple[str, object]] = []
    h = self.reader.hold()
    ended, ended_why = self._planner_ended()
    on = h is not None and h[1] != ended
    if on and (h[1] != self.since or abs(h[0] * 3.6 - self.kph) > 0.6):
      self.since, self.kph = h[1], h[0] * 3.6
      events.append(('start', self.kph))
    elif not on and self.since is not None:
      why = (ended_why or 'slowdown') if h is not None or ended == self.since else (self.reader.why or 'ended')
      self.since = None
      events.append(('end', why))
    return (self.kph if self.since is not None else None), events
