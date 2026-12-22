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
accel toward the held speed, but never while a car ahead is seen (LEAD_KEEP_S; radar or camera, any distance: the
model slows for it as it likes, the hold stays on and picks back up once it's gone), unless that car is well ahead
(not close) and pulling away (PULL_AWAY_*), or leaves room: speeding up away from us, or well ahead and not
slowing (ROOM_*). Everything else still slows the car: a lead car (radar, the MPC),
the model braking firmly (MODEL_FIRM_A) or planning a real slowdown in the next PLAN_S seconds (PLAN_SLACK below the
speed now: a curve, a turn, an exit), curve speed and stop-line assist. It blends in over a band (no step).
- The held speed is never passed: a faster car ahead is let go.
- Speeding up stays gentle all through the hold at LAUNCH_FREE_MPH or more, the model's own too (HOLD_A_MAX, gentler still with a car close
  ahead: FOLLOW_A_MAX), and it rises to that gradually (HOLD_JERK), not in one step: a car ahead that slowed you is
  followed back up to the held speed without chasing it, at the driver's own follow distance.
- Falling DROP_MPH below the held speed, or under MIN_MPH, with no car seen ahead and none close (within FOLLOW_GAP_S of following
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
  limit, and it happens within RESUME_WINDOW_S of moving off. Then it speeds up the driver's way (pickup_a(): PICKUP_MPH /
  PICKUP_A, tuned by hand, rising at PICKUP_JERK) to PICKUP_DONE_MPH under the locked speed; until the speed is
  back over the slowdown line a fall under RESUME_AGAIN_MPH ends it again (the next light).
- Safety pass (Dec 14 2026, so a lock never keeps the car going toward something):
  - firm braking at speed: the model's braking counts as firm earlier on the freeway (firm_a(): MODEL_FIRM_A in town,
    MODEL_FIRM_A_FAST from FIRM_FAST_MPH), so it's lifted less there.
  - slowing for a while: at SUSTAIN_MPH or more, the model slowing SUSTAIN_A or more for SUSTAIN_S without a break
    (stopped traffic too far ahead to be seen as a car) is not lifted until it eases back to SUSTAIN_CLEAR_A.
  - cut-ins: a car appearing within CUTIN_GAP_S ahead: no speeding up in hold for CUTIN_S.
  - the speed limit: a held speed more than LIMIT_MARGIN over a known speed limit: the model's slowing isn't lifted
    (the lock stays; it just stops overriding the model there).
  - the closing guard (selfdrive/controls/lib/closing_guard.py, in the planner, lock or not): brakes for a car ahead
    whose speed was misjudged, from how fast the gap really shrinks.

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
CEILING_MPH = 70  # never held over this: let go faster and the set speed is 70 (Dec 14, the driver's cap; was 80)
CEILING_KPH = 112  # ... the same in km/h (70 mph is 112.7: never over 70)
COAST_MPH = 1.0  # the car slowing more than this while the gas is "down" is a foot resting on the pedal: no hold
DROP_MPH = 10.0  # ... as does a real slowdown this far below the held speed (not one a car ahead made)
REFRESH_S = 0.5  # s between card's writes while a hold is on
FRESH_S = 1.5  # s a written hold stays good for the planner
POLL_S = 0.25  # s between the planner's looks at the file
PARAM_S = 2.0  # s between card's looks at the settings

MODEL_FIRM_A = -1.0  # m/s2: the model braking this firmly is braking for something: not lifted. Its holding back
                     # (drifting down to its own, slower speed) is gentler; a real slowdown also shows in its plan
