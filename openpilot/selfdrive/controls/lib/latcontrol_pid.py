import math
from collections import deque
import time

import numpy as np

from openpilot.cereal import log
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.selfdrive.controls.lib.latcontrol import LatControl
from openpilot.common.pid import PIDController

# "Planted steering": a firmer variant of the car's stock PID tune, applied on top of whatever the
# car port sets so it works for every PID car. Each piece targets one "floaty" symptom:
#   integral up        -> holds the lane center instead of slowly drifting off it
#   proportional up    -> corrects small errors sooner
#   feedforward down   -> settles into curves instead of turning in too hard and being pulled back
#                         (logs showed stock*1.3 feedforward was ~2.3-2.5x the torque curves needed,
#                         with the integrator constantly fighting it)
#   desired smoothing  -> the wheel stops chasing the model's small ~1 Hz twitches, so it holds
#                         its line on straights
#   damping (D) term   -> resists steering-wheel motion the plan didn't ask for (crosswind, ruts,
#                         road crown). The wheel rate it uses is filtered: the raw rate signal is
#                         coarse (whole deg/s), and an unfiltered D turned that into torque flutter
PLANTED_STEERING_PARAM = "PlantedSteering"
# the driver's own trims (Developer settings / sunnylink): damping and centering, an index into PLANTED_TRIMS (100% =
# the tune above). Within 50-200%: far enough to feel, not so far the wheel buzzes (damping) or hunts (centering).
PLANTED_DAMPING_PARAM = "PlantedDamping"
PLANTED_CENTERING_PARAM = "PlantedCentering"
PLANTED_TRIMS = (0.5, 0.75, 1.0, 1.5, 2.0)
PLANTED_TRIM_DEFAULT = 2
PLANTED_KP_SCALE = 1.2
PLANTED_KI_SCALE = 1.5
PLANTED_KF_SCALE = 0.6  # was 1.3
PLANTED_KD_SECONDS = 0.05  # damping gain as a time constant: kd = kp * this. 0 = no damping
PLANTED_DESIRED_FILTER_RC = 0.15  # s, low-pass on the desired steering angle. 0 = off
PLANTED_RATE_FILTER_RC = 0.1  # s, smooths the desired-angle rate used by the damping term
PLANTED_WHEEL_RATE_FILTER_RC = 0.15  # s, smooths the measured wheel rate used by the damping term
PARAM_POLL_INTERVAL = 1.0  # s

# "Hands on the wheel" wobble gate. At low speed the model's request wiggles +-2-4 deg at under 1 Hz,
# and the Honda torque ramp (0 -> full in 0.33 s) can't reverse the wheel fast enough to follow it,
# so the wheel ends up late, overshoots, the model steers against the swing, and it wobbles.
# On a straight, low-speed road the gate holds the wheel at the request's ~1 s average and
# ignores wiggle inside a deadband. Anything bigger (a real correction, a turn starting) passes
# through, minus the deadband, while the average catches up. The gate fades out with speed and
# as soon as the average says the road is bending. steeringAngleDesiredDeg still logs the raw request;
# angleError is measured against the gated + smoothed target. Replayed on routes 593a234151 seg 18 and
# 162eed8477 seg 3: model wiggle in the wobble stretches +-3.0-3.8 -> +-1.1-1.4 deg, path vs the
# model's within 3 cm over any 2 s, gate mostly off through the tight turns.
GATE_SPEED_BP = [6.7, 9.0]  # m/s (15, 20 mph): full gate below, none above
GATE_STRAIGHT_BP = [5., 10.]  # deg, |average request|: full gate below, none above
GATE_DEADBAND = 3.0  # deg of steering wheel ignored around the average
GATE_AVG_RC = 1.0  # s, averaging time for the "where the road actually goes" estimate
GATE_WEIGHT_RC = 0.3  # s, smooths gate engage/release


