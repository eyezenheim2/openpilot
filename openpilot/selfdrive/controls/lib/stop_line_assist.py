"""Stop-line assist: firmer, earlier braking when Experimental Mode stops for a light, stop line or stop sign.

In Experimental Mode the driving model decides where to stop. Drive logs and video showed two problems:
  - red lights: the model's stopping point can be a few metres past the line (stopped on the crosswalk at night)
  - stop signs: the model plans a rolling stop, slowing to ~2 m/s and driving on, never planning zero speed
This aims ~5 m short of the model's stopping point and, at stop signs, turns the rolling stop into a full stop.

Two triggers, both only with no lead car at or before the stop:
  - full stop: the model's planned speed reaches ~0 within its horizon (lights, lines): gently at first (EARLY_A),
    as firmly as needed once the plan has held COMMIT_S (a green light's brief stop plan gets only the gentle part)
  - rolling stop (unless CaliforniaStop is on): the model plans to slow below ROLL_V close ahead while we are at moderate speed,
    AND the car's own Traffic Sign Recognition reported a stop sign within SIGN_MEMORY (fresh messages only).
    Without that confirmation (other cars, decoder not running, stale data) no stop-sign stop happens.
    Once committed, the stop point is latched by odometry, because the model plans to accelerate through and would
    otherwise pull the car along. Once stopped, the car stays stopped until the driver presses the gas (or
    disengages): it never drives on from a stop sign by itself. The braking tapers off over the last
    ~7 mph (TAIL_V) so the stop settles gently instead of ending with a dip-and-rebound.
Full stops (lights) use the same tapered profile, aiming STOP_MARGIN short of the model's stop only up to a comfortable
decel (see LIGHT_COMFORT_DECEL) and never letting the car reach the model's own stop point.

Every model stops its own way. (A "match the reference" mode, which made other models copy Fairy Tale's coast and
braking, was removed Dec 14 2026: it eased DTRv6's braking at lights from -1.1 to -0.1 m/s2, so the car coasted
toward the light and the driver had to brake. New models come too often to keep one model as the yardstick.)

It only ever adds braking, never throttle: the output is min(model accel, assist command). The assist command is capped
(speed-dependent, -3.0 m/s2 at speed easing to -1.8 near standstill) and jerk-limited. Gas, a lead appearing before the
stop, leaving Experimental Mode or disengaging cancels it. Any internal error disables it for the drive.
"""
import numpy as np

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

STOP_V = 0.3  # m/s: model speed treated as a planned full stop
STOP_FRACTION = 0.90  # aim for 90% of the model's stopping distance ...
STOP_MARGIN = 4.5  # ... minus this many metres: converges ~5 m short of the model's stop. Drive video (night, faint
                   # line) showed the model's stop point 3-5 m too far: the car stopped on the crosswalk.
                   # On the road the model's stop point keeps moving ahead as the car nears it, so the real gap is
                   # less: the stop recorder's Fairy Tale light stops (Dec 8-13) ended ~1.9 m short of the model's
                   # point (3-10 m out). Kept as is.
MIN_TARGET_DIST = 0.3  # m
MIN_SPEED = 1.0  # m/s: below this the normal stopping logic finishes a full-stop plan
ENGAGE_DECEL = -0.6  # m/s2: full-stop trigger only steps in once the required decel is at least this firm
# Lights: the model's stop point often keeps moving ahead as we approach (drive log: still 8 m out at 9 mph, 4 m at
# 7 mph), so aiming a fixed STOP_MARGIN short of it chased a receding target and braked up to -2.2 m/s2 near the line.
# The margin is now only pursued up to LIGHT_COMFORT_DECEL; beyond that we only brake as hard as needed to stop
# LIGHT_HARD_GAP before the model's own stop point (the model would stop there anyway).
LIGHT_COMFORT_DECEL = 1.6  # m/s2
LIGHT_HARD_GAP = 1.0  # m
# Green lights: DTRv6 often plans a stop for a moment and then drives on. Dec 14: its real light stops kept the stop
# plan 5-13 s, the ones it drove on from (still over 10 mph) 0.3-3 s, and the assist added up to 1.7 m/s2 of braking
# to those within 0.1 s (9:45:33: the model -0.87, the car -2.55). Until the stop plan has held COMMIT_S (gaps under
# PLAN_GAP_S don't count as a break) the assist brakes no firmer than EARLY_A; then as firmly as it needs.
# Brake early, like Chronos: DTRv6 first sees a light ~100 m out at 35 mph (Dec 14 logs: nothing in its plan before
# that), then brakes -0.8 rising to -2.7 in the last 15 m. Chronos (Dec 2-12, 17 light stops) eased off from the
# start, -0.3 to -0.6 in the first third of the stop, -1.5 in the last. So the assist starts the moment the stop is
# planned, gently (EARLY_A), and the speed comes off evenly rather than all at the end.
COMMIT_S = 2.5  # s
PLAN_GAP_S = 0.5  # s
EARLY_A = -1.0  # m/s2: the firmest the assist brakes before COMMIT_S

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


def _floor(v_ego: float) -> float:
  return float(np.interp(v_ego, A_MIN_BP_V, A_MIN_V))


def _tail_a(v: float) -> float:
  """Braking (positive) on the tapered tail at speed v."""
  return TAIL_A[0] + _TAIL_K * v