MODEL_FIRM_BAND = 0.4  # m/s2: ... fully lifted from this much above it, -0.6 (blended in between)
MODEL_FIRM_A_FAST = -0.7  # m/s2: ... at freeway speed (firm_a()): fully lifted only from -0.3 (Dec 14 safety pass)
FIRM_SLOW_MPH, FIRM_FAST_MPH = 35.0, 60.0  # MODEL_FIRM_A up to the first, MODEL_FIRM_A_FAST from the second
SUSTAIN_MPH = 40.0  # at this speed or more ...
SUSTAIN_A = -0.4  # m/s2: ... the model slowing at least this much ...
SUSTAIN_S = 2.0  # s: ... this long without a break is slowing for something (stopped traffic too far to be seen as a
SUSTAIN_CLEAR_A = -0.1  # car): not lifted until it eases back to this
CUTIN_GAP_S = 2.0  # s: a car appearing this close (time gap at our speed, + FOLLOW_GAP_M) is a cut-in ...
CUTIN_S = 3.0  # s: ... no speeding up in hold for this long after it
CUTIN_JUMP_M = 10.0  # m: a car ahead this much closer than the last one (from one cycle to the next) is a new car
LIMIT_MARGIN = 4.7  # m/s (10.5 mph): a held speed more than this over a known speed limit: the model's slowing isn't lifted.
# The half mph is for rounding: at 4.47 (10 mph) exactly 10 over counted as more. Dec 17 2026, 40 held in a 30: the model
# drifted to 28-32 mph and the lock ended, twice. 11 over still counts
PLAN_S = 6.0  # s of the model's plan looked at ...
PLAN_SLACK = 4.5  # m/s (~10 mph): ... a planned speed this far below the speed now is a real slowdown: not lifted.
# (Was below the held speed. Dec 14 2026 night, freeway, lock 65: Chronos cruised at 53 mph planning ~55, which is 10 under
# 65, so it counted as a "real slowdown" and was never lifted; the driver had to set the lock again.)
PLAN_BAND = 1.5  # m/s: ... fully lifted from this much above it
# A red light: the model plans a full stop (STOP_V) from far out and starts with gentle slowing, which looked like its
# holding back and was lifted until it braked firmly or the stop came within PLAN_S: a later, harder stop. Now nothing
# is lifted while its plan has a full stop anywhere in it (stop-line assist uses the same STOP_V).
STOP_V = 0.3  # m/s: a planned speed under this is a planned full stop

FOLLOW_GAP_S = 3.0  # s: a car ahead this close (time gap at our speed, plus FOLLOW_GAP_M) counts as close ...
KEEP_GAP_S = 4.0  # s: ... and stays close until it's this far ahead
FOLLOW_GAP_M = 5.0
LEAD_KEEP_S = 2.0  # s: a car ahead seen (radar or camera, any distance) this recently: the model's slowing isn't lifted.
                   # Dec 14 9:29:26: at 70 mph the camera saw a ~50 mph car 117 m ahead, but judged it at 65-70 mph;
                   # DTRv6 eased off (-0.14 to -0.53) from 9:29:34 and the hold lifted that to ~0 until the driver
                   # braked hard at 9:29:40, 35-46 m behind it. Now the model slows for a car the moment it's seen
# A car ahead that isn't close and is pulling away doesn't stop the lift. Dec 14 2026 night, freeway, lock 60: a car
# 90-112 m ahead going 56-58 mph, Chronos held 55 behind it the whole time ("never accelerates when the lead car moves
# away"). The gap has to grow PULL_AWAY_M over PULL_AWAY_S (averaged over PULL_AWAY_AVG_S at each end, the camera's
# distance is noisy): a misjudged slower car (9:29:26 above) has a shrinking gap and still counts.
PULL_AWAY_S = 3.0  # s
PULL_AWAY_M = 2.0  # m
PULL_AWAY_AVG_S = 0.5  # s
# Room behind the car ahead. Dec 22 2026 drive, Chronos: with the lead 2+ mph faster and the car 3+ mph under the lock
# (154 s), the model asked for ~0 for 110 s and FOLLOW_A_MAX / HOLD_A_MAX held it to ~0.3 for the other 44 s, while the
# car-following plan (the MPC, always one of the planner's min()) had room for ~0.8. The driver: "a faster pickup once
# the lead car starts to accelerate". So the model's holding back is lifted behind a car that leaves room:
# - opening: it's ROOM_FASTER faster than us, not slowing, not nearer than ROOM_GAP_S, for ROOM_ON_S; or
# - far (not close) and going at least about our speed, not slowing.
# Both only while its speed is believable: the camera's speed for it is checked against how the measured gap really
# changes (our speed + the gap's rate). 9:29:26 above: judged at 65-70 mph, but the gap shrank like a 50 mph car's.
ROOM_FASTER, ROOM_STILL = 0.9, 0.2  # m/s (2 mph, 0.5 mph): faster than us by this to start, by this to stay
ROOM_FAR_SLOWER = 0.7  # m/s: a far car may be this much slower than us (we close in gently, the MPC takes over)
ROOM_GAP_S, ROOM_GAP_M = 0.8, 4.0  # not nearer than this (time gap at our speed + m)
ROOM_LEAD_A, ROOM_LEAD_A_OFF = -0.2, -0.4  # m/s2: the car ahead slowing more than this: not started, ended at once
ROOM_TRUST = 4.5  # m/s: the camera's speed for it may be this much over what the gap says. The camera's distance wobbles
# (Dec 22: under 4-6 m/s off nine times in ten); the misjudged car of 9:29:26 was 7-9 off
ROOM_SHRINK = 3.0  # m/s: the gap shrinking this fast: never room, whatever the camera says
ROOM_LOOK_S = 1.5  # s of the gap looked at
ROOM_ON_S = 0.5  # s it has to hold
ROOM_UP_S, ROOM_DOWN_S = 1.0, 0.5  # s to blend the lift in, and out when it only stops being faster
OPEN_A_MAX = 0.7  # m/s2: the most speeding up behind a car that's opening the gap ...
OPEN_JERK = 0.5  # m/s3: ... rising this fast

