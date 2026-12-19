import itertools
from openpilot.common.test import OpenpilotTestCase
from openpilot.common.parameterized import parameterized_class

from openpilot.cereal import log

from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import get_follow_scale, get_safe_obstacle_distance, get_scaled_T_FOLLOW, \
                                                                                 get_stopped_equivalence_factor, get_T_FOLLOW
from openpilot.selfdrive.test.longitudinal_maneuvers.maneuver import Maneuver


def desired_follow_distance(v_ego, v_lead, t_follow=None):
  if t_follow is None:
    t_follow = get_T_FOLLOW()
  return get_safe_obstacle_distance(v_ego, t_follow) - get_stopped_equivalence_factor(v_lead)

def run_following_distance_simulation(v_lead, t_end=100.0, personality=0):
  man = Maneuver(
    '',
    duration=t_end,
    initial_speed=float(v_lead),
    lead_relevancy=True,
    initial_distance_lead=100,
    speed_lead_values=[v_lead],
    breakpoints=[0.],
    personality=personality,
  )
  valid, output = man.evaluate()
  assert valid
  return output[-1,2] - output[-1,1]


@parameterized_class(("personality", "speed"), itertools.product(
                      [log.LongitudinalPersonality.relaxed, # personality
                       log.LongitudinalPersonality.standard,
                       log.LongitudinalPersonality.aggressive],
                      [0,10,35])) # speed
class TestFollowingDistance(OpenpilotTestCase):
  personality: int
  speed: int

  def test_following_distance(self):
    v_lead = float(self.speed)
    simulation_steady_state = run_following_distance_simulation(v_lead, personality=self.personality)
    correct_steady_state = desired_follow_distance(v_lead, v_lead, get_T_FOLLOW(self.personality))
    abs_err_margin = 0.5 if v_lead > 0.0 else 1.15
    self.assertAlmostEqual(simulation_steady_state, correct_steady_state,
                           delta=0.2 * correct_steady_state + abs_err_margin)


def test_follow_distance_setting_reaches_the_gap():
  """Follow Distance per bar, with the personality as the planner gets it: read from a message, not a plain number."""
  P = log.LongitudinalPersonality
  scales = {P.aggressive: 0.5, P.standard: 0.75, P.relaxed: 1.0}
  for name, want in (('aggressive', 0.5), ('standard', 0.75), ('relaxed', 1.0)):
    msg = log.Event.new_message()
    msg.init('selfdriveState').personality = name
    personality = msg.as_reader().selfdriveState.personality
    assert get_follow_scale(scales, personality) == get_follow_scale(scales, getattr(P, name)) == want
    assert get_follow_scale({}, personality) == 1.0
  # on the street the full scale counts; at freeway speed never under 1.0 s
  assert get_scaled_T_FOLLOW(P.aggressive, 0.5, 8.0) == 0.625
  assert get_scaled_T_FOLLOW(P.aggressive, 0.5, 30.0) == 1.0
  assert get_scaled_T_FOLLOW(P.aggressive, 1.0, 30.0) == get_T_FOLLOW(P.aggressive)
