"""Stop-line assist: firmer, earlier braking when Experimental Mode stops for a light, stop line or stop sign.

In Experimental Mode the driving model decides where to stop. Drive logs and video showed two problems:
  - red lights: the model's stopping point can be a few metres past the line (stopped on the crosswalk at night)
  - stop signs: the model plans a rolling stop, slowing to ~2 m/s and driving on, never planning zero speed
This aims ~5 m short of the model's stopping point and, at stop signs, turns the rolling stop into a full stop.

Two triggers, both only with no lead car at or before the stop:
  - full stop: the model's planned speed reaches ~0 within its horizon (lights, lines)
  - rolling stop (unless CaliforniaStop is on): the model plans to slow below ROLL_V close ahead while we are at moderate speed,
    AND the car's own Traffic Sign Recognition reported a stop sign within SIGN_MEMORY (fresh messages only).
    Without that confirmation (other cars, decoder not running, stale data) no stop-sign stop happens.
    Once committed, the stop point is latched by odometry, because the model plans to accelerate through and would
    otherwise pull the car along. Once stopped, the car stays stopped until the driver presses the gas (or
    disengages): it never drives on from a stop sign by itself. The braking tapers off over the last
    ~7 mph (TAIL_V) so the stop settles gently instead of ending with a dip-and-rebound.
Red lights (YoloRedLight: the red light detector on the wide camera, stopsignd.py): once it confirms a red light of
ours it coasts (off the gas), follows the model's own slowdown as soon as the model wants one, and once the model plans
the slow or stop point finishes it as a full stop just short of that point (RED_STOP_MARGIN), braking the way the
driver does (RED_DRIVER_CURVE, from their own red-light stops), never less than the model. If the light goes green before the car has stopped (the red gone and the model
planning to keep going) it lets go. Once stopped, the car waits until the driver presses the gas. If the model doesn't
want to slow within a few seconds the coast lets go: it never stops the car by itself. City streets only: never on a freeway (by the
map's speed limit or road name, or without the map by speed, as the drive narrator does).
Full stops (lights) use the same tapered profile, aiming STOP_MARGIN short of the model's stop only up to a comfortable
decel (see LIGHT_COMFORT_DECEL) and never letting the car reach the model's own stop point.

Matching the reference (stop_reference.py): with any model other than the reference (Fairy Tale, from the stop
recorder's saved stops), lights and latched stop-sign stops follow the reference's coast and braking instead: the
model's own braking may then be eased (by at most SOFTEN_MAX, so it coasts where Fairy Tale coasted) as well as firmed,
always enough to stop before the model's own stop point, and only with no lead before the stop. The reference model
itself keeps the assist exactly as below.

Otherwise only ever adds braking, never throttle: the output is min(model accel, assist command). The assist command is capped
(speed-dependent, -3.0 m/s2 at speed easing to -1.8 near standstill) and jerk-limited. Gas, a lead appearing before the
stop, leaving Experimental Mode or disengaging cancels it. Any internal error disables it for the drive.
"""
import json
import os
import re
import time

import numpy as np

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.controls.lib.redlight_recorder import DriverCurveWatch
from openpilot.selfdrive.controls.lib.stop_reference import Curve, ReferenceWatch, active_model_name, match_accel

STOP_V = 0.3  # m/s: model speed treated as a planned full stop
STOP_FRACTION = 0.90  # aim for 90% of the model's stopping distance ...
STOP_MARGIN = 4.5  # ... minus this many metres: converges ~5 m short of the model's stop. Drive video (night, faint
                   # line) showed the model's stop point 3-5 m too far: the car stopped on the crosswalk.
MIN_TARGET_DIST = 0.3  # m
MIN_SPEED = 1.0  # m/s: below this the normal stopping logic finishes a full-stop plan
ENGAGE_DECEL = -0.6  # m/s2: full-stop trigger only steps in once the required decel is at least this firm
# Lights: the model's stop point often keeps moving ahead as we approach (drive log: still 8 m out at 9 mph, 4 m at
# 7 mph), so aiming a fixed STOP_MARGIN short of it chased a receding target and braked up to -2.2 m/s2 near the line.
# The margin is now only pursued up to LIGHT_COMFORT_DECEL; beyond that we only brake as hard as needed to stop
# LIGHT_HARD_GAP before the model's own stop point (the model would stop there anyway).
LIGHT_COMFORT_DECEL = 1.6  # m/s2
LIGHT_HARD_GAP = 1.0  # m