# Oversteer gate. On slow, tight turns the model's request runs far past what the wheel reaches (route 5bb5f789ca seg 11:
# up to 147 deg asked, 80 deg reached), so P pins the output at full torque through the whole turn. Two things then feel
# like oversteer:
#   1. the driver holds the wheel against openpilot (wrong or early turn-in) and openpilot keeps pulling at 100%:
#      while the driver's torque opposes openpilot's, openpilot's torque fades down to OVERRIDE_FLOOR;
#   2. on the way out of a turn the 0.15 s desired smoothing lags the unwinding request by 10-15 deg, so the wheel is
#      still held in at full torque after the road straightens: while the request heads back toward center inside a
#      real turn, the smoothing drops to UNWIND_FILTER_RC. Straights keep the full smoothing (wobble handling unchanged).
# When the driver lets go with openpilot well behind the request (OVERRIDE_BEHIND_DEG, e.g. after holding the previous
# bend of an S: route 197baa2656 seg 2 at 176.5 s), full torque comes back at once instead of over OVERRIDE_RELEASE_RC,
# so the turn-in isn't held back.
OVERRIDE_FLOOR = 0.3  # share of openpilot's torque kept while the driver holds against it
OVERRIDE_ATTACK_RC = 0.1  # s, how fast the fade comes in once the driver opposes
OVERRIDE_RELEASE_RC = 0.5  # s, how fast full torque comes back after the driver lets go (no snap-back)
OVERRIDE_AGREE_RC = 0.05  # s, how fast it comes back when openpilot turns to push the same way as the driver
UNWIND_MIN_ANGLE = 10.0  # deg, |smoothed target| above which a request heading back to center counts as a turn exit
UNWIND_FILTER_RC = 0.03  # s, desired smoothing while unwinding out of a turn
OVERRIDE_BEHIND_DEG = 10.0  # deg openpilot must be behind the request for the fade to drop at once when the driver lets go


class OversteerGate:
  def __init__(self, dt):
    self.dt = dt
    self.weight = 0.0  # 0 = full torque, 1 = faded to OVERRIDE_FLOOR

  def reset(self):
    self.weight = 0.0

  def update(self, output_torque: float, driver_torque: float, steering_pressed: bool, error: float = 0.) -> float:
    """Scale openpilot's torque down while the driver is pressing the wheel the other way.
    error: angle error (target - wheel), deg; well behind the request with hands off means full torque back at once."""
    opposing = steering_pressed and driver_torque * output_torque < 0.
    behind = not steering_pressed and abs(error) > OVERRIDE_BEHIND_DEG and error * output_torque > 0.
    agreeing = (steering_pressed and driver_torque * output_torque > 0.) or behind
    target = 1.0 if opposing else 0.0
    if target > self.weight:
      rc = OVERRIDE_ATTACK_RC
    else:
      rc = OVERRIDE_AGREE_RC if agreeing else OVERRIDE_RELEASE_RC
    self.weight += (target - self.weight) * self.dt / (rc + self.dt)
    return output_torque * (1. - self.weight * (1. - OVERRIDE_FLOOR))


def unwinding(request: float, smoothed: float) -> bool:
  """The request is heading back toward center from inside a real turn (same side, smaller than the smoothed target)."""
  return abs(smoothed) > UNWIND_MIN_ANGLE and request * smoothed >= 0. and abs(request) < abs(smoothed)



# Wind-in stop: prevent oversteer in the first place. On slow turns the model's steering command runs ~1.7x its own
# planned path (seg 11 of 5bb5f789ca: 147 deg asked, the wheel topped out near 80 at full torque), so the wheel is always
# behind the request and keeps winding in for ~2 s after the turn has peaked (66 -> 80 deg while the request was already
# falling). Once the request is clearly easing off (WINDIN_EASE_DEG below its peak for this turn and falling faster than
# WINDIN_EASE_RATE), the target stops being the request itself and becomes the request scaled by how far behind the wheel
# was at that moment (wheel / target, e.g. 66 / 141): the target starts right at the wheel, so nothing more winds in, and
# then comes down in step with the request, so the wheel unwinds with it instead of ~1 s after it. Self-calibrating: if
# the wheel is keeping up (ratio ~1) it changes nothing. It lets go when the turn ends, when the request tightens again
# by WINDIN_EASE_DEG (a turn that keeps tightening gets the full request back) or above WINDIN_SPEED_MAX.
# It also stands down while the driver is pushing into the turn: route 197baa2656 seg 2 showed the driver adding turn
# (openpilot at full torque, wheel behind the request) when it latched and started unwinding against them.
WINDIN_SPEED_MAX = 11.0  # m/s (~25 mph): off above
WINDIN_MIN_REQUEST = 10.0  # deg, |request| below this isn't a turn
WINDIN_EASE_DEG = 10.0  # deg the request must have dropped from its peak in this turn (and rise again to let go)
WINDIN_EASE_RATE = 20.0  # deg/s the request must be heading back to center at
WINDIN_RATE_RC = 0.2  # s, smoothing on the request rate (the model's request wiggles a few degrees at ~1 Hz)
WINDIN_EASE_HOLD_S = 0.15  # s the easing has to last before it latches (filters a dip that comes straight back)
WINDIN_UNWIND_GAIN = 0.85  # aim 15% below the wheel when it latches, for a harder pull back (more gains nothing: full torque)
WINDIN_MIN_RATIO = 0.4  # never scale the request below this share
WINDIN_RELEASE_RC = 0.3  # s, how gently the scale returns to 1 when it lets go


