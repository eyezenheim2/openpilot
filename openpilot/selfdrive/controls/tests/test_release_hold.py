"""Release hold: the driver helps the low-torque car round a steep bend and lets go: no spring back out of the turn."""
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
