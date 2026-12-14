"""Release hold: the driver helps the low-torque car round a steep bend and lets go: no spring back out of the turn."""
import pytest
from openpilot.selfdrive.controls.lib.latcontrol_pid import (RELEASE_BLEND_S, RELEASE_HOLD_S, RELEASE_TORQUE,
                                                              ReleaseHold)

DT = 0.01
HELP = 1500.0  # driver torque into a right (positive) bend


def run(hold, seconds, request, wheel, pressed, driver=0.0, v=8.0):
  """request / wheel: a number or a function of time. Returns [(target, least torque)]."""
  out = []
  for n in range(round(seconds / DT)):
    t = n * DT
    rq = request(t) if callable(request) else request
    wh = wheel(t) if callable(wheel) else wheel
    out.append(hold.update(rq, wh, pressed, driver, v))
  return out


def helped(hold, request=70.0, wheel=60.0, v=8.0):
  run(hold, 1.0, request, wheel, True, HELP, v)


def test_untouched_without_the_driver():
  assert run(ReleaseHold(DT), 2.0, 30.0, 10.0, False) == [(30.0, 0.0)] * 200


def test_untouched_while_the_driver_helps():
  assert run(ReleaseHold(DT), 1.0, 70.0, 60.0, True, HELP) == [(70.0, 0.0)] * 100


def test_the_model_wants_more_turn_full_torque_until_the_wheel_gets_there():
  # the car can't reach the model's 70 deg alone; the driver helped it to 60 and lets go
  h = ReleaseHold(DT)
  helped(h)
  out = run(h, 1.0, 70.0, 60.0, False)
  assert all(tg == 70.0 and tq == RELEASE_TORQUE for tg, tq in out)  # the driver's share taken over: no sag back
  out = run(h, 2.0, 70.0, 70.5, False)  # the wheel caught up: the model's own steering, the extra torque eases off
  assert out[-1] == (70.0, 0.0) and all(b[1] <= a[1] for a, b in zip(out, out[1:], strict=False))


def test_the_bend_ending_hands_back_to_the_model():
  h = ReleaseHold(DT)
  helped(h)
  out = run(h, 3.0, lambda t: 70.0 - 30.0 * t, 60.0, False)  # the bend straightens out
  assert out[0][1] == RELEASE_TORQUE
  done = next(i for i, (tg, tq) in enumerate(out) if tq == 0.0)
  assert all(abs(tg - (70.0 - 30.0 * i * DT)) < 1e-9 for i, (tg, tq) in enumerate(out))  # the target is the model's all along
  back = round((10.0 / 30.0) / DT)  # the request comes back to the wheel (60 deg) here
  assert out[back + 100][1] < 0.05 and done * DT < 2.0  # and the extra torque fades out over about a second


def test_driver_turned_further_than_the_model_wants_the_angle_is_held_then_eased_over():
  h = ReleaseHold(DT)
  helped(h, request=40.0, wheel=55.0)
  out = run(h, 4.0, 40.0, 55.0, False)
  hold_n = round(RELEASE_HOLD_S[0] / DT)
  assert all(tg == 55.0 and tq == RELEASE_TORQUE for tg, tq in out[:hold_n - 1])  # stays where they left it
  blend = [tg for tg, _ in out[hold_n:hold_n + round(RELEASE_BLEND_S / DT)]]
  assert all(0.0 <= a - b < 0.25 for a, b in zip(blend, blend[1:], strict=False))  # eases over, never a jump
  assert out[-1] == (40.0, 0.0)


def test_no_extra_torque_past_the_target():
  h = ReleaseHold(DT)
  helped(h)
  run(h, 0.01, 70.0, 60.0, False)
  out = run(h, 2.0, 70.0, 72.0, False)  # let go at 60, the wheel then swings past the request
  assert out[100][1] < 0.05 and out[-1][1] == 0.0