class WindInStop:
  def __init__(self, dt):
    self.dt = dt
    self.reset()

  def reset(self):
    self.prev: float | None = None
    self.rate = 0.0
    self.peak = 0.0  # |request| peak in the current turn
    self.side = 0.0
    self.ratio: float | None = None  # latched wheel/target ratio while easing out of a turn
    self.low = 0.0  # |request| low since the ratio latched
    self.scale = 1.0
    self.easing_for = 0.0  # s the easing condition has held

  def update(self, request: float, target: float, wheel: float, v_ego: float, driver_into_turn: bool = False) -> float:
    """Scale (0..1) to apply to the smoothed target. 1 = untouched. driver_into_turn: the driver is pressing the wheel
    the same way as the turn, so they want more turn, not less: never latch, and let go if latched."""
    if self.prev is not None:
      self.rate += ((request - self.prev) / self.dt - self.rate) * self.dt / (WINDIN_RATE_RC + self.dt)
    self.prev = request

    side = math.copysign(1., request) if abs(request) >= WINDIN_MIN_REQUEST else 0.
    if side == 0. or side != self.side or v_ego >= WINDIN_SPEED_MAX:  # straight, a new turn the other way, or fast
      self.side, self.peak, self.ratio, self.easing_for = side, abs(request), None, 0.
    elif driver_into_turn:  # the driver wants more turn: stand down at once, and measure any later easing from here
      self.peak, self.ratio, self.easing_for, self.scale = abs(request), None, 0., 1.
    else:
      self.peak = max(self.peak, abs(request))
      if self.ratio is None:
        easing = (self.peak - abs(request) >= WINDIN_EASE_DEG and request * self.rate < 0. and
                  abs(self.rate) >= WINDIN_EASE_RATE)
        behind = wheel * target > 0. and abs(target) > abs(wheel)
        self.easing_for = self.easing_for + self.dt if (easing and behind) else 0.
        if easing and behind and self.easing_for >= WINDIN_EASE_HOLD_S:
          self.ratio = max(abs(wheel) / abs(target) * WINDIN_UNWIND_GAIN, WINDIN_MIN_RATIO)
          self.low = abs(request)
      else:
        self.low = min(self.low, abs(request))
        if abs(request) - self.low >= WINDIN_EASE_DEG:  # tightening again: give the full request back
          self.ratio, self.peak, self.easing_for = None, abs(request), 0.

    if self.ratio is not None:
      self.scale = self.ratio
    else:
      self.scale += (1. - self.scale) * self.dt / (WINDIN_RELEASE_RC + self.dt)
    return self.scale


