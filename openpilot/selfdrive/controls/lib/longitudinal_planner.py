#!/usr/bin/env python3
import numpy as np

import openpilot.cereal.messaging as messaging
from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.stop_line_assist import StopLineAssist
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed
from openpilot.selfdrive.controls.lib.closing_guard import ClosingGuard
from openpilot.selfdrive.car import speed_lock
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, LongitudinalPlanSource
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan, should_stop
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog

from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP

A_CRUISE_MAX_VALS = [1.6, 1.2, 0.8, 0.6]  # mvl's cruise speed-up cap without Experimental Mode (mvl mode only)
A_CRUISE_MAX_BP = [0., 10.0, 25., 40.]
J_CRUISE_VALS = [1.6, 1.2, 0.8, 0.6]
J_CRUISE_BP = [0., 10.0, 25., 40.]
A_CRUISE_MIN = -0.5
A_FORCE_DECEL_MIN = -1.2  # unresponsive driver, soft disable
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]


def get_max_accel(v_ego):
  return float(np.interp(v_ego, A_CRUISE_MAX_BP, A_CRUISE_MAX_VALS))


def get_cruise_accel(v_cruise, v_ego, a_cruise_prev, a_target_prev, dt, capped=False, a_min=A_CRUISE_MIN):
  # comma 1.0 (c06483b96): v_ego is the planner's predicted speed (v_desired_filter), no smoothing of the error
  # capped (mvl mode, no Experimental Mode): the cruise target is the only upper bound on acceleration, keep it comfortable
  max_accel = get_max_accel(v_ego) if capped else ACCEL_MAX
  target_accel = np.clip(v_cruise - v_ego, a_min, max_accel)
  j_cruise = np.interp(v_ego, J_CRUISE_BP, J_CRUISE_VALS)
  target_accel = float(np.clip(target_accel, min(a_cruise_prev, a_target_prev) - j_cruise * dt, a_cruise_prev + j_cruise * dt))

  return target_accel