def test_only_after_helping_into_a_real_bend():
  h = ReleaseHold(DT)
  run(h, 1.0, 30.0, 50.0, True, -HELP)  # the driver held it back (against the turn): the model takes it back as before
  assert run(h, 0.5, 30.0, 50.0, False) == [(30.0, 0.0)] * 50
  run(h, 1.0, 4.0, 6.0, True, HELP)  # a lane change nudge, not a bend
  assert run(h, 0.5, 4.0, 6.0, False) == [(4.0, 0.0)] * 50
  run(h, 0.1, 70.0, 60.0, True, HELP)  # a brush
  assert run(h, 0.5, 70.0, 60.0, False) == [(70.0, 0.0)] * 50


def test_left_bends_too():
  h = ReleaseHold(DT)
  run(h, 1.0, -70.0, -60.0, True, -HELP)
  tg, tq = run(h, 0.5, -70.0, -60.0, False)[-1]
  assert tg == -70.0 and tq == -RELEASE_TORQUE


def test_shorter_at_speed():
  h = ReleaseHold(DT)
  helped(h, request=8.0, wheel=15.0, v=30.0)
  out = run(h, 3.0, 8.0, 15.0, False, v=30.0)
  assert abs(sum(tg == 15.0 for tg, _ in out) - round(RELEASE_HOLD_S[1] / DT)) <= 1


def test_no_hold_when_the_model_already_steers_into_the_next_bend():
  h = ReleaseHold(DT)  # an S: the driver helped the right bend (+40), the model already wants the left one (-20)
  helped(h, request=-20.0, wheel=40.0)
  assert run(h, 0.5, -20.0, 40.0, False) == [(-20.0, 0.0)] * 50


def test_no_hold_when_the_model_already_wants_the_other_way_but_the_smoothed_request_lags():
  # Dec 13, 6:36:04, pulling away at 3 mph: the driver turned left (-21.6), the model already wanted right (+12.5),
  # the smoothed request still near center (-5): the old check let it hold left at full torque for half a second
  h = ReleaseHold(DT)
  for _ in range(100):
    h.update(-5.0, -21.6, True, -HELP, 1.2, 0.0, 12.5)
  out = [h.update(-5.0, -21.6, False, 0.0, 1.2, 0.0, 12.5) for _ in range(50)]
  assert out == [(-5.0, 0.0)] * 50 and h.state is None
  h = ReleaseHold(DT)  # without the model's own angle it held (the bug)
  run(h, 1.0, -5.0, -21.6, True, -HELP, 1.2)
  assert run(h, 0.1, -5.0, -21.6, False, v=1.2)[-1] == (-21.6, -RELEASE_TORQUE)


def test_a_hold_ends_once_the_model_turns_the_other_way_before_the_smoothed_request():
  h = ReleaseHold(DT)
  helped(h, request=40.0, wheel=55.0)
  run(h, 0.2, 40.0, 55.0, False)
  assert h.state == 'hold'
  tg, tq = h.update(5.0, 55.0, False, 0.0, 8.0, 0.0, -15.0)  # the model wants the next bend; the smoothed request lags
  assert h.state is None and tg == 5.0


def test_the_models_own_angle_a_little_the_other_way_still_holds():
  h = ReleaseHold(DT)  # Dec 12 pulling away from home: the model at -8.5 is not a bend the other way, either angle
  for _ in range(100):
    h.update(-8.5, 23.5, True, HELP, 2.0, 0.0, -8.5)
  tg, tq = h.update(-8.5, 23.5, False, 0.0, 2.0, 0.0, -8.5)
  assert tg == 23.5 and tq == RELEASE_TORQUE


def test_pressing_again_starts_over():
  h = ReleaseHold(DT)
  helped(h)
  run(h, 0.5, 70.0, 60.0, False)
  assert run(h, 0.5, 70.0, 65.0, True, HELP) == [(70.0, 0.0)] * 50