# Release hold. The car's steering torque is low, so on a steep bend the driver helps it round (pushes the wheel further
# into the turn) and lets go once it's on its way. With only openpilot's torque left the wheel sprang back out of the turn
# (the driver's share gone at once; while they helped, openpilot's own torque had eased off as the wheel neared the
# request). Now, when the driver lets go after helping into the turn for at least RELEASE_MIN_PRESS_S (wheel at least
# RELEASE_MIN_ANGLE off center, their torque the same way):
#   - openpilot takes over the driver's share: full torque into the turn (RELEASE_TORQUE of steer_max) while the wheel is
#     short of the target, easing off (RELEASE_TORQUE_RC) once it gets there, so it doesn't wind in past it
#   - the target is never less turn than where the driver left the wheel, until the model takes control: once the
#     model's request reaches that angle the target is the request itself and full torque stays until the wheel has caught
#     up with it or the request comes back to the wheel (the bend is made): then it's the model's steering as usual
#   - if the model never asks for that much turn, the driver's angle is held RELEASE_HOLD_S (shorter at speed), then
#     eases over to the request in RELEASE_BLEND_S. At most RELEASE_MAX_S in all
# A firm press starts over (see below). The model has already taken over when it asks for a real bend (RELEASE_MIN_ANGLE)
# the other way, well away from the wheel (OVERRIDE_BEHIND_DEG: the next bend of an S, route 197baa2656 seg 2): no hold,
# and a request that swings into one during a hold ends it at once (the torque eases off, the target is the request).
# A request only a little the other way is not a bend: the Dec 12 drive pulling away from home, the driver turning right
# with the model at -8.5 deg, the wheel sprang back from +23 to -10 deg when they let go.
# Caught while the hand eases off (Dec 12 afternoon, steering recorder): of 20 let-gos where the wheel was already
# unwinding at the moment steeringPressed went false, 14 sprang back 5-40 deg; of 25 with the wheel still, 1 did. As the
# hand eases, the car still counts it as pressed (~600 torque units), so the hold started late, on a wheel already moving
# out of the turn at 30-155 deg/s that full torque couldn't stop. Now the hold starts while the hand is still on: once the
# driver has helped RELEASE_MIN_PRESS_S, the wheel unwinds faster than RELEASE_CATCH_RATE and their push has dropped
# below RELEASE_CATCH_FRAC of its peak. The angle held is the furthest into the turn in the last RELEASE_RECENT_S (no more
# than RELEASE_MODEL_GAP past the model's request); a plain let go still holds the angle the wheel was left at.
# And ~0.4 s into nearly every failed hold a light press against the turn (650-690 units, just over the threshold:
# the wheel turning back against a resting hand) ended it. During the first RELEASE_IGNORE_S a push against the turn
# lighter than RELEASE_IGNORE_TORQUE is ignored; a firm one, or any after that, ends the hold. Pushing into the turn
# harder again (more than RELEASE_REHELP of the push when it was caught, and at least RELEASE_IGNORE_TORQUE) is helping
# again: the hold waits for the next let go.
# Both only while the model still wants about the wheel's turn (within RELEASE_MODEL_GAP): most of the big springbacks
# that afternoon (17-40 deg) were at the end of a turn, the model 24-140 deg less turn than the wheel and unwinding, the
# driver's hands unwinding with it. Holding the wheel there, or ignoring the driver's push out, would keep the car
# turning as the road straightens.
# Locked in while helping (the driver: "on a stiff curve openpilot wants to turn but the torque prevents it, so I help it
# and want it to stay there"). The same recorder: at 46 of 109 help starts the model wanted more turn than the wheel had
# reached (31 at full torque), yet 69% of the time the driver pushed into a bend openpilot's torque was against them: once
# the wheel passed the model's angle by any amount, it pulled back toward it, and that pull was the spring back on let go.
# Now while the driver pushes into the turn the target is wherever they have the wheel, when that's further in than the
# model's angle (during a hold too: the held angle moves in with them): openpilot never pulls against the push, and
# holds the spot on let go. And 78 of 138 pushes into a bend were nudges under RELEASE_MIN_PRESS_S, too short to arm the
# hold: a nudge of RELEASE_NUDGE_S arms it too while the model wants about the wheel's turn (within RELEASE_MODEL_GAP),
# so a quick tap at the end of a curve or on a straight still doesn't hold the wheel.
RELEASE_MIN_PRESS_S = 0.3  # s the driver must have helped for (a brush doesn't count)
RELEASE_NUDGE_S = 0.1  # s: a nudge this long arms it while the model wants about the wheel's turn
RELEASE_MIN_ANGLE = 10.0  # deg: only in a real bend (not a lane change nudge or a straight)
RELEASE_TORQUE = 1.0  # share of steer_max: openpilot's torque into the turn while the wheel is short of the target
RELEASE_TORQUE_RC = 0.3  # s: how gently that extra torque eases off
RELEASE_OVER_DEG = 1.0  # deg past the target before the extra torque eases off
RELEASE_HOLD_BP = [9.0, 25.0]  # m/s (20, 55 mph)
RELEASE_HOLD_S = [1.5, 0.75]  # s the driver's angle is held at those speeds if the model doesn't ask for that much turn
RELEASE_BLEND_S = 1.0  # s to ease from the driver's angle to the model's request after that
RELEASE_MAX_S = 8.0  # s: the longest a release hold lasts
RELEASE_CATCH_RATE = 25.0  # deg/s out of the turn: the wheel is getting away while the hand eases off
RELEASE_CATCH_FRAC = 0.6  # the driver's push into the turn below this share of its peak counts as easing off
RELEASE_RECENT_S = 0.3  # s: the angle held is the furthest into the turn over this long
RELEASE_IGNORE_S = 1.0  # s after the hold starts that a light push against the turn is ignored
RELEASE_IGNORE_TORQUE = 900.0  # driver torque units: a push against the turn at least this firm ends the hold at once
RELEASE_REHELP = 1.2  # pushing into the turn this much harder than when it was caught: helping again
RELEASE_MODEL_GAP = 10.0  # deg: the catch and the ignored light push only while the model wants at least the wheel's
                          # turn less this (not at the end of a turn, where the model and the driver unwind together)
# Dec 13 drive, 6:36:04: pulling away from a stop at 3 mph the driver turned left (22 deg) while the model already
# wanted right (+12 deg), let go, and the hold kept the wheel left at full torque for half a second, until the driver
# pushed it back. The "a bend the other way" check only saw the smoothed request, which at a crawl still lagged near
# center. Now it checks the model's own request too (no minimum speed: holds pulling away help, see the Dec 12 drive).