class LongitudinalPlanner(LongitudinalPlannerSP):
  def __init__(self, CP, CP_SP, init_v=0.0, init_a=0.0, dt=DT_MDL):
    self.CP = CP
    self.mpc = LongitudinalMpc(dt=dt)
    LongitudinalPlannerSP.__init__(self, self.CP, CP_SP, self.mpc)
    self.fcw = False
    self.dt = dt
    self.accel_boost = AccelBoost()
    self.stop_line_assist = StopLineAssist(dt)
    self.curve_speed = CurveSpeed(dt)
    self.closing_guard = ClosingGuard(dt)
    # the gas held 3 s to set the speed: the model's mild holding back is lifted, a car ahead that slowed us is
    # followed back up to the held speed (gently), never past it
    self.speed_lock = speed_lock.PlannerHold(dt=dt, settings=self._speed_lock_settings)
    self._people_mono = 0  # the last stopsignd message read for people ahead (speed lock)

    self.v_desired_filter = FirstOrderFilter(init_v, 2.0, self.dt)
    self.a_cruise = init_a
    self.output_a_target = init_a
    self.output_should_stop = False

    self.v_desired_trajectory = np.zeros(CONTROL_N)
    self.a_desired_trajectory = np.zeros(CONTROL_N)
    self.j_desired_trajectory = np.zeros(CONTROL_N)

  def update(self, sm):
    LongitudinalPlannerSP.update(self, sm)

    v_ego = sm['carState'].vEgo
    personality = sm['selfdriveState'].personality
    v_cruise_kph = min(sm['carState'].vCruise, V_CRUISE_MAX)
    v_cruise = v_cruise_kph * CV.KPH_TO_MS
    a_cruise_min = A_CRUISE_MIN
    if sm['controlsState'].forceDecel:
      v_cruise = 0.0
      a_cruise_min = A_FORCE_DECEL_MIN

    long_control_off = sm['controlsState'].longControlState == LongCtrlState.off

    # Reset current state when not engaged, or user is controlling the speed
    reset_state = long_control_off if self.CP.openpilotLongitudinalControl else not sm['selfdriveState'].enabled
    # PCM cruise speed may be updated a few cycles later, check if initialized
    v_cruise_initialized = sm['carState'].vCruise != V_CRUISE_UNSET
    reset_state = reset_state or not v_cruise_initialized

    if reset_state:
      self.v_desired_filter.x = v_ego
      self.output_a_target = np.clip(sm['carState'].aEgo, ACCEL_MIN, ACCEL_MAX)
      self.a_cruise = self.output_a_target
      self.accel_boost.reset()
      self.curve_speed.reset()

    # Prevent divergence, smooth in current v_ego
    self.v_desired_filter.x = max(0.0, self.v_desired_filter.update(v_ego))

    # No change cost when user is controlling the speed, or when standstill
    prev_accel_constraint = not (reset_state or sm['carState'].standstill)

    # Get new v_cruise and a_target from Smart Cruise Control and Speed Limit Assist
    prev_output_a_target = self.output_a_target  # the cruise law's lower bound, before update_targets reseeds it
    v_cruise, self.output_a_target = LongitudinalPlannerSP.update_targets(self, sm, self.v_desired_filter.x, self.output_a_target, v_cruise)

    # a speed lock (selfdrive/car/speed_lock.py): on until the driver ends it, a real slowdown (not one a car ahead made)
    # or a person or bike ahead; back on after a red light openpilot stopped for by itself, going straight on
    cs = sm['carState']
    self.speed_lock.observe(v_ego, cs.steeringAngleDeg, cs.leftBlinker or cs.rightBlinker, self._people_ahead(sm))
    if reset_state:
      self.speed_lock.reset()
      v_hold = None
    else:
      lead = sm['radarState'].leadOne
      v_hold = self.speed_lock.update(v_ego, cs.gasPressed, lead.present, lead.dRel, self._plan_min_v(sm['modelV2'], v_ego),
                                      self._plan_stops(sm['modelV2']), self._speed_limit(), lead.vLead)

    self.mpc.set_weights(prev_accel_constraint, personality=personality)
    if self.CP.openpilotLongitudinalControl:
      self.mpc.set_cur_state(self.v_desired_filter.x, self.output_a_target)
      self.mpc.update(sm['modelV2'], sm['radarState'], personality=personality)
    else:
      self.mpc.set_cur_state(v_ego, sm['carState'].aEgo)
      self.mpc.update(None, sm['radarState'], personality=personality)

    self.v_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.v_solution)
    self.a_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.a_solution)
    self.j_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC[:-1], self.mpc.j_solution)

    # TODO counter is only needed because radar is glitchy, remove once radar is gone
    self.fcw = self.mpc.crash_cnt > 2 and not sm['carState'].standstill
    if self.fcw:
      cloudlog.info("FCW triggered")

    # Save starting point for next iteration
    a_prev = self.output_a_target

    action_t =  self.CP.longitudinalActuatorDelay + DT_MDL
    output_a_target_mpc = get_accel_from_plan(self.v_desired_trajectory, self.a_desired_trajectory, CONTROL_N_T_IDX,
                                              action_t=action_t)
    output_should_stop_mpc = should_stop(v_ego, output_a_target_mpc)
    curve_offset = self.curve_speed.update(sm['modelV2'], sm['vehicleParameters'].roll)
    output_a_target_e2e = sm['modelV2'].action.desiredAcceleration + curve_offset
    output_should_stop_e2e = sm['modelV2'].action.shouldStop

    self.a_cruise = get_cruise_accel(v_cruise, self.v_desired_filter.x, self.a_cruise, prev_output_a_target, self.dt,
                                     capped=self.mvl_mode and not sm['selfdriveState'].experimentalMode, a_min=a_cruise_min)
    if v_hold is not None:  # in hold all speeding up stays gentle and rises gradually (a_cruise is one of the min()
      # candidates below, so this caps the model too): speed_lock.HOLD_A_MAX, FOLLOW_A_MAX behind a close car, HOLD_JERK
      self.a_cruise = min(self.a_cruise, self.speed_lock.a_max(prev_output_a_target))
    cruise_should_stop = should_stop(v_ego, self.a_cruise)

    output_a_target_e2e = self.accel_boost.update(sm, output_a_target_e2e, output_a_target_mpc, self.a_cruise, curve_offset)
    # a speed lock (selfdrive/car/speed_lock.py): keep the held speed where the model only holds back; a lead, firm braking
    # or a real slowdown in the model's plan still win
    if v_hold is not None:
      output_a_target_e2e = self.speed_lock.lift(output_a_target_e2e, self.a_cruise, self._plan_min_v(sm['modelV2'], v_ego), v_hold,
                                                 self._plan_stops(sm['modelV2']))
    # firmer, earlier braking when the model is stopping for a light / stop line (never adds throttle)
    output_a_target_e2e = self.stop_line_assist.update(sm, v_ego, output_a_target_e2e)

    candidates = [(output_a_target_mpc, self.mpc.source, output_should_stop_mpc),
                  (self.a_cruise, LongitudinalPlanSource.cruise, cruise_should_stop)]
    if sm['selfdriveState'].experimentalMode:
      candidates.append((output_a_target_e2e, LongitudinalPlanSource.e2e, output_should_stop_e2e))

    output_a_target, self.mpc.source, _ = min(candidates, key=lambda c: c[0])
    self.output_should_stop = any(should_stop for _, _, should_stop in candidates)
    # the closing guard (closing_guard.py): brakes for a car ahead whose speed was misjudged, from how fast the gap really
    # shrinks; it only ever adds braking
    if reset_state or not self.CP.openpilotLongitudinalControl or self.mvl_mode:  # mvl mode: mvl has no closing guard
      self.closing_guard.reset()
    else:
      lead = sm['radarState'].leadOne
      output_a_target = self.closing_guard.update(v_ego, lead.present, lead.dRel, lead.vLead, output_a_target)
    self.output_a_target = np.clip(output_a_target, ACCEL_MIN, ACCEL_MAX)

    self.v_desired_filter.x = self.v_desired_filter.x + self.dt * (self.output_a_target + a_prev) / 2.0

  @staticmethod
  def _speed_lock_settings():
    params = Params()
    return params.get_bool(speed_lock.RESUME_PARAM), params.get_bool(speed_lock.PEOPLE_PARAM)

  def _people_ahead(self, sm) -> bool:
    """stopsignd's newest message (the comma's camera, YOLO) says a person or bike is ahead near the road."""
    try:
      mono = sm.logMonoTime[speed_lock.PEOPLE_SERVICE]
      if not mono or mono == self._people_mono:
        return False
      self._people_mono = mono
      return speed_lock.people_ahead(bytes(sm[speed_lock.PEOPLE_SERVICE]))
    except (KeyError, AttributeError, TypeError):
      return False

  def _speed_limit(self) -> float | None:
    """The map's (or the car's) speed limit here, m/s, or None if it isn't known (a speed lock comes back only under it)."""
    r = getattr(self, 'resolver', None)
    try:
      if r is not None and (r.speed_limit_valid or r.speed_limit_last_valid) and r.speed_limit_last > 0:
        return float(r.speed_limit_last)
    except AttributeError:
      pass
    return None

  @staticmethod
  def _plan_min_v(model, v_ego: float) -> float:
    """The slowest speed in the model's plan over the next speed_lock.PLAN_S s (0 without a plan: nothing is lifted)."""
    v = np.asarray(model.velocity.x)
    t = np.asarray(ModelConstants.T_IDXS)
    if v.size != t.size or v.size == 0:
      return 0.0
    return float(v[t <= speed_lock.PLAN_S].min())

  @staticmethod
  def _plan_stops(model) -> bool:
    """The model plans a full stop somewhere in its plan (a red light, a stop line): a speed lock lifts nothing then."""
    v = np.asarray(model.velocity.x)
    return bool(v.size and v.min() < speed_lock.STOP_V)

  def publish(self, sm, pm):
    plan_send = messaging.new_message('longitudinalPlan')

    plan_send.valid = sm.all_checks()

    longitudinalPlan = plan_send.longitudinalPlan
    longitudinalPlan.modelMonoTime = sm.logMonoTime['modelV2']
    longitudinalPlan.processingDelay = (plan_send.logMonoTime - sm.logMonoTime['modelV2']) / 1e9
    longitudinalPlan.solverExecutionTime = self.mpc.solve_time

    longitudinalPlan.speeds = self.v_desired_trajectory.tolist()
    longitudinalPlan.accels = self.a_desired_trajectory.tolist()
    longitudinalPlan.jerks = self.j_desired_trajectory.tolist()

    longitudinalPlan.hasLead = sm['radarState'].leadOne.present or sm['radarState'].leadTwo.present
    longitudinalPlan.longitudinalPlanSource = self.mpc.source
    longitudinalPlan.fcw = self.fcw

    longitudinalPlan.aTarget = float(self.output_a_target)
    longitudinalPlan.shouldStop = bool(self.output_should_stop)
    longitudinalPlan.allowBrake = True

    pm.send('longitudinalPlan', plan_send)

    self.publish_longitudinal_plan_sp(sm, pm)