def test_a_model_only_a_little_the_other_way_still_holds():
  # Dec 12, pulling away from home: the driver turned right, the model asked -8.5 deg; the wheel sprang back past center
  h = ReleaseHold(DT)
  helped(h, request=-8.5, wheel=23.5)
  tg, tq = run(h, 0.5, -8.5, 23.5, False)[-1]
  assert tg == 23.5 and tq == RELEASE_TORQUE


# --- caught while the hand eases off; a light push back ignored at first (Dec 12 afternoon steering recorder) ---
from openpilot.selfdrive.controls.lib.latcontrol_pid import (RELEASE_IGNORE_S, RELEASE_IGNORE_TORQUE,
                                                              RELEASE_MODEL_GAP)


def easing(hold, request, wheel=60.0, push=500.0, rate=-40.0, steps=1):
  """Still pressed, the push down to `push` (from HELP) and the wheel unwinding at `rate` deg/s."""
  return [hold.update(request, wheel, True, push, 8.0, rate) for _ in range(steps)][-1]


def test_caught_while_the_hand_eases_off():
  hold = ReleaseHold(DT)
  helped(hold, request=55.0, wheel=60.0)
  target, torque = easing(hold, 55.0)
  assert hold.state == 'hold' and torque == RELEASE_TORQUE and target == 60.0
  hold = ReleaseHold(DT)
  helped(hold, request=62.0, wheel=60.0)
  target, torque = easing(hold, 62.0)  # the model wants more: it has the wheel, with the torque
  assert hold.state == 'model' and torque == RELEASE_TORQUE and target == 62.0


def test_not_caught_while_still_pushing_firmly():
  hold = ReleaseHold(DT)
  helped(hold, request=62.0, wheel=60.0)
  assert easing(hold, 62.0, push=1200.0) == (62.0, 0.0) and hold.state is None


def test_not_caught_while_the_wheel_is_still():
  hold = ReleaseHold(DT)
  helped(hold, request=62.0, wheel=60.0)
  assert easing(hold, 62.0, rate=-5.0) == (62.0, 0.0) and hold.state is None


def test_not_caught_at_the_end_of_a_turn():
  """The model wants far less turn and both are unwinding: the driver is straightening up, let the wheel go."""
  hold = ReleaseHold(DT)
  helped(hold, request=60.0 - RELEASE_MODEL_GAP - 15.0, wheel=60.0)
  # no hold, and the target follows the wheel back down with the hand (no pulling against it either way)
  assert easing(hold, 60.0 - RELEASE_MODEL_GAP - 15.0) == (60.0, 0.0) and hold.state is None


def test_caught_holds_the_furthest_lately_not_far_past_the_model():
  hold = ReleaseHold(DT)
  run(hold, 0.5, 62.0, 66.0, True, HELP)
  run(hold, 0.3, 62.0, 60.0, True, HELP)  # last 0.3 s at 60, so 66 is too long ago
  easing(hold, 62.0, wheel=58.0)
  assert hold.held == 60.0
  hold = ReleaseHold(DT)
  run(hold, 1.0, 50.0, 75.0, True, HELP)  # the wheel at 75, the model at 50
  easing(hold, 50.0, wheel=59.0)
  assert hold.held == 50.0 + RELEASE_MODEL_GAP


def test_light_push_back_ignored_at_first_when_the_model_agrees():
  hold = ReleaseHold(DT)
  helped(hold, request=62.0, wheel=60.0)
  run(hold, 0.2, 62.0, 60.0, False)
  light = -(RELEASE_IGNORE_TORQUE - 250.0)
  assert hold.update(62.0, 58.0, True, light, 8.0, -30.0)[1] > 0.  # the wheel turning back against a resting hand
  assert hold.state is not None
  run(hold, RELEASE_IGNORE_S, 62.0, 60.0, False)
  hold.update(62.0, 58.0, True, light, 8.0)  # later on, any push back ends it
  assert hold.state is None and hold.torque == 0.0