class ReleaseHold:
  def __init__(self, dt):
    self.dt = dt
    self.reset()

  def reset(self):
    self.help_for = 0.0  # s the driver has been helping into the turn
    self.state = None  # None, 'hold' (the driver's angle) or 'model' (the request, with the extra torque)
    self.held = 0.0  # wheel angle the driver let go at
    self.side = 0.0  # the turn's direction: +1 or -1
    self.t = 0.0  # s since the driver let go
    self.torque = 0.0  # extra torque (share of steer_max, >= 0) into the turn
    self.peak = 0.0  # the driver's strongest push into the turn while helping
    self.caught = 0.0  # their push into the turn when the hold started (0 if they had let go)
    self.recent: deque = deque(maxlen=max(1, round(RELEASE_RECENT_S / self.dt)))  # wheel angles while helping

  def update(self, request: float, wheel: float, pressed: bool, driver_torque: float, v_ego: float,
             rate: float = 0.0, model: float | None = None) -> tuple[float, float]:
    """Returns (angle to steer to, signed least torque: 0 = none). `request`: the model's (smoothed) angle.
    `rate`: the wheel's rate, deg/s. `model`: the model's own angle, unsmoothed (for the "a bend the other way" check)."""
    turn = math.copysign(1., wheel) if abs(wheel) >= RELEASE_MIN_ANGLE else 0.
    if pressed:
      if self.state is not None:  # the hand is on during a hold
        into = driver_torque * self.side
        model_with = self.side * request >= self.side * self.held - RELEASE_MODEL_GAP
        if into < 0. and (into <= -RELEASE_IGNORE_TORQUE or self.t > RELEASE_IGNORE_S or not model_with):  # pushed out
          self._end()
          return request, 0.0
        if into > 0. and self.side * wheel > self.side * self.held:  # pushed further in: the held spot moves in with it
          self.held = wheel
        if into > max(RELEASE_REHELP * self.caught, RELEASE_IGNORE_TORQUE):  # helping again: wait for the next let go
          self.state, self.torque, self.caught = None, 0.0, 0.0
          self.help_for, self.peak = RELEASE_MIN_PRESS_S, into
          self.recent.clear()
          self.recent.append(wheel)
          return self._follow(request, wheel, turn), 0.0
      else:
        into = driver_torque * turn
        if turn and into > 0.:
          self.help_for += self.dt
          self.peak = max(self.peak, into)
          self.recent.append(wheel)
        else:
          self.help_for, self.peak = 0.0, 0.0
          self.recent.clear()
        model_with = turn * request >= turn * wheel - RELEASE_MODEL_GAP
        if (self.help_for >= RELEASE_NUDGE_S and turn and rate * turn < -RELEASE_CATCH_RATE and
            into < RELEASE_CATCH_FRAC * self.peak and model_with and
            not self._other_way(request, model, wheel)):
          self._start(wheel, turn, into, request)  # the hand is easing off and the wheel getting away: catch it now
        else:
          return (self._follow(request, wheel, turn) if turn and into > 0. else request), 0.0
    else:
      armed = self.help_for >= RELEASE_MIN_PRESS_S or \
        (self.help_for >= RELEASE_NUDGE_S and turn * request >= turn * wheel - RELEASE_MODEL_GAP)
      if self.state is None and armed and turn and not self._other_way(request, model, wheel):
        self._start(wheel, turn, 0.0)  # just let go
      self.help_for, self.peak = 0.0, 0.0
      self.recent.clear()

    target, want = request, 0.0
    if self.state is not None:
      self.t += self.dt
      s = self.side
      if self._other_way(request, model, self.held) or self.t > RELEASE_MAX_S:
        self.state = None
      elif self.state == 'hold' and s * request >= s * self.held:
        self.state = 'model'  # the model asks for at least the driver's turn: it has the wheel, with the extra torque
      if self.state == 'model':
        if s * request <= s * wheel:  # the wheel caught up, or the bend is made: the model's own steering from here
          self.state = None
        else:
          want = RELEASE_TORQUE if s * wheel < s * request + RELEASE_OVER_DEG else 0.
      elif self.state == 'hold':
        hold_s = float(np.interp(v_ego, RELEASE_HOLD_BP, RELEASE_HOLD_S))
        w = min(max((self.t - hold_s) / RELEASE_BLEND_S, 0.), 1.)
        if w >= 1.:
          self.state = None
        else:
          target = self.held + (request - self.held) * w
          want = RELEASE_TORQUE * (1. - w) if s * wheel < s * target + RELEASE_OVER_DEG else 0.
    if want >= self.torque:
      self.torque = want
    else:
      self.torque += (want - self.torque) * self.dt / (RELEASE_TORQUE_RC + self.dt)
    if self.state is None and self.torque < 0.01:
      self.torque = 0.0
    return target, self.side * self.torque

  def _start(self, wheel: float, turn: float, into: float, request: float | None = None) -> None:
    furthest = turn * wheel  # let go: the angle they left it at
    if request is not None:  # caught with the hand on: the furthest lately, but not much past what the model wants
      furthest = max(furthest, min(max(turn * w for w in self.recent), turn * request + RELEASE_MODEL_GAP))
    self.state, self.held, self.side, self.t = 'hold', turn * furthest, turn, 0.0
    self.torque, self.caught = RELEASE_TORQUE, into
    self.help_for, self.peak = 0.0, 0.0
    self.recent.clear()

  def _follow(self, request: float, wheel: float, turn: float) -> float:
    """While the driver pushes into the turn: their wheel angle if it's further in than the request (no pulling back)."""
    if not turn or self._other_bend(request, wheel):
      return request
    return wheel if turn * wheel > turn * request else request

  def _end(self) -> None:
    self.state, self.torque, self.caught = None, 0.0, 0.0
    self.help_for, self.peak = 0.0, 0.0
    self.recent.clear()

  @staticmethod
  def _other_bend(target: float, wheel: float) -> bool:
    return target * wheel < 0. and abs(target - wheel) > OVERRIDE_BEHIND_DEG and abs(target) >= RELEASE_MIN_ANGLE

  @classmethod
  def _other_way(cls, request: float, model: float | None, wheel: float) -> bool:
    """The smoothed request or the model's own (it leads the smoothed one) asks for a real bend the other way."""
    return cls._other_bend(request, wheel) or (model is not None and cls._other_bend(model, wheel))