FOLLOW_A_MAX = 0.3  # m/s2: the most speeding up in hold while a car is close ahead (no chasing) ...
HOLD_A_MAX = 0.6  # m/s2: ... and with no car close ahead. It caps everything (the model too). Dec 13 drive, 6:38:04:
                  # a car ahead moved over, the old 0.8 cap asked for 0.8 at once and the Accord overshot to 1.58
                  # m/s2 (about double what was asked); the driver took over. Then 0.3 (0.25 following): 50 to 65 mph
                  # took ~22 s. Dec 14, the driver: "a tad bit faster" when a car moves away: 0.4 (0.3), ~17 s
                  # Dec 22: still too slow: 0.6, ~11 s, built up gradually (HOLD_JERK), not the step that overshot
LAUNCH_FREE_MPH = 20.0  # under this (pulling away from a stop, town speeds) the hold doesn't hold back the speeding up:
                        # Dec 15 2026 drive, 7:06, 7:14 and 7:16: a lock kept on through a stop behind a car held the
                        # pickup to FOLLOW_A_MAX (4 mph in 3.5 s while the car ahead was at 8 mph, the gap 4 -> 10 m);
                        # the driver pressed the gas every time ("slow pickup"). With no lock the model pulls away at
                        # ~1.9 m/s2, 0 to 15 mph in ~4 s. The gentle caps are for picking back up at speed; under this
                        # the cap is the driver's own pickup (pickup_a(): 1.8 m/s2, rising at PICKUP_JERK), car close or not
LAUNCH_EASE_JERK = 0.5  # m/s3: past LAUNCH_FREE_MPH the speeding up eases down to the hold's cap at most this fast
                        # (1.5 to 0.3 in ~2.4 s), not in one step
HOLD_JERK = 0.35  # m/s3: and the speeding up in hold rises to that cap at most this fast (0 to 0.6 in 1.7 s), not
                 # in one step (6:38:04 and 6:51:52 went from -0.15 to 0.8 at once; the car overshot to 1.3-1.6).
                 # The smoothest pickup of the drive (6:51:35, behind a car) built up like this: 0 to 0.36 in ~2.4 s,
                 # and the car followed it without overshooting

RESUME_PARAM = "SpeedLockResume"  # a hold a red-light stop ended comes back on when the car goes again
PEOPLE_PARAM = "SpeedLockPedestrian"  # a person or bike ahead ends the hold
STOPPED_V = 0.3  # m/s: standing still
RESUME_STOP_MAX_S = 120.0  # s: a longer stop and it doesn't come back
RESUME_WINDOW_S = 60.0  # s after moving off: not back on by then, it stays off
RESUME_MPH = 15.0  # back on at this speed or more ...
RESUME_TURN_DEG = 30.0  # ... unless the wheel turned this far (or a turn signal was on) since it ended
RESUME_PLAN_SLACK = 2.0  # m/s: ... or the model plans slowing more than this in the next PLAN_S s
RESUME_AGAIN_MPH = 10.0  # back on and still under the slowdown line: falling under this ends it again
PICKUP_JERK = 1.0  # m/s3: back on after a light, the speeding up rises to the driver's own curve this fast ...
PICKUP_DONE_MPH = 1.0  # ... until this close to the locked speed (then the usual gentle hold)
# Back on after a light: the most speeding up at each speed (tuned by hand). Dec 14 2026: the driver's own pickups from a
# stop took ~5 s from 15 to 30 mph; this table: ~4.8 s (lock 30), 30 mph in ~4.6 s and 40 in ~9 s (lock 50).
PICKUP_MPH = (15, 20, 25, 30, 40, 50, 70)
PICKUP_A = (1.8, 1.7, 1.4, 1.1, 0.9, 0.7, 0.5)  # m/s2
PICKUP_EASE_MPH = 5.0  # eases off over the last this many mph under the locked speed ...
PICKUP_EASE_A = 0.4  # m/s2: ... down to this
PICKUP_LEAD_S, PICKUP_LEAD_M = 4.0, 15.0  # picking up, a car ahead within this (time gap + m) has the model slow for it;
# one further up the road doesn't stop the driver's pickup (the car-following logic still handles it)
SPEED_LIMIT_MARGIN = LIMIT_MARGIN  # a held speed more than this (10 mph) over the map's speed limit doesn't come back.
# Was 0.5 m/s: Dec 14 2026 every comeback after a light was refused (30 held in a 25, 50 in a 45), so Chronos's own
# pull-away eased off at 22-25 mph (sitting at 24.6 with the set speed 30) and the driver had cars behind about to honk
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