def _tail_dist(v: float) -> float:
  """Distance to standstill from speed v (<= TAIL_V) following the tapered tail: integral of u / a(u) du."""
  v = min(max(v, 0.0), TAIL_V)
  return v / _TAIL_K - TAIL_A[0] / _TAIL_K ** 2 * float(np.log1p(_TAIL_K * v / TAIL_A[0]))


def _sign_decel(v_ego: float, remaining: float) -> float:
  """Acceleration to stop at `remaining` metres: steady braking down to TAIL_V, then the tapered tail.
  Closed loop on position: above TAIL_V it adjusts either way; on the tail it only ever firms up if short of room
  (with spare room it keeps the tail and stops a few tens of cm early rather than creeping in)."""
  remaining = max(remaining, MIN_TARGET_DIST)
  if v_ego > TAIL_V:
    room = remaining - _tail_dist(TAIL_V)
    if room > 0.5:
      a = -(v_ego * v_ego - TAIL_V * TAIL_V) / (2.0 * room)
    else:  # no room left for a tail: plain constant-decel stop
      a = -v_ego * v_ego / (2.0 * remaining)
  else:
    a = -_tail_a(v_ego) * max(1.0, _tail_dist(v_ego) / remaining)  # firmer only if short of room, never softer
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
    self.plan_t = 0.0  # s the model has planned a full stop (COMMIT_S)
    self.gap_t = 0.0  # s since it last did

  # ------------------------------------------------------------ triggers
  def _stop_plan_held(self, planned: bool) -> bool:
    """The model's full-stop plan has held COMMIT_S (before that the assist stays gentle: EARLY_A)."""
    if planned:
      self.plan_t += self.dt
      self.gap_t = 0.0
    else:
      self.gap_t += self.dt
      if self.gap_t >= PLAN_GAP_S:
        self.plan_t = 0.0
    return planned and self.plan_t >= COMMIT_S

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
    stopped = np.nonzero(v < STOP_V)[0]
    stop_x = float(x[stopped[0]]) if stopped.size else 0.0
    planned = stopped.size > 0 and not self._lead_before(sm, stop_x)
    committed = self._stop_plan_held(planned)
    if not planned or v_ego < MIN_SPEED:
      return None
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
    if not committed:
      a = max(a, EARLY_A)  # just seen: start easing off now, gently (a green light's brief stop plan gets no more)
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

  def _sign_confirmed(self) -> bool:
    return (self.t - self.sign_seen_t < SIGN_MEMORY or
            self.t - getattr(self, 'yolo_seen_t', -1e9) < YOLO_SIGN_MEMORY)

  # ------------------------------------------------------------ update
  def _target(self, sm, v_ego: float) -> float | None:
    ss = sm['selfdriveState']
    if not ss.experimentalMode or not ss.enabled or sm['carState'].gasPressed:
      if self.sign_stop_at is not None:  # the driver went (or took over): don't catch the same sign again
        self.cooldown_until = self.odo + COOLDOWN_DIST
      self.sign_stop_at = None
      self.held = False
      self.plan_t = 0.0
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
      if self._lead_before(sm, max(remaining, 0.0)) or overshot or self.latch_t > LATCH_TIMEOUT:
        self.sign_stop_at = None
        self.cooldown_until = self.odo + COOLDOWN_DIST
        return None
      return self._sign_accel(v_ego, remaining)

    full = self._full_stop_target(sm, v_ego, v, x)
    if full is not None:
      return full

    if self.sign_enabled and self._sign_confirmed():
      dist = self._rolling_stop_dist(sm, v_ego, v, x)
      if dist is not None:
        self.sign_stop_at = self.odo + dist
        self.hold_t = self.latch_t = 0.0
        self.held = False
        return self._sign_accel(v_ego, dist)
    return None

  @staticmethod
  def _sign_accel(v_ego: float, remaining: float) -> float:
    return _sign_decel(v_ego, remaining)

  def update(self, sm, v_ego: float, a_e2e: float) -> float:
    """Returns the e2e acceleration with the assist applied (never higher than a_e2e)."""
    if self.counter % 50 == 0:
      self.enabled = self.params.get_bool("StopLineAssist")
      self.sign_enabled = not self.params.get_bool("CaliforniaStop")
      self.yolo_only = self.params.get_bool("YoloStopSign")
    self.counter += 1
    self.t += self.dt
    self.odo += max(v_ego, 0.0) * self.dt

    target = None
    if self.enabled and not self.failed:
      try:
        self._update_sign(sm)
        target = self._target(sm, v_ego)
      except Exception:
        cloudlog.exception("stop_line_assist: disabled after an error")
        self.failed = True
        self.sign_stop_at = None
        self.held = False

    if target is not None:
      if not self.active:
        self.active, self.cmd = True, a_e2e  # start from where the model is, then firm up smoothly
      self.cmd = float(np.clip(target, self.cmd - JERK * self.dt, self.cmd + RELEASE_JERK * self.dt))
    elif self.active:
      self.cmd += RELEASE_JERK * self.dt  # let go smoothly
      if self.cmd >= a_e2e:
        self.active = False

    if not self.active:
      return a_e2e
    self.cmd = max(self.cmd, A_MIN)
    return min(a_e2e, self.cmd)  # never less braking than the model asked for