# rolling stops (stop signs): the model slows below ROLL_V close ahead and drives on
ROLL_V = 2.6  # m/s: planned minimum speed that counts as a rolling stop
ROLL_MAX_DIST = 35.0  # m: only when the slow point is this close (red lights commit to a full stop before this)
ROLL_MIN_DIST = 2.0  # m
ROLL_SPEED = (3.0, 12.0)  # m/s: our speed range for the rolling-stop trigger
COOLDOWN_DIST = 15.0  # m to travel after a stop-sign stop before another can trigger
STANDSTILL_V = 0.15  # m/s
HOLD_ACCEL = -1.0  # m/s2 while holding at the stop
OVERSHOOT_RELEASE = 3.0  # m: if we are this far past the latched stop and still moving, let go (don't stop mid-intersection)
LATCH_TIMEOUT = 10.0  # s: a latched stop-sign stop that hasn't reached a standstill by then is let go

A_MIN = -3.0  # m/s2: firmest the assist will ask for (car limit is -3.5)
# ...and less near the end of the stop, so the extra braking happens early rather than as a jab at walking pace
A_MIN_BP_V = [2.0, 4.0, 8.0]  # m/s
A_MIN_V = [-1.8, -2.2, A_MIN]  # m/s2
JERK = 2.5  # m/s3: how fast the assist command may firm up
RELEASE_JERK = 4.0  # m/s3: how fast it may let go
LEAD_CLEARANCE = 5.0  # m: a lead within stop point + this means the stop is for the lead, not a line
TSR_SERVICE = 'customReservedRawData1'  # honda_objectd: header (version=2, tsr_code) + tracked objects
TSR_VERSION, TSR_STOP = 2, 121  # car's Traffic Sign Recognition code for a stop sign
YOLO_VERSION = 1  # stopsignd.py's message: (version, stop 0/1, score %, box height / 4)
YOLO_SERVICE = 'customReservedRawData2'  # stopsignd: the narrow road camera's stop signs (YOLO), small model only
SIGN_MEMORY = 3.0  # s: a stop sign recognised this recently confirms a rolling stop as a stop sign
YOLO_SIGN_MEMORY = 6.0  # s: the same for YOLO: the narrow camera sees the sign from further out (and ~2 checks a
                        # second on the comma), often well before the model starts slowing for it
RED_MEMORY = 2.5  # s: a red light confirmed this recently (the wide camera is checked about once a second when it
                  # takes turns with the narrow one for stop signs)
RED_SLOW_V = 4.5  # m/s (~10 mph): the model has to be planning to slow below this ...
RED_MAX_DIST = 60.0  # m: ... with the slow point this close
RED_SPEED = (2.0, 20.0)  # m/s: our speed range (up to ~45 mph)
# Red lights, the detector first (Dec 11 evening drive: at night the model wanted to slow ~2 s after the detector
# saw the red, the planner held the speed 3 s longer, then braked -2 m/s2 twice and stopped past the line):
#   1. coast: once a red of ours is confirmed (no lead at all, city streets), off the gas at RED_COAST_DECEL
#   2. the model kicks in (desired acceleration RED_EASE_AGREE_A or lower, or its plan slowing): follow its own
#      slowdown, which the planner lags
#   3. the stop: once the model plans the slow or stop point, a latched stop short of it (the lights' margin, before
#      the line), ending a little firmer (RED_TAIL_A) so it settles before the line instead of creeping to it
# If the model doesn't kick in within RED_EASE_WAIT the coast lets go for this red. It never stops the car by itself.
RED_COAST_DECEL = -0.3  # m/s2: off the gas
RED_EASE_WAIT = 4.0  # s
RED_EASE_AGREE = 1.0  # m/s: the plan slowing this much below our speed within RED_MAX_DIST ...
RED_EASE_AGREE_A = -0.3  # m/s2: ... or the model's own desired acceleration this low: the model's slowdown at hand
RED_TAIL_A = (1.1, 2.0)  # m/s2 of braking at standstill, at TAIL_V: a little firmer at the end than TAIL_A
RED_TAIL_MIN = 0.5  # with room to spare the red-light tail eases to this share of RED_TAIL_A, so it reaches the point
# The red-light stop brakes like the driver: a curve from the driver's own red-light stops (Dec 11 evening, 5 stops in
# SF from ~25 mph, no car ahead): at each speed how far from the stop they were and how hard they braked. Gentle from
# far out (-0.8 m/s2 ~50 m out at 25 mph), firmer as the speed drops (about -1.9 at 6-7 mph), easing to -1.2 at the
# end; a short coast first (-0.36). stop_reference.match_accel steers the stop onto it: more room than the driver had
# at this speed, coast; on or behind it, the driver's braking (firmer the further behind, up to RED_DRIVER_MAX).
# (Dec 11 with the old profile: -0.1 from the model became -1.9 at 8 mph, -1.8 became -2.4; the driver took over.)
_RED_V = [  # m/s
  0, 0.25, 0.75, 1.25, 1.75, 2.25, 2.75, 3.25, 3.75, 4.25, 4.75, 5.25, 5.75, 6.25, 6.75, 7.25, 7.75, 8.25,
  8.75, 9.25, 9.75, 10.25, 10.75, 11.25, 11.75]