def pickup_a(v_ego: float, v_hold: float) -> float:
  """Back on after a light: the most speeding up (m/s2) at v_ego on the way up to v_hold (PICKUP_MPH / PICKUP_A, easing
  off to PICKUP_EASE_A over the last PICKUP_EASE_MPH)."""
  mph, a = v_ego * MS_TO_MPH, PICKUP_A[-1]
  if mph <= PICKUP_MPH[0]:
    a = PICKUP_A[0]
  else:
    for i in range(1, len(PICKUP_MPH)):
      if mph <= PICKUP_MPH[i]:
        f = (mph - PICKUP_MPH[i - 1]) / (PICKUP_MPH[i] - PICKUP_MPH[i - 1])
        a = PICKUP_A[i - 1] + f * (PICKUP_A[i] - PICKUP_A[i - 1])
        break
  under = v_hold * MS_TO_MPH - mph
  if under < PICKUP_EASE_MPH:
    a = min(a, PICKUP_EASE_A + (a - PICKUP_EASE_A) * max(under, 0.0) / PICKUP_EASE_MPH)
  return a


def _clip01(x: float) -> float:
  return min(1.0, max(0.0, x))


def firm_a(v_ego: float | None) -> float:
  """How firmly the model must brake to not be lifted at all: MODEL_FIRM_A in town, MODEL_FIRM_A_FAST on the freeway
  (FIRM_SLOW_MPH to FIRM_FAST_MPH in between): at speed, milder braking already means something's up."""
  if v_ego is None:
    return MODEL_FIRM_A
  f = _clip01((v_ego * MS_TO_MPH - FIRM_SLOW_MPH) / (FIRM_FAST_MPH - FIRM_SLOW_MPH))
  return MODEL_FIRM_A + f * (MODEL_FIRM_A_FAST - MODEL_FIRM_A)


def lift(a_model: float, a_cruise: float, plan_min_v: float, v_hold: float, plan_stops: bool = False,
         v_ego: float | None = None) -> float:
  """The model's accel with its mild holding back lifted toward the cruise accel (a_cruise, toward the held speed).
  plan_min_v: the slowest speed in the model's plan over the next PLAN_S s. plan_stops: the model plans a full stop
  anywhere in its plan (a red light, a stop line): never lifted, so its early, gentle slowing for it goes through.
  v_ego: our speed, for the firm-braking line (firm_a())."""
  if a_cruise <= a_model or plan_stops:
    return a_model
  w = _clip01((a_model - firm_a(v_ego)) / MODEL_FIRM_BAND) * _clip01((plan_min_v - (v_hold - PLAN_SLACK)) / PLAN_BAND)
  return a_model + w * (a_cruise - a_model)