# Settle after a nudge. Dec 14 drives (steering recorder, 471 nudges: a press of 0.1-1.5 s while openpilot steered): in
# the 1.5 s after a nudge the wheel bounced (back, past, back again) 30% of the time and openpilot's torque changed
# direction 4+ times after 37% of nudges in a bend. The cause, in bends: a hand resting on the wheel flickers between
# pressed and not (most of the target's jumps came as the hand went back on), and each flicker switched the target between
# the driver's spot (ReleaseHold follows the wheel while they push into the turn) and the model's request: the motor chased
# each switch, overshot and corrected. Now, from a press until SETTLE_S after it ends, the gap between the target and the
# model's (smoothed) request moves toward the driver's hand at once (it never pulls against a push) but away from it only
# gliding (SETTLE_RC): no snapping back on every flicker. The model's own turning passes straight through (only the switch
# is smoothed, never the road). After a press of SETTLE_MIN_PRESS_S or more the damping is SETTLE_KD_SCALE stronger,
# fading back to normal over the window, so the wheel settles once. Not while a release hold has the wheel (holding the
# driver's angle starts at the wheel; handing over to the model, its full torque is the point), nor for a bend the other way.
SETTLE_S = 1.5  # s after a press
SETTLE_MIN_PRESS_S = 0.1  # s: a press at least this long gets the extra damping after it (a brush doesn't)
SETTLE_RC = 0.3  # s: how gently the gap to the request glides away from the hand
SETTLE_KD_SCALE = 2.0  # damping this much stronger as a nudge ends, back to normal by SETTLE_S (more risks the flutter an
                       # unfiltered damping term once gave)


class NudgeSettle:
  def __init__(self, dt):
    self.dt = dt
    self.reset()

  def reset(self):
    self.press_for = 0.0
    self.active = False  # a press now or within SETTLE_S
    self.t: float | None = None  # s since the press ended (None: pressed, or not settling)
    self.damp = False  # that press was a nudge (not a brush): extra damping
    self.gap = 0.0  # the gap between the target and the request, as steered

  def update(self, target: float, request: float, wheel: float, pressed: bool, holding: bool) -> tuple[float, float]:
    """Returns (target, damping scale). request: the model's smoothed angle the target comes from. holding: the
    release hold has the wheel (its target is used as is)."""
    gap = target - request
    if pressed:
      if not self.active:
        self.active, self.gap = True, gap
      self.press_for += self.dt
      self.t = None
    elif self.active:
      if self.t is None:  # the press just ended
        self.t, self.damp = 0.0, self.press_for >= SETTLE_MIN_PRESS_S
      self.press_for = 0.0
      self.t += self.dt
      if self.t >= SETTLE_S:
        self.active, self.t = False, None
    if not self.active:
      self.gap = gap
      return target, 1.0
    if holding or ReleaseHold._other_bend(request, wheel) or abs(target - wheel) <= abs(request + self.gap - wheel):
      self.gap = gap  # a hold, a bend the other way, or toward the hand: at once
    else:
      self.gap += (gap - self.gap) * self.dt / (SETTLE_RC + self.dt)  # away from the hand: gliding
    damping = 1.0
    if self.t is not None and self.damp:
      damping += (SETTLE_KD_SCALE - 1.0) * (1.0 - self.t / SETTLE_S)
    return request + self.gap, damping