def test_firm_push_back_ends_it_at_once():
  hold = ReleaseHold(DT)
  helped(hold, request=62.0, wheel=60.0)
  run(hold, 0.2, 62.0, 60.0, False)
  assert hold.update(62.0, 58.0, True, -RELEASE_IGNORE_TORQUE, 8.0) == (62.0, 0.0) and hold.state is None


def test_light_push_back_ends_it_when_the_model_wants_less():
  hold = ReleaseHold(DT)
  helped(hold, request=30.0, wheel=60.0)
  run(hold, 0.2, 30.0, 60.0, False)
  assert hold.state == 'hold'
  assert hold.update(30.0, 58.0, True, -650.0, 8.0) == (30.0, 0.0) and hold.state is None


def test_helping_again_then_let_go_holds_the_new_angle():
  hold = ReleaseHold(DT)
  helped(hold, request=55.0, wheel=60.0)
  easing(hold, 55.0)
  assert hold.state == 'hold'
  assert hold.update(55.0, 70.0, True, HELP, 8.0) == (70.0, 0.0) and hold.state is None  # pushing harder again
  hold.update(55.0, 72.0, False, 0.0, 8.0)
  assert hold.state == 'hold' and hold.held == 72.0


# --- locked in while helping; nudges arm it ---
from openpilot.selfdrive.controls.lib.latcontrol_pid import RELEASE_MIN_PRESS_S, RELEASE_NUDGE_S


def test_follows_the_push_past_the_model():
  hold = ReleaseHold(DT)
  out = run(hold, 0.5, 50.0, lambda t: 50.0 + 20.0 * t, True, HELP)
  assert out[-1] == (pytest.approx(50.0 + 20.0 * 0.49), 0.0)  # the target is the wheel: openpilot doesn't pull back


def test_model_wanting_more_keeps_its_own_target_while_helping():
  assert run(ReleaseHold(DT), 0.5, 70.0, 60.0, True, HELP)[-1] == (70.0, 0.0)


def test_no_follow_when_pushing_out_of_the_turn():
  assert run(ReleaseHold(DT), 0.5, 40.0, 60.0, True, -HELP)[-1] == (40.0, 0.0)


def test_no_follow_into_the_other_bend():
  assert run(ReleaseHold(DT), 0.5, -30.0, 20.0, True, HELP)[-1] == (-30.0, 0.0)


def test_held_spot_moves_in_with_a_light_push():
  hold = ReleaseHold(DT)
  helped(hold, request=55.0, wheel=60.0)
  run(hold, 0.1, 55.0, 60.0, False)
  assert hold.state == 'hold'
  run(hold, 0.2, 55.0, 64.0, True, 700.0)  # a light push further in, under the helping-again line
  assert hold.state == 'hold' and hold.held == 64.0


def test_a_nudge_arms_it_when_the_model_wants_the_turn():
  hold = ReleaseHold(DT)
  run(hold, RELEASE_NUDGE_S + 0.02, 58.0, 60.0, True, HELP)
  run(hold, 0.1, 58.0, 60.0, False)
  assert hold.state == 'hold' and hold.held == 60.0


def test_a_nudge_doesnt_arm_it_when_the_model_wants_far_less():
  hold = ReleaseHold(DT)
  run(hold, RELEASE_NUDGE_S + 0.02, 60.0 - RELEASE_MODEL_GAP - 5.0, 60.0, True, HELP)
  run(hold, 0.1, 60.0 - RELEASE_MODEL_GAP - 5.0, 60.0, False)
  assert hold.state is None
  hold = ReleaseHold(DT)  # a longer push still does, as before
  run(hold, RELEASE_MIN_PRESS_S + 0.02, 30.0, 60.0, True, HELP)
  run(hold, 0.1, 30.0, 60.0, False)
  assert hold.state == 'hold'
