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
Full stops (lights) use the same tapered profile, aiming LIGHT_GAP short of the model's own stop point (the closest it
has planned on this approach), and the assist never brakes harder than LIGHT_COMFORT_DECEL for a light. When the model
brakes harder than its own stop point needs, that extra is eased (by up to LIGHT_LIFT_MAX), so the car stops LIGHT_GAP
short of the point instead of a car length back (Dec 14 2026 night drive: Chronos braked 2.3-3.1 m/s2 where 1.5-1.9 would
do, and ended 5-6 m short of where it planned to stop).

Every model stops its own way. (A "match the reference" mode, which made other models copy Fairy Tale's coast and
braking, was removed Dec 14 2026: it eased DTRv6's braking at lights from -1.1 to -0.1 m/s2, so the car coasted
toward the light and the driver had to brake. New models come too often to keep one model as the yardstick.)

Never throttle: the output is min(model accel, assist command), except that the model's extra braking for a light (above)
is eased, never past what stops at its own stop point and never to speeding up. The assist command is capped
(speed-dependent, -3.0 m/s2 at speed easing to -1.8 near standstill) and jerk-limited. Gas, a lead appearing before the
stop, leaving Experimental Mode or disengaging cancels it. Any internal error disables it for the drive.
"""
import numpy as np

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

STOP_V = 0.3  # m/s: model speed treated as a planned full stop
# Lights: aim LIGHT_GAP short of the model's own stop point. Dec 14 2026: the driver found light stops ending a car
# length short of the line and braking hard. Before (90% of the model's stopping distance - 4.5 m, set for an older model
# that stopped on the crosswalk at night) the car ended ~3.6 m short of Chronos's point, the assist adding up to
# 1.8-2.5 m/s2 on top of Chronos's own braking. Chronos with the assist before the speed lock (stop recorder, Dec 10-12,
# 17 light stops, when the assist followed a reference stop) ended ~0.8 m short of its point, the assist adding ~0.6.
LIGHT_GAP = 1.0  # m
# Dec 15 2026 ("a little less braking still"): when the closest stop point comes nearer at the end of the approach, the
# light's ease no longer firms up past the comfortable stop: it uses up to LIGHT_GAP - LIGHT_GAP_MIN of the gap instead
LIGHT_GAP_MIN = 0.4  # m: never closer than this to the model's stop point
MIN_TARGET_DIST = 0.3  # m
MIN_SPEED = 1.0  # m/s: below this the normal stopping logic finishes a full-stop plan
ENGAGE_DECEL = -0.6  # m/s2: full-stop trigger only steps in once the required decel is at least this firm
# Lights: the model's stop point often keeps moving ahead as we approach (drive log: still 8 m out at 9 mph, 4 m at
# 7 mph), so chasing a point well short of it braked up to -2.2 m/s2 near the line: the assist is capped gentle instead.
LIGHT_COMFORT_DECEL = 1.3  # m/s2 (was 1.6 until Dec 15 2026): the most the assist brakes for a light (tapering at the end, TAIL_V)
# Dec 14 2026 (night drive, "make it 80 percent closer"): Chronos braked 2.3-3.1 m/s2 for lights where its own stop point
# needed 1.5-1.9, and stopped 5-6 m short of that point. Now its braking past what reaches LIGHT_GAP short of the point is
# eased: ~1 m short instead of 5-6 (80% closer). The point is the closest the model has planned on this approach (by
# odometry), so a stop point that creeps ahead as we near it is never followed further.
LIGHT_LIFT_MAX = 1.5  # m/s2: the most the model's braking for a light is eased
LIGHT_LATCH_KEEP_S = 1.0  # s: the planned stop point is kept through gaps this long in the model's full-stop plan
# Dec 15 2026 drive (40 mph red light, 02:54): Chronos planned the stop at the line (~181 m on, within a few metres for
# 6 s) but the car stopped 12 m short and the driver crept up to it. Taking the closest point ever planned, the assist
# caught one-off dips (177.7 for half a second) and then a loop: it braked 1.0-1.4 m/s2 where Chronos asked 0.6-0.7, the
# slower car made Chronos's point slide in to just ahead of it, and the assist took that too. Now the point is the
# median of the last LIGHT_POINT_WINDOW_S, and while the assist is the one braking (LIGHT_FREEZE_EXTRA more than the
# model) the point isn't moved closer. The model's own braking always stays (the output is never above it), and the
# ease of the model's braking still goes by the closer of the two.
LIGHT_POINT_WINDOW_S = 2.0  # s
LIGHT_FREEZE_EXTRA = 0.15  # m/s2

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
# stop signs: how far short of the model's slow point to stop. Was 95% - 2.25 m (~3.3 m short at 20 m); Dec 14 2026 night
# drive, the driver: still stopping too far back, "80 percent closer": 99% - 0.45 m (~0.65 m short at 20 m).
SIGN_STOP_FRACTION = 0.99
SIGN_STOP_MARGIN = 0.45  # m
# stop-sign stops ease off at the end, like a driver feathering the brake, instead of holding ~2 m/s2 down to walking
# pace and letting go all at once (drive logs: -1.8..-2.3 m/s2 held to ~1 m/s, then a dip-and-rebound at the stop).
# Below TAIL_V the decel tapers linearly from TAIL_A[1] to TAIL_A[0] at standstill; the approach above TAIL_V
# brakes slightly earlier to leave room for that tail, so the car still stops at the same point.
TAIL_V = 2.5  # m/s (~5.5 mph; was 3.0 until Dec 15 2026)
# Dec 15 2026 drive: (0.7, 1.6) braked ~0.7 m/s2 down to ~7 mph and then ~1.5 in the last few metres, at lights and
# stop signs alike: the driver felt the end as too much braking, and at a stop sign (7 mph, 5 m to go, still at 0.7)
# braked themselves. A softer, shorter tail (from ~5.5 mph): the approach above TAIL_V brakes a little earlier and more evenly,
# the same stop point. Simulated stops (8-60 m, 10-25 mph): the firmest braking the same or less than before, 1.3 instead of
# 1.6-1.7 on the longer ones; the last bookmark's stop sign 1.3 instead of 1.7.
TAIL_A = (0.8, 1.3)  # m/s2 of braking at standstill, at TAIL_V (enough at the end to settle, not creep)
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
    self.light_stop_at: float | None = None  # odometer position of the closest stop point the model planned for a light
    self.light_seen_t = -1e9
    self.light_points: list[tuple[float, float]] = []  # (time, odometer position) of the model's recent stop points
    self.extra = 0.0  # last cycle: how much more the assist braked than the model (m/s2)
    self.follow_a: float | None = None  # this cycle: the braking that stops LIGHT_GAP short of that point (lights)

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
      self.light_stop_at = None
      return None
    # the stop point (odometry): the median of the last LIGHT_POINT_WINDOW_S, the closest of those on this approach (one
    # creeping ahead as we near it isn't followed further), not moved closer while the assist is the one braking
    at = self.odo + stop_x
    if self.light_stop_at is None or self.t - self.light_seen_t > LIGHT_LATCH_KEEP_S:
      self.light_stop_at, self.light_points = None, []
    self.light_points = [p for p in self.light_points if self.t - p[0] < LIGHT_POINT_WINDOW_S] + [(self.t, at)]
    point = float(np.median([p[1] for p in self.light_points]))
    near = point if self.light_stop_at is None else min(self.light_stop_at, point)
    if self.light_stop_at is None or self.extra <= LIGHT_FREEZE_EXTRA:
      self.light_stop_at = near
    self.light_seen_t = self.t
    near_x = near - self.odo
    stop_x = self.light_stop_at - self.odo
    target = max(MIN_TARGET_DIST, stop_x - LIGHT_GAP)
    if -v_ego * v_ego / (2.0 * target) > ENGAGE_DECEL:
      return None
    follow = _sign_decel(v_ego, target)
    # never firmer than a comfortable stop, easing off in the last ~5.5 mph like the stop-sign tail. At walking pace the
    # model's stop point jumps around (log 0000021b/6: "1.5 m ahead" at 3 mph while the model itself braked 0.9 m/s2 and
    # stopped fine): chasing it gave a jab at the end. The output is min(model, assist): never a later stop than the model's.
    comfort = min(LIGHT_COMFORT_DECEL, _tail_a(v_ego))
    # the ease: firmer than comfortable only if even stopping LIGHT_GAP_MIN short of the point needs it
    cushion = _sign_decel(v_ego, max(MIN_TARGET_DIST, stop_x - LIGHT_GAP_MIN))
    self.follow_a = max(follow, min(cushion, -comfort))
    if near_x < stop_x:  # the point is held while the assist brakes: the ease of the model's braking goes by the closer one
      self.follow_a = min(self.follow_a, _sign_decel(v_ego, max(MIN_TARGET_DIST, near_x - LIGHT_GAP)))
    return max(follow, -comfort)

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
    self.follow_a = None
    if self.enabled and not self.failed:
      try:
        self._update_sign(sm)
        target = self._target(sm, v_ego)
      except Exception:
        cloudlog.exception("stop_line_assist: disabled after an error")
        self.failed = True
        self.sign_stop_at = None
        self.held = False
        self.follow_a = None

    if target is not None:
      if not self.active:
        self.active, self.cmd = True, a_e2e  # start from where the model is, then firm up smoothly
      self.cmd = float(np.clip(target, self.cmd - JERK * self.dt, self.cmd + RELEASE_JERK * self.dt))
    elif self.active:
      self.cmd += RELEASE_JERK * self.dt  # let go smoothly
      if self.cmd >= a_e2e:
        self.active = False

    out = a_e2e
    if self.active:
      self.cmd = max(self.cmd, A_MIN)
      out = min(a_e2e, self.cmd)  # never less braking than the model asked for ...
    follow = self.follow_a
    if follow is not None and out < follow:
      # ... except for a light: the model braking harder than its own stop point needs is eased, up to LIGHT_LIFT_MAX,
      # never past stopping LIGHT_GAP short of that point, never to speeding up
      out = min(follow, a_e2e + LIGHT_LIFT_MAX, 0.0)
    self.extra = a_e2e - out
    return out


# this model's tuning (model_profiles.py): the constants above are Chronos's, a model with no profile uses them
from openpilot.selfdrive.controls.lib import model_profiles  # noqa: E402
model_profiles.apply(globals(), "stop_line_assist")