_RED_D = [  # m to the stop
  0, 0, 0.2, 0.4, 0.8, 1.4, 2, 2.7, 3.5, 4.8, 5.6, 8.2, 11.4, 13.7, 13.7, 14.4, 19.7, 24.1, 26.7, 31.1, 36.6,
  42.5, 46.5, 46.7, 51.2]
_RED_A = [  # m/s2 of braking there
  -1.21, -1.32, -1.53, -1.68, -1.74, -1.73, -1.89, -1.88, -1.77, -1.65, -1.54, -1.5, -1.36, -1.37, -1.34,
  -1.25, -1.18, -1.13, -1.1, -0.99, -0.87, -0.8, -0.78, -0.76, -0.76]
RED_DRIVER_CURVE = Curve(np.array(_RED_V), np.array(_RED_D), np.array(_RED_A), a_coast=-0.36, stops=5)
RED_CRAWL_ROOM, RED_CRAWL_MIN = 2.0, 0.5  # m, m/s2: see _red_accel
RED_DRIVER_MAX = 2.5  # m/s2: the driver's firmest on those stops; never more. If that isn't enough the stop is the model's
RED_STOP_MARGIN = 1.5  # m short of the model's stop (or slow) point (was the lights' 90% - 4.5 m: ~5 m short at 20:37, the
                       # driver rolled up the rest)
RED_LATCH_TIMEOUT = 20.0  # s: a red-light stop starts up to RED_MAX_DIST out, so a slow approach takes longer than LATCH_TIMEOUT
RED_GO_SLACK = 0.3  # m/s: before the car has stopped, a red-light stop lets go once the red is gone and the model plans
                    # to keep going (its plan staying this close to our speed, not asking to brake), so it never stops on a green
FREEWAY_LIMIT = 50.0 / 2.23694  # m/s: with the map, a speed limit this high or more is a freeway (drive narrator's rule)
FREEWAY_NAME = re.compile(r"\b(I-\d+|Interstate|US[- ]\d+|Freeway|Fwy|Expressway|Expy)\b", re.IGNORECASE)
FREEWAY_NO_MAP_V = 45.0 / 2.23694  # m/s: without the map (no GPS fix, no map data), this fast counts as a freeway
RED_NOTE_PATH = '/dev/shm/red_light_stop.json'  # {'id', 'time' (monotonic)}: the drive narrator's icon and chime


def write_red_note(n: int, path: str = RED_NOTE_PATH) -> None:
  """Tell the screen a red-light stop was committed (red light icon + chime). Never fails the planner."""
  try:
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
      json.dump({'id': n, 'time': time.monotonic()}, f)
    os.replace(tmp, path)
  except OSError:
    pass


SIGN_COMFORT_DECEL = 2.2  # m/s2: if the sign is confirmed late, stop a little closer (never past the slow point) rather than brake harder
SIGN_SLOW_POINT_GAP = 1.0  # m: the stop is always at least this far before the model's slow point
# stop signs aim half as far short of the model's slow point as lights do (lights: 90% - 4.5 m, ~8 m short at 35 m).
# Driver feedback: stops ended too far back from the sign; this halves that gap to ~4 m.
SIGN_STOP_FRACTION = 0.95
SIGN_STOP_MARGIN = 2.25  # m
# stop-sign stops ease off at the end, like a driver feathering the brake, instead of holding ~2 m/s2 down to walking
# pace and letting go all at once (drive logs: -1.8..-2.3 m/s2 held to ~1 m/s, then a dip-and-rebound at the stop).
# Below TAIL_V the decel tapers linearly from TAIL_A[1] to TAIL_A[0] at standstill; the approach above TAIL_V
# brakes slightly earlier to leave room for that tail, so the car still stops at the same point.
TAIL_V = 3.0  # m/s (~7 mph)
TAIL_A = (0.7, 1.6)  # m/s2 of braking at standstill, at TAIL_V (enough at the end to settle, not creep)
_TAIL_K = (TAIL_A[1] - TAIL_A[0]) / TAIL_V
SOFTEN_MAX = 1.0  # m/s2: matching the reference eases a model's braking by at most this
MATCH_GAP = 0.3  # m: matched light stops aim this much short of the model's point (the car's lag)
MATCH_DONE = 0.05  # m/s2: after a matched stop, back on the model's own accel once this close to it