def _scale_gain(gain, scale):
  bp, v = gain
  return list(bp), [x * scale for x in v]


class WobbleGate:
  def __init__(self, dt):
    self.avg = FirstOrderFilter(0.0, GATE_AVG_RC, dt, initialized=False)
    self.weight = FirstOrderFilter(0.0, GATE_WEIGHT_RC, dt)

  def reset(self):
    self.avg.initialized = False
    self.weight.x = 0.0

  def update(self, request, v_ego):
    avg = self.avg.update(request)
    dev = request - avg
    target = float(np.interp(v_ego, GATE_SPEED_BP, [1., 0.]) * np.interp(abs(avg), GATE_STRAIGHT_BP, [1., 0.]))
    w = self.weight.update(target)
    gated = avg + math.copysign(max(abs(dev) - GATE_DEADBAND, 0.), dev)
    return w * gated + (1. - w) * request, w


class LatControlPID(LatControl):
  def __init__(self, CP, CP_SP, CI, dt):
    super().__init__(CP, CP_SP, CI, dt)
    self._stock_kp = (list(CP.lateralTuning.pid.kpBP), list(CP.lateralTuning.pid.kpV))
    self._stock_ki = (list(CP.lateralTuning.pid.kiBP), list(CP.lateralTuning.pid.kiV))
    self._stock_kf = CP.lateralTuning.pid.kf
    self.pid = PIDController(self._stock_kp, self._stock_ki,
                             pos_limit=self.steer_max, neg_limit=-self.steer_max)
    self.ff_factor = self._stock_kf
    self.get_steer_feedforward = CI.get_steer_feedforward_function()

    self._params = Params()
    self._param_poll_time = 0.0
    self.planted: bool | None = None
    self.trims = (1.0, 1.0)  # the driver's damping and centering trims (PLANTED_TRIMS)
    self._desired_angle = FirstOrderFilter(0.0, PLANTED_DESIRED_FILTER_RC, dt, initialized=False)
    self._desired_rate = FirstOrderFilter(0.0, PLANTED_RATE_FILTER_RC, dt)
    self._wheel_rate = FirstOrderFilter(0.0, PLANTED_WHEEL_RATE_FILTER_RC, dt, initialized=False)
    self._last_angle_des: float | None = None
    self._wobble_gate = WobbleGate(dt)
    self._oversteer_gate = OversteerGate(dt)
    self._wind_in_stop = WindInStop(dt)
    self._release_hold = ReleaseHold(dt)
    self._nudge_settle = NudgeSettle(dt)
    self._update_planted()

  def _reset_planted_filters(self):
    self._wobble_gate.reset()
    self._oversteer_gate.reset()
    self._wind_in_stop.reset()
    self._release_hold.reset()
    self._nudge_settle.reset()
    self._desired_angle.initialized = False
    self._wheel_rate.initialized = False
    self._desired_rate.x = 0.0
    self._last_angle_des = None

  def _trim(self, key: str) -> float:
    """A driver's trim (PLANTED_TRIMS by its index); 100% if it isn't set or can't be read."""
    try:
      i = self._params.get(key)
      i = PLANTED_TRIM_DEFAULT if i is None else int(i)
    except Exception:
      i = PLANTED_TRIM_DEFAULT
    return PLANTED_TRIMS[min(max(i, 0), len(PLANTED_TRIMS) - 1)]

  def _update_planted(self):
    now = time.monotonic()
    if now < self._param_poll_time:
      return
    self._param_poll_time = now + PARAM_POLL_INTERVAL

    planted = self._params.get_bool(PLANTED_STEERING_PARAM)
    trims = (self._trim(PLANTED_DAMPING_PARAM), self._trim(PLANTED_CENTERING_PARAM))
    if planted == self.planted and trims == self.trims:
      return
    if planted != self.planted:
      self._reset_planted_filters()
    self.planted, self.trims = planted, trims

    if planted:
      damping, centering = trims
      kp = _scale_gain(self._stock_kp, PLANTED_KP_SCALE)
      self.pid._k_p = kp
      self.pid._k_i = _scale_gain(self._stock_ki, PLANTED_KI_SCALE * centering)
      self.pid._k_d = _scale_gain(kp, PLANTED_KD_SECONDS * damping)
      self.ff_factor = self._stock_kf * PLANTED_KF_SCALE
    else:
      self.pid._k_p = self._stock_kp
      self.pid._k_i = self._stock_ki
      self.pid._k_d = ([0.], [0.])
      self.ff_factor = self._stock_kf

  def update(self, active, CS, VM, params, steer_limited_by_safety, desired_curvature, calibrated_pose, curvature_limited, lat_delay):
    self._update_planted()

    pid_log = log.ControlsState.LateralPIDState.new_message()
    pid_log.steeringAngleDeg = float(CS.steeringAngleDeg)
    pid_log.steeringRateDeg = float(CS.steeringRateDeg)

    # The angle the plan asks for, before any smoothing. Logged as steeringAngleDesiredDeg so logs
    # still show the raw request; angleError is measured against the (smoothed) target actually tracked.
    angle_request_no_offset = math.degrees(VM.get_steer_from_curvature(-desired_curvature, CS.vEgo, params.roll))
    pid_log.steeringAngleDesiredDeg = angle_request_no_offset + params.angleOffsetDeg

    if not active:
      self._reset_planted_filters()

    if self.planted and active and PLANTED_DESIRED_FILTER_RC > 0.:
      gated_request, _ = self._wobble_gate.update(angle_request_no_offset, CS.vEgo)
      exiting = self._desired_angle.initialized and unwinding(gated_request, self._desired_angle.x)
      self._desired_angle.update_alpha(UNWIND_FILTER_RC if exiting else PLANTED_DESIRED_FILTER_RC)
      angle_steers_des_no_offset = self._desired_angle.update(gated_request)
      rate_ref_no_offset = angle_steers_des_no_offset
      wheel_no_offset = CS.steeringAngleDeg - params.angleOffsetDeg
      # turn has peaked: stop winding in and bring the target down with the request (see WindInStop)
      driver_into_turn = CS.steeringPressed and CS.steeringTorque * angle_request_no_offset > 0.
      angle_steers_des_no_offset *= self._wind_in_stop.update(angle_request_no_offset, angle_steers_des_no_offset,
                                                              wheel_no_offset, CS.vEgo, driver_into_turn)
      smoothed_request = angle_steers_des_no_offset  # the model's, smoothed (before the hold)
      # the driver helped it round a bend and let go: no spring back out of the turn (ReleaseHold)
      angle_steers_des_no_offset, release_torque = self._release_hold.update(angle_steers_des_no_offset, wheel_no_offset,
                                                                             CS.steeringPressed, CS.steeringTorque, CS.vEgo,
                                                                             CS.steeringRateDeg, angle_request_no_offset)
      # a nudge just ended: glide to the target instead of jumping, with more damping for a moment (NudgeSettle)
      angle_steers_des_no_offset, damping_scale = self._nudge_settle.update(
        angle_steers_des_no_offset, smoothed_request, wheel_no_offset, CS.steeringPressed, self._release_hold.state is not None)
    else:
      angle_steers_des_no_offset = angle_request_no_offset
      rate_ref_no_offset = angle_steers_des_no_offset
      release_torque = 0.0
      damping_scale = 1.0
    angle_steers_des = angle_steers_des_no_offset + params.angleOffsetDeg
    # the damping term follows the smoothed request, not the wind-in hold, so engaging the hold doesn't kick the wheel
    rate_ref = rate_ref_no_offset + params.angleOffsetDeg
    error = angle_steers_des - CS.steeringAngleDeg
    pid_log.angleError = error

    if not active:
      output_torque = 0.0
      pid_log.active = False

    else:
      # Rate of the steering error, for the damping term: (desired rate) - (actual wheel rate).
      if self._last_angle_des is None:
        self._desired_rate.x = 0.0
      else:
        self._desired_rate.update((rate_ref - self._last_angle_des) / self.dt)
      self._last_angle_des = rate_ref
      error_rate = (self._desired_rate.x - self._wheel_rate.update(CS.steeringRateDeg)) * damping_scale

      # offset does not contribute to resistive torque
      ff = self.ff_factor * self.get_steer_feedforward(angle_steers_des_no_offset, CS.vEgo)
      freeze_integrator = steer_limited_by_safety or CS.steeringPressed or CS.vEgo < 5

      output_torque = self.pid.update(error,
                                error_rate=error_rate,
                                feedforward=ff,
                                speed=CS.vEgo,
                                freeze_integrator=freeze_integrator)
      if self.planted:
        output_torque = self._oversteer_gate.update(output_torque, CS.steeringTorque, CS.steeringPressed, error)
        if release_torque:  # the driver's share, handed over: at least this much torque into the turn
          side = math.copysign(1., release_torque)
          output_torque = side * min(max(side * output_torque, abs(release_torque) * self.steer_max), self.steer_max)

      pid_log.active = True
      pid_log.p = float(self.pid.p)
      pid_log.i = float(self.pid.i)
      pid_log.f = float(self.pid.f)
      pid_log.output = float(output_torque)
      pid_log.saturated = bool(self._check_saturation(self.steer_max - abs(output_torque) < 1e-3, CS, steer_limited_by_safety, curvature_limited))

    return output_torque, angle_steers_des, pid_log
