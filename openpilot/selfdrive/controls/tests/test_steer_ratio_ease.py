from openpilot.selfdrive.controls.lib.steer_ratio_ease import STEER_RATIO_EASE_INTERVAL, SteerRatioEase


def _run(ease, target, seconds, t0=0.0, dt=0.01):
  out, t = [], t0
  while t < t0 + seconds:
    out.append(ease.update(target, t))
    t += dt
  return out


def test_a_change_goes_one_value_at_a_time():
  e = SteerRatioEase()
  e.update(15.3, 0.0)  # in use: 15.3
  seen = _run(e, 16.1, 3.0, t0=0.01)  # set to 16.1
  steps = sorted(set(round(v, 2) for v in seen))
  assert steps == [15.4, 15.5, 15.6, 15.7, 15.8, 15.9, 16.0, 16.1]  # every value, none skipped
  assert seen[-1] == 16.1
  assert abs(len([v for v in seen if v < 16.1]) * 0.01 - 7 * STEER_RATIO_EASE_INTERVAL) < 0.05  # 0.25 s per value, the last too


def test_back_to_learned_eases_down_too_and_learned_drift_is_followed_as_is():
  e = SteerRatioEase()
  e.update(19.1, 0.0)  # a fixed 19.1, back to the learned 15.3: 38 steps, ~9.5 s
  seen = _run(e, 15.3, 12.0, t0=0.01)
  assert seen[-1] == 15.3 and all(a - b <= 0.1 + 1e-9 for a, b in zip(seen, seen[1:], strict=False))
  assert e.update(15.32, 20.0) == 15.32 and e.update(15.35, 20.01) == 15.35  # the learned ratio's drift: as is