def _floor(v_ego: float) -> float:
  return float(np.interp(v_ego, A_MIN_BP_V, A_MIN_V))


def _tail_a(v: float, tail=TAIL_A) -> float:
  """Braking (positive) on the tapered tail at speed v."""
  return tail[0] + (tail[1] - tail[0]) / TAIL_V * v


def _tail_dist(v: float, tail=TAIL_A) -> float:
  """Distance to standstill from speed v (<= TAIL_V) following the tapered tail: integral of u / a(u) du."""
  k = (tail[1] - tail[0]) / TAIL_V
  v = min(max(v, 0.0), TAIL_V)
  return v / k - tail[0] / k ** 2 * float(np.log1p(k * v / tail[0]))


def _sign_decel(v_ego: float, remaining: float, tail=TAIL_A) -> float:
  """Acceleration to stop at `remaining` metres: steady braking down to TAIL_V, then the tapered tail.
  Closed loop on position: above TAIL_V it adjusts either way; on the tail it only ever firms up if short of room
  (with spare room it keeps the tail and stops a few tens of cm early rather than creeping in)."""
  remaining = max(remaining, MIN_TARGET_DIST)
  if v_ego > TAIL_V:
    room = remaining - _tail_dist(TAIL_V, tail)
    if room > 0.5:
      a = -(v_ego * v_ego - TAIL_V * TAIL_V) / (2.0 * room)
    else:  # no room left for a tail: plain constant-decel stop
      a = -v_ego * v_ego / (2.0 * remaining)
  else:
    ratio = _tail_dist(v_ego, tail) / remaining
    if tail is RED_TAIL_A:  # red lights: aim at the point, softer with room to spare, the firm settle only at the end
      a = -_tail_a(v_ego, tail) * float(np.clip(ratio, RED_TAIL_MIN, 2.0))
    else:
      a = -_tail_a(v_ego, tail) * max(1.0, ratio)  # firmer only if short of room, never softer
  return max(min(a, 0.0), _floor(v_ego))