class PlannerHold:
  """The planner's side of a hold. update() every planner cycle: the held speed (m/s) while it's on, else None.
  close: a car is close ahead (the speeding up is capped at FOLLOW_A_MAX then, HOLD_A_MAX otherwise; a_max()).
  lift(): the model's accel lifted (lift()), with the numbers for the hold log kept. Each hold's numbers go in the
  hold log when it ends: how much of it was lifted, and how the model braked where it wasn't (to tune MODEL_FIRM_A)."""
  def __init__(self, reader: HoldReader | None = None, dt: float = 0.05, log=append_log,
               ended_path: Path | None = ENDED_PATH, settings=lambda: (True, True)):
    self.reader = reader if reader is not None else HoldReader()
    self.pickup = False  # back on after a light and not up to the locked speed yet: the driver's pickup (a_max())
    self.launch_ease = False  # came up through LAUNCH_FREE_MPH: easing down to the hold's cap (a_max())
    self.v_hold = 0.0
    self.dt, self.log, self.ended_path, self.settings = dt, log, ended_path, settings
    self.t = 0.0
    self.next_param = 0.0
    self.resume_on, self.people_on = True, True
    self.people_t = -1e9  # when a person or bike ahead was last seen
    self.pending: dict | None = None  # a hold a slowdown ended that may come back (resume)
    self.resumed = False  # back on, still under the slowdown line
    self.close = False
    self.lead_age = 1e9  # s since a car ahead (radar or camera) was last seen (lead_seen)
    self.prev_d: float | None = None  # last cycle's car-ahead distance (cut-ins)
    self.gaps: list[float] = []  # the car ahead's distance, every cycle for the last PULL_AWAY_S (pulling_away)
    self.pulling_away = False  # the car ahead is well ahead and the gap is growing: it doesn't stop the lift
    self.track: list[tuple[float, float]] = []  # (distance, our speed) of the same car ahead over the last ROOM_LOOK_S
    self.opening = False  # the car ahead is speeding up away from us (ROOM_*)
    self.open_s = 0.0  # s that has looked so
    self.room = 0.0  # 0 to 1: how much of the lift goes through behind a car
    self.open_ease = False  # was opening: easing down to the hold's cap (a_max())
    self.cutin_age = 1e9  # s since a car last cut in close ahead (a_max())
    self.v_ego = 0.0
    self.slow_s = 0.0  # s the model has been slowing SUSTAIN_A or more without a break (at SUSTAIN_MPH or more)
    self.sustained = False  # ... for SUSTAIN_S: not lifted until it eases to SUSTAIN_CLEAR_A
    self.over_limit = False  # the held speed is more than LIMIT_MARGIN over a known speed limit: nothing lifted
    self.ended: float | None = None  # the hold (its start) a real slowdown ended
    self.below = False  # under the slowdown line, kept through it (a car ahead made it)
    self.current: float | None = None  # the hold (its start) the numbers are for
    self.stats: dict = {}

  def reset(self) -> None:
    self.close = self.below = False
    self._no_room()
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
    self.ended, self.pending, self.resumed, self.below, self.pickup = None, None, True, False, True
    self._note_ended(None, 'back on')
    self.log({'ev': 'back on', 'mph': round(v_ego * MS_TO_MPH, 1), 'held_mph': round(v_hold * MS_TO_MPH),
              'stop_s': p.get('stop_s')})
    return True

  def update(self, v_ego: float, gas: bool, lead_present: bool, d_rel: float, plan_min_v: float | None = None,
             plan_stops: bool = False, speed_limit: float | None = None, v_lead: float | None = None,
             a_lead: float = 0.0) -> float | None:
    """v_lead, a_lead: the car ahead's speed and accel (m/s, m/s2); without a speed there's never room (ROOM_*)."""
    gap_s = KEEP_GAP_S if self.close else FOLLOW_GAP_S
    self.close = bool(lead_present) and d_rel <= gap_s * max(v_ego, 0.0) + FOLLOW_GAP_M
    self.lead_age = 0.0 if lead_present else self.lead_age + self.dt
    self.cutin_age += self.dt
    self.v_ego = v_ego
    if lead_present and d_rel <= CUTIN_GAP_S * max(v_ego, 0.0) + FOLLOW_GAP_M and \
       (self.prev_d is None or self.prev_d - d_rel > CUTIN_JUMP_M):
      self.cutin_age = 0.0  # a car appeared close ahead (a cut-in): no speeding up for CUTIN_S
    self._track_gap(lead_present, d_rel, v_ego)
    self._track_room(lead_present, d_rel, v_ego, v_lead, a_lead)
    self.prev_d = d_rel if lead_present else None
    h = self.reader.hold()
    self.over_limit = h is not None and speed_limit is not None and speed_limit > 0 and h[0] > speed_limit + LIMIT_MARGIN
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
    self.v_hold = v_hold
    if self.pickup and (v_ego * MS_TO_MPH >= v_hold * MS_TO_MPH - PICKUP_DONE_MPH or gas):
      self.pickup = False  # up to the locked speed (or the driver took it): the usual gentle hold from here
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
    if below and not self.below and not gas and not self.close and not self.lead_seen:
      self.ended, self.below, self.resumed = since, False, False  # a real slowdown: an exit, a curve, a stop, traffic
      self._finish(f'real slowdown, no car close ahead ({mph:.0f} mph)')
      self._note_ended(since, 'slowdown')
      if self.resume_on:  # it may come back after the stop (observe(), _try_resume())
        self.pending = {'since': since, 'stopped_at': None, 'moving_at': None, 'no': None}
      return None
    self.below = below and (self.below or not gas)  # crossed with a car close ahead (or the gas down): kept
    return v_hold

  def _track_gap(self, lead_present: bool, d_rel: float, v_ego: float) -> None:
    """pulling_away: the car ahead isn't close and its gap grew PULL_AWAY_M over the last PULL_AWAY_S."""
    if not lead_present or (self.prev_d is not None and abs(self.prev_d - d_rel) > CUTIN_JUMP_M):
      self.gaps = []  # no car, or a different one: start over
    if lead_present:
      self.gaps.append(d_rel)
    n, k = int(round(PULL_AWAY_S / self.dt)) + 1, max(1, int(round(PULL_AWAY_AVG_S / self.dt)))
    del self.gaps[:-n]
    far = lead_present and not self.close  # past FOLLOW_GAP_S (KEEP_GAP_S once it was close)
    self.pulling_away = far and len(self.gaps) >= n and \
      sum(self.gaps[-k:]) / k - sum(self.gaps[:k]) / k >= PULL_AWAY_M

  def _no_room(self) -> None:
    self.opening, self.open_s, self.room, self.track = False, 0.0, 0.0, []

  def _track_room(self, lead_present: bool, d_rel: float, v_ego: float, v_lead: float | None, a_lead: float) -> None:
    """room, opening: the car ahead leaves room to speed up (ROOM_*). Gone at once when it slows, cuts in, changes or its
    speed isn't believable; blended out when it only stops being faster."""
    if not lead_present or v_lead is None or a_lead < ROOM_LEAD_A_OFF or \
       (self.prev_d is not None and abs(self.prev_d - d_rel) > CUTIN_JUMP_M):
      self._no_room()
      return
    self.track.append((d_rel, v_ego))
    n = int(round(ROOM_LOOK_S / self.dt)) + 1
    del self.track[:-n]
    if len(self.track) < n:
      return  # not seen long enough
    if self.cut_in:
      self.opening, self.open_s, self.room = False, 0.0, 0.0
      return
    k = max(1, n // 4)
    gap_rate = (sum(d for d, _ in self.track[-k:]) - sum(d for d, _ in self.track[:k])) / k / ((n - k) * self.dt)
    if gap_rate < -ROOM_SHRINK:
      self.opening, self.open_s, self.room = False, 0.0, 0.0
      return
    trust = v_lead - (sum(v for _, v in self.track) / n + gap_rate) <= ROOM_TRUST  # else the gap says it's slower
    faster = v_lead - v_ego
    enough = d_rel >= ROOM_GAP_S * v_ego + ROOM_GAP_M
    ok = enough and trust and (faster >= ROOM_STILL if self.opening else faster >= ROOM_FASTER and a_lead >= ROOM_LEAD_A)
    self.open_s = self.open_s + self.dt if ok else 0.0
    self.opening = ok and (self.opening or self.open_s >= ROOM_ON_S)
    far = trust and not self.close and faster >= -ROOM_FAR_SLOWER and a_lead >= ROOM_LEAD_A
    step = self.dt / ROOM_UP_S if self.opening or far else -self.dt / ROOM_DOWN_S
    self.room = _clip01(self.room + step)

  @property
  def lead_seen(self) -> bool:
    """A car ahead (radar or camera) now or in the last LEAD_KEEP_S: the model's braking is its own (lift())."""
    return self.lead_age <= LEAD_KEEP_S

  def a_max(self, a_prev: float | None = None) -> float:
    """The most speeding up in hold: FOLLOW_A_MAX behind a close car, else HOLD_A_MAX. With a_prev (the planner's
    last output), it also rises from there (from 0 when braking) at most HOLD_JERK. Under LAUNCH_FREE_MPH (pulling
    away from a stop, a car close ahead or not) the driver's own pickup instead (pickup_a(), PICKUP_JERK); coming up
    past it, the speeding up eases down to the cap at LAUNCH_EASE_JERK."""
    cap = FOLLOW_A_MAX if self.close else HOLD_A_MAX
    jerk = HOLD_JERK
    if self.opening:  # the car ahead is speeding up away from us
      cap, jerk = max(cap, OPEN_A_MAX), OPEN_JERK
      self.open_ease = True
    launch = self.v_ego * MS_TO_MPH < LAUNCH_FREE_MPH
    if (self.pickup and not self.close) or launch:  # back on after a light, or pulling away: the driver's pickup
      cap, jerk = max(cap, pickup_a(self.v_ego, self.v_hold)), PICKUP_JERK
      self.launch_ease = self.launch_ease or launch
    if self.cut_in:
      cap = 0.0  # a car just cut in close ahead: no speeding up
    if a_prev is None:
      return cap
    out = min(cap, max(a_prev, 0.0) + jerk * self.dt)
    if self.launch_ease and not launch and not self.cut_in:  # just came up past LAUNCH_FREE_MPH
      if a_prev > out:
        return max(out, a_prev - LAUNCH_EASE_JERK * self.dt)
      self.launch_ease = False  # down to the cap: the hold's usual limits from here
    if self.open_ease and not self.opening and not launch:  # it stopped opening the gap: no step down to the cap either
      if a_prev > out and not self.cut_in:
        return max(out, a_prev - LAUNCH_EASE_JERK * self.dt)
      self.open_ease = False
    return out

  @property
  def cut_in(self) -> bool:
    return self.cutin_age <= CUTIN_S

  def _sustain(self, a_model: float) -> bool:
    """The model has slowed SUSTAIN_A or more for SUSTAIN_S without a break at freeway speed (stopped traffic far ahead,
    say): it's slowing for something, not lifted until it eases back to SUSTAIN_CLEAR_A."""
    if self.v_ego * MS_TO_MPH < SUSTAIN_MPH or a_model > SUSTAIN_CLEAR_A:
      self.slow_s, self.sustained = 0.0, False
    elif a_model <= SUSTAIN_A:
      self.slow_s += self.dt
      self.sustained = self.sustained or self.slow_s >= SUSTAIN_S
    return self.sustained

  def lift(self, a_model: float, a_cruise: float, plan_min_v: float, v_hold: float, plan_stops: bool = False) -> float:
    sustained = self._sustain(a_model)
    lead = self.lead_seen and not self.pulling_away  # a car well ahead pulling away: lifted (PULL_AWAY_*)
    if self.pickup:  # picking up after a light: only a car near enough ahead counts
      lead = self.prev_d is not None and self.prev_d <= PICKUP_LEAD_S * self.v_ego + PICKUP_LEAD_M
    own = lead or sustained or self.over_limit  # the model's slowing is its own: not lifted
    v_ref = min(v_hold, self.v_ego)  # a real slowdown is one under the speed now (PLAN_SLACK)
    w = 0.0 if sustained or self.over_limit else self.room if lead else 1.0  # behind a car: as far as it leaves room
    out = a_model + w * (lift(a_model, a_cruise, plan_min_v, v_ref, plan_stops, self.v_ego) - a_model)
    st = self.stats
    if st and a_cruise > a_model:  # the model was holding back: lifted, or why not
      if lead and w > 0.5:
        st['room_s'] = round(st.get('room_s', 0.0) + self.dt, 2)  # lifted behind a car that left room
      elif own:
        why = 'lead_s' if lead else 'sustain_s' if sustained else 'limit_s'
        st[why] = round(st.get(why, 0.0) + self.dt, 2)  # a car ahead, slowing for a while, over the limit: as it liked
      elif plan_stops:
        st['stop_s'] = round(st.get('stop_s', 0.0) + self.dt, 2)  # slowing for a planned stop (a red light)
      elif out > a_model + 0.5 * (a_cruise - a_model):
        st['lifted_s'] += self.dt
      elif a_model < firm_a(self.v_ego) + MODEL_FIRM_BAND:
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
    self.pickup = False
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


# this model's tuning (model_profiles.py): the constants above are Chronos's, a model with no profile uses them
from openpilot.selfdrive.controls.lib import model_profiles  # noqa: E402
model_profiles.apply(globals(), "speed_lock")