class StopLineAssist:
  def __init__(self, dt: float):
    self.dt = dt
    self.params = Params()
    self.enabled = self.params.get_bool("StopLineAssist")
    self.sign_enabled = not self.params.get_bool("CaliforniaStop")
    self.yolo_only = self.params.get_bool("YoloStopSign")  # testing YOLO: the car's own stop signs are ignored
    self.counter = 0
    self.failed = False  # any unexpected error switches the assist off for the drive; planning continues untouched

    self.odo = 0.0
    self.cmd = 0.0  # assist's own acceleration command while active
    self.active = False
    self.sign_stop_at: float | None = None  # odometer position of a latched stop-sign stop
    self.hold_t = 0.0
    self.latch_t = 0.0
    self.held = False  # stopped at a stop sign: stays stopped until the gas (or disengaging)
    self.cooldown_until = -1.0
    self.t = 0.0
    self.sign_seen_t = -1e9
    self.tsr_mono = 0
    self.yolo_mono = 0
    self.yolo_seen_t = -1e9
    self.red_enabled = self.params.get_bool("YoloRedLight")
    self.red_seen_t = -1e9
    self.ref_watch = ReferenceWatch()
    self.red_curve_watch = DriverCurveWatch()  # the curve learned on the comma from the driver's own stops
    self.red_curve = RED_DRIVER_CURVE
    self.red_learner = self.params.get_bool("RedLightLearner")  # off: always the built-in curve
    self.ref = None
    self.model_name = ''
    self.matching = False  # this model isn't the reference: its stops follow the reference
    self.match_now = False  # this frame's target is a matched one
    self.match_mode = False  # the command is a matched one (may be softer than the model)

  # ------------------------------------------------------------ triggers
  @staticmethod
  def _plan(sm):
    model = sm['modelV2']
    v = np.asarray(model.velocity.x, dtype=np.float64)
    x = np.asarray(model.position.x, dtype=np.float64)
    if v.size == 0 or x.size != v.size:
      return None, None
    return v, x

  @staticmethod
  def _lead_before(sm, dist: float) -> bool:
    lead = sm['radarState'].leadOne
    return bool(lead.present and lead.dRel < dist + LEAD_CLEARANCE)

  def _full_stop_target(self, sm, v_ego: float, v, x) -> float | None:
    """Decel to stop before a light/line the model already plans to stop at."""
    if v_ego < MIN_SPEED:
      return None
    stopped = np.nonzero(v < STOP_V)[0]
    if stopped.size == 0:
      return None
    stop_x = float(x[stopped[0]])
    if self._lead_before(sm, stop_x):
      return None
    curve = self.ref.curve('light') if self.matching and self.ref is not None else None
    if curve is not None:
      k = int(stopped[0])
      if k > 0 and v[k - 1] > v[k]:  # where the plan crosses STOP_V, between its points (they're metres apart)
        stop_x = float(x[k - 1] + (x[k] - x[k - 1]) * (v[k - 1] - STOP_V) / (v[k - 1] - v[k]))
      # stop like the reference, at the model's stop point (less this model's offset: one that stops past the line)
      a = match_accel(curve, v_ego, stop_x - self.ref.offset(self.model_name) - MATCH_GAP)
      # the safety net: always enough to stop before the model's own point. It only bites once that needs more than
      # the reference's firmest braking, so the coast before the brake comes in stays (the curve brakes in time).
      need = v_ego * v_ego / (2.0 * max(stop_x - LIGHT_HARD_GAP, MIN_TARGET_DIST))
      if v_ego > TAIL_V and need > curve.peak:
        a = min(a, -need)
      self.match_now = True
      return max(a, _floor(v_ego))
    target = max(MIN_TARGET_DIST, STOP_FRACTION * stop_x - STOP_MARGIN)
    if -v_ego * v_ego / (2.0 * target) > ENGAGE_DECEL:
      return None
    comfort = min(LIGHT_COMFORT_DECEL, _tail_a(v_ego))  # eases off in the last ~7 mph like the stop-sign tail
    a_margin = max(_sign_decel(v_ego, target), -comfort)  # aim short of the model, comfortably
    a_bound = _sign_decel(v_ego, stop_x - LIGHT_HARD_GAP)  # but always stop before the model's own stop point
    a = min(a_margin, a_bound)
    if v_ego <= TAIL_V:
      # last ~7 mph: the model's stop point jumps around at walking pace (log 0000021b/6: "1.5 m ahead" at 3 mph while
      # the model itself braked 0.9 m/s2 and stopped fine), so chasing it gave a 1.8 m/s2 jab at the end. Cap at the
      # gentle tail; the output is still min(model, assist), so we never stop later than the model would.
      a = max(a, -_tail_a(v_ego))
    return a

  def _rolling_stop_dist(self, sm, v_ego: float, v, x) -> float | None:
    """Distance to stop at if the model is planning a rolling stop (stop sign), else None."""
    if not (ROLL_SPEED[0] < v_ego < ROLL_SPEED[1]) or self.odo < self.cooldown_until:
      return None
    i = int(np.argmin(v))
    if v[i] >= ROLL_V or v[i] < STOP_V:  # a planned full stop is handled by the full-stop trigger
      return None
    slow_x = float(x[i])
    if not (ROLL_MIN_DIST < slow_x < ROLL_MAX_DIST) or self._lead_before(sm, slow_x):
      return None
    dist = max(MIN_TARGET_DIST, SIGN_STOP_FRACTION * slow_x - SIGN_STOP_MARGIN)
    # confirmed late (close to the sign): ease the stop point toward the slow point instead of braking harder
    comfortable = max(v_ego * v_ego - TAIL_V * TAIL_V, 0.0) / (2.0 * SIGN_COMFORT_DECEL) + _tail_dist(min(v_ego, TAIL_V))
    return max(dist, min(comfortable, slow_x - SIGN_SLOW_POINT_GAP))

  def _update_sign(self, sm):
    """Remember when a *fresh* message last reported a stop sign; stale data can't confirm anything.
    Either source confirms: the car's own sign recognition, or the narrow road camera's YOLO (stopsignd.py).
    With YoloStopSign on, only YOLO does: the car's own camera is left out so it can't mix into the YOLO test."""
    if not hasattr(sm, 'logMonoTime'):
      return
    mono = sm.logMonoTime[TSR_SERVICE]
    if not getattr(self, 'yolo_only', False) and mono != 0 and mono != self.tsr_mono:
      self.tsr_mono = mono
      raw = bytes(sm[TSR_SERVICE])
      if len(raw) >= 2 and raw[0] == TSR_VERSION and raw[1] == TSR_STOP:
        self.sign_seen_t = self.t
    mono = sm.logMonoTime[YOLO_SERVICE] if YOLO_SERVICE in sm.logMonoTime else 0
    if mono != 0 and mono != self.yolo_mono:
      self.yolo_mono = mono
      raw = bytes(sm[YOLO_SERVICE])
      if len(raw) >= 2 and raw[0] == YOLO_VERSION and raw[1] == 1:
        self.yolo_seen_t = self.t
      if len(raw) >= 5 and raw[0] == YOLO_VERSION and raw[4] == 1:
        self.red_seen_t = self.t

  def _sign_confirmed(self) -> bool:
    return (self.t - self.sign_seen_t < SIGN_MEMORY or
            self.t - getattr(self, 'yolo_seen_t', -1e9) < YOLO_SIGN_MEMORY)

  def _red_confirmed(self) -> bool:
    return getattr(self, 'red_enabled', False) and self.t - getattr(self, 'red_seen_t', -1e9) < RED_MEMORY

  @staticmethod
  def _on_freeway(sm, v_ego: float) -> bool:
    """By the map where it knows the road (a high speed limit, or a freeway's name), else by speed."""
    try:
      if sm.alive['liveMapDataSP'] and sm.valid['liveMapDataSP']:
        lmd = sm['liveMapDataSP']
        name = str(lmd.roadName)
        if lmd.speedLimitValid or name:
          return bool((lmd.speedLimitValid and lmd.speedLimit >= FREEWAY_LIMIT) or FREEWAY_NAME.search(name))
    except (AttributeError, KeyError, TypeError):
      pass
    return v_ego >= FREEWAY_NO_MAP_V

  def _red_light_dist(self, sm, v_ego: float, v, x) -> float | None:
    """Distance to stop at if YOLO's red light is ours and the model is already slowing for it, else None."""
    if not (RED_SPEED[0] < v_ego < RED_SPEED[1]) or self.odo < self.cooldown_until:
      return None
    i = int(np.argmin(v))
    if v[i] >= RED_SLOW_V or v[i] > v_ego - 0.5:  # not slowing
      return None
    slow_x = float(x[int(np.nonzero(v < STOP_V)[0][0])] if v[i] < STOP_V else x[i])  # a planned stop: its point
    if not (ROLL_MIN_DIST < slow_x < RED_MAX_DIST):
      return None
    if sm['radarState'].leadOne.present:  # any lead car, however far: the model follows it, a red light never starts a stop
      return None
    if self._on_freeway(sm, v_ego):
      return None
    dist = max(MIN_TARGET_DIST, slow_x - RED_STOP_MARGIN)  # just short of the model's point: at the line, not 5 m back
    comfortable = (max(v_ego * v_ego - TAIL_V * TAIL_V, 0.0) / (2.0 * SIGN_COMFORT_DECEL)
                   + _tail_dist(min(v_ego, TAIL_V), RED_TAIL_A))
    return max(dist, min(comfortable, slow_x - SIGN_SLOW_POINT_GAP))

  # ------------------------------------------------------------ update
  def _target(self, sm, v_ego: float) -> float | None:
    ss = sm['selfdriveState']
    if not ss.experimentalMode or not ss.enabled or sm['carState'].gasPressed:
      if self.sign_stop_at is not None:  # the driver went (or took over): don't catch the same sign again
        self.cooldown_until = self.odo + COOLDOWN_DIST
      self.sign_stop_at = None
      self.held = False
      return None
    v, x = self._plan(sm)
    if v is None:
      return None

    # latched stop-sign stop: brake to the latched point, then stay stopped until the driver presses the gas
    if self.sign_stop_at is not None:
      remaining = self.sign_stop_at - self.odo
      if self.held or v_ego < STANDSTILL_V:
        # stopped: nothing but the gas or disengaging (both above) lets go. Not a timer, a lead car or a creep.
        self.held = True
        self.hold_t += self.dt
        return HOLD_ACCEL
      self.latch_t += self.dt
      overshot = remaining < -OVERSHOOT_RELEASE and v_ego > STANDSTILL_V
      red_stop = getattr(self, 'latch_tail', TAIL_A) is RED_TAIL_A
      green = red_stop and not self._red_confirmed() and self._model_going(sm, v_ego, v, x)
      if green:
        cloudlog.event("stop_line_assist: red light gone, model going, letting go", v_ego=round(v_ego, 1))
      timeout = RED_LATCH_TIMEOUT if red_stop else LATCH_TIMEOUT
      if self._lead_before(sm, max(remaining, 0.0)) or overshot or green or self.latch_t > timeout:
        self.sign_stop_at = None
        self.cooldown_until = self.odo + COOLDOWN_DIST
        return None
      if red_stop:
        return self._red_accel(v_ego, remaining)
      return self._sign_accel(v_ego, remaining, getattr(self, 'latch_tail', TAIL_A))

    if self._red_confirmed():  # the red light stop comes before the model's own light stop: firmer, before the line
      dist = self._red_light_dist(sm, v_ego, v, x)
      if dist is not None:  # latched and held like a stop sign: waits for the gas, not for the green
        cloudlog.event("stop_line_assist: red light", v_ego=round(v_ego, 1), dist=round(dist, 1))
        self._red_note()
        self.sign_stop_at = self.odo + dist
        self.latch_tail = RED_TAIL_A
        self.hold_t = self.latch_t = 0.0
        self.held = False
        return self._red_accel(v_ego, dist)

    full = self._full_stop_target(sm, v_ego, v, x)
    if full is not None:
      return full

    if self.sign_enabled and self._sign_confirmed():
      dist = self._rolling_stop_dist(sm, v_ego, v, x)
      if dist is not None:
        self.sign_stop_at = self.odo + dist
        self.latch_tail = TAIL_A
        self.hold_t = self.latch_t = 0.0
        self.held = False
        return self._sign_accel(v_ego, dist)

    if self._red_confirmed():
      if self._red_ease_ok(sm, v_ego) and not getattr(self, 'red_ease_off', False):
        if not getattr(self, 'red_easing', False):
          cloudlog.event("stop_line_assist: red light, coasting", v_ego=round(v_ego, 1))
          self.red_ease_t = 0.0
        self.red_easing = True
        if self._model_slowing(sm, v_ego, v, x):  # the model kicked in: follow its own slowdown
          self.red_ease_t = 0.0
          self._red_note()
          try:
            want = float(sm['modelV2'].action.desiredAcceleration)
          except (AttributeError, KeyError, TypeError):
            want = RED_COAST_DECEL
          return max(min(want, RED_COAST_DECEL), _floor(v_ego))
        self.red_ease_t = getattr(self, 'red_ease_t', 0.0) + self.dt
        if self.red_ease_t > RED_EASE_WAIT:  # the model never kicked in: not our red (or not yet), back to the model
          cloudlog.event("stop_line_assist: red light, model not slowing, letting go", v_ego=round(v_ego, 1))
          self.red_ease_off = True
          return None
        return RED_COAST_DECEL
    else:
      self.red_easing = self.red_noted = self.red_ease_off = False  # this red is over: the next one starts afresh
    return None

  def _red_ease_ok(self, sm, v_ego: float) -> bool:
    """The coast for a confirmed red: no lead at all, city streets only."""
    if not (RED_SPEED[0] < v_ego < RED_SPEED[1]) or self.odo < self.cooldown_until:
      return False
    if sm['radarState'].leadOne.present:
      return False
    return not self._on_freeway(sm, v_ego)

  @staticmethod
  def _model_slowing(sm, v_ego: float, v, x) -> bool:
    """The model wants to slow: its desired acceleration is RED_EASE_AGREE_A or lower, or its plan slows at least
    RED_EASE_AGREE below our speed within RED_MAX_DIST."""
    try:
      if float(sm['modelV2'].action.desiredAcceleration) <= RED_EASE_AGREE_A:
        return True
    except (AttributeError, KeyError, TypeError):
      pass
    near = x < RED_MAX_DIST
    return bool(near.any() and float(np.min(v[near])) < v_ego - RED_EASE_AGREE)

  def _red_accel(self, v_ego: float, remaining: float) -> float:
    """A red-light stop's braking: the driver's own (the curve learned on the comma from their stops, else the built-in
    RED_DRIVER_CURVE), never more than RED_DRIVER_MAX. At a crawl
    with much more room than the driver had at this speed (the model slowed early), just enough to reach the point
    (the curve's ending there would stop metres short), but at least RED_CRAWL_MIN: a crawl that slow could outlast
    RED_LATCH_TIMEOUT and roll through the red; a little short of the line is the better miss."""
    remaining = max(remaining, MIN_TARGET_DIST)
    curve = getattr(self, 'red_curve', RED_DRIVER_CURVE)
    if v_ego <= TAIL_V and remaining > curve.at(v_ego)[0] + RED_CRAWL_ROOM:
      return min(max(-v_ego * v_ego / (2.0 * (remaining - RED_CRAWL_ROOM / 2)), -RED_DRIVER_MAX), -RED_CRAWL_MIN)
    return max(match_accel(curve, v_ego, remaining), -RED_DRIVER_MAX, _floor(v_ego))

  @staticmethod
  def _model_going(sm, v_ego: float, v, x) -> bool:
    """The model plans to drive on: above a crawl (ROLL_V), not asking to brake, and its plan never slows more than
    RED_GO_SLACK below our speed within RED_MAX_DIST. Stricter than 'not slowing': at the bottom of the model's own
    slowdown (a red it would roll through) the plan is level too, but there we're below ROLL_V or it still brakes."""
    if v_ego <= ROLL_V:
      return False
    try:
      if float(sm['modelV2'].action.desiredAcceleration) < 0.0:
        return False
    except (AttributeError, KeyError, TypeError):
      return False
    near = x < RED_MAX_DIST
    return bool(near.any() and float(np.min(v[near])) >= v_ego - RED_GO_SLACK)

  def _red_note(self) -> None:
    """The red light chime and caption, once per red light (easing, then the stop, is one red light)."""
    if not getattr(self, 'red_noted', False):
      self.red_noted = True
      self.red_stops = getattr(self, 'red_stops', 0) + 1
      write_red_note(self.red_stops)

  def _sign_accel(self, v_ego: float, remaining: float, tail=TAIL_A) -> float:
    curve = self.ref.curve('sign') if self.matching and self.ref is not None else None
    if curve is None:
      return _sign_decel(v_ego, remaining, tail)
    self.match_now = True
    a = match_accel(curve, v_ego, remaining)
    need = v_ego * v_ego / (2.0 * max(remaining, MIN_TARGET_DIST))
    if v_ego > TAIL_V and need > curve.peak:  # the safety net, as for lights
      a = min(a, -need)
    return max(a, _floor(v_ego))

  def _update_reference(self, sm) -> None:
    """Which model drives, and whether its stops follow the reference (every ~2.5 s)."""
    self.ref = self.ref_watch.get()
    self.model_name = active_model_name(self.params, bool(getattr(sm['modelV2'], 'big', False)))
    matching = bool(self.ref.enabled and self.ref.model and self.model_name and self.model_name != self.ref.model
                    and self.ref.curves)
    if matching != self.matching:
      cloudlog.event("stop_line_assist: stops follow the reference" if matching else "stop_line_assist: own stops",
                     model=self.model_name, reference=self.ref.model)
    self.matching = matching

  def _update_red_curve(self) -> None:
    """With RedLightLearner on, the learned curve when there is one that passes its checks, else the built-in one
    (every ~2.5 s, the file itself every minute)."""
    learned = self.red_curve_watch.get() if self.red_learner else None
    curve = learned if learned is not None else RED_DRIVER_CURVE
    if curve is not self.red_curve:
      cloudlog.event("stop_line_assist: red-light stops brake " +
                     (f"like the driver's learned curve ({learned.stops} stops)" if learned is not None else "the built-in way"))
    self.red_curve = curve

  def update(self, sm, v_ego: float, a_e2e: float) -> float:
    """Returns the e2e acceleration with the assist applied (never higher than a_e2e)."""
    if self.counter % 50 == 0:
      self.enabled = self.params.get_bool("StopLineAssist")
      self.sign_enabled = not self.params.get_bool("CaliforniaStop")
      self.yolo_only = self.params.get_bool("YoloStopSign")
      self.red_enabled = self.params.get_bool("YoloRedLight")
      self.red_learner = self.params.get_bool("RedLightLearner")
      try:
        self._update_reference(sm)
      except Exception:
        cloudlog.exception("stop_line_assist: reference not loaded")
        self.matching = False
      try:
        self._update_red_curve()
      except Exception:
        cloudlog.exception("stop_line_assist: learned red-light curve not loaded")
        self.red_curve = RED_DRIVER_CURVE
    self.counter += 1
    self.t += self.dt
    self.odo += max(v_ego, 0.0) * self.dt

    target = None
    self.match_now = False
    if self.enabled and not self.failed:
      try:
        self._update_sign(sm)
        target = self._target(sm, v_ego)
      except Exception:
        cloudlog.exception("stop_line_assist: disabled after an error")
        self.failed = True
        self.sign_stop_at = None
        self.held = False

    if target is not None and self.match_now:
      target = min(target, a_e2e + SOFTEN_MAX)  # ease the model's braking by at most SOFTEN_MAX
    if target is not None:
      if not self.active:
        self.active, self.cmd = True, a_e2e  # start from where the model is, then firm up smoothly
      self.match_mode = self.match_now
      self.cmd = float(np.clip(target, self.cmd - JERK * self.dt, self.cmd + RELEASE_JERK * self.dt))
    elif self.active:
      if self.match_mode:  # back to the model's own accel smoothly, from either side
        self.cmd = float(np.clip(a_e2e, self.cmd - JERK * self.dt, self.cmd + RELEASE_JERK * self.dt))
        if abs(self.cmd - a_e2e) < MATCH_DONE:
          self.active = self.match_mode = False
      else:
        self.cmd += RELEASE_JERK * self.dt  # let go smoothly
        if self.cmd >= a_e2e:
          self.active = False

    if not self.active:
      return a_e2e
    self.cmd = max(self.cmd, A_MIN)
    if self.match_mode:
      return min(self.cmd, a_e2e + SOFTEN_MAX)  # the reference: softer or firmer than the model
    return min(a_e2e, self.cmd)  # never less braking than the model asked for
