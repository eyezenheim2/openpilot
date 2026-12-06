import math

from openpilot.selfdrive.locationd.shake_calibd import COOLDOWN_S, G, RATE_HZ, ShakeDetector


def _settled():
  det = ShakeDetector()
  for i in range(int(4.5 * RATE_HZ)):  # at rest first: the sensor and the slow average settle
    det.update(i / RATE_HZ, 0.0, 0.0, G)
  return det


def _run(det, seconds, accel, t0=5.0):
  hits = []
  for i in range(int(seconds * RATE_HZ)):
    t = t0 + i / RATE_HZ
    if det.update(t, *accel(t)):
      hits.append(t)
  return hits


def test_a_few_firm_shakes_by_hand_reset_calibration_once():
  det = _settled()
  hits = _run(det, 4.0, lambda t: (1.2 * G * math.sin(2 * math.pi * 3 * t), 0.0, G))  # 3 shakes a second
  assert len(hits) == 1 and hits[0] < 5.0 + 2.5  # within about two seconds, and once (cooldown)


def test_sitting_still_a_door_slam_or_someone_getting_in_dont():
  det = _settled()
  assert _run(det, 5.0, lambda t: (0.02 * G, 0.0, G)) == []  # still
  slam = lambda t: (1.5 * G * math.exp(-t / 0.05) * math.sin(2 * math.pi * 12 * t), 0.0, G)  # noqa: E731
  assert _run(det, 2.0, slam) == []  # a door slam rings briefly
  rock = lambda t: (0.3 * G * math.sin(2 * math.pi * 1.5 * t), 0.0, G)  # noqa: E731
  assert _run(det, 5.0, rock) == []  # the car rocking as someone gets in


def test_after_a_reset_another_shake_waits_for_the_cooldown():
  det = _settled()
  shake = lambda t: (1.2 * G * math.sin(2 * math.pi * 3 * t), 0.0, G)  # noqa: E731
  assert len(_run(det, 3.0, shake)) == 1
  assert _run(det, 3.0, shake, t0=10.0) == []  # too soon
  assert len(_run(det, 3.0, shake, t0=10.0 + COOLDOWN_S)) == 1


def test_out_of_the_car_picking_it_up_shows_the_hint_but_resting_noise_doesnt():
  import random
  from openpilot.selfdrive.locationd.shake_calibd import HINT, HINT_S, Hint
  shown = []
  h = Hint(show=lambda key, on: shown.append((key, on)))
  det = ShakeDetector()
  rnd = random.Random(1)
  det.update(0.0, 0.0, 0.0, 0.0)  # the sensor not ready yet: ignored
  for i in range(int(20 * RATE_HZ)):  # resting, with noise and a fan's buzz
    t = i / RATE_HZ
    det.update(t, rnd.gauss(0, 0.01 * G) + 0.03 * G * math.sin(2 * math.pi * 23 * t), rnd.gauss(0, 0.01 * G), G)
    h.update(t, det.moved, True, False)
  det.update(20.0, 0.6 * G, 0.0, G)  # one bump of the table
  h.update(20.0, det.moved, True, False)
  assert shown == []
  for i in range(int(1.0 * RATE_HZ)):  # picked up
    t = 21.0 + i / RATE_HZ
    det.update(t, 0.3 * G * math.sin(2 * math.pi * 1.5 * (t - 21.0)), 0.2 * G, G)
    h.update(t, det.moved, True, False)
  assert shown == [(HINT, True)]
  h.update(22.0 + HINT_S + 1, False, True, False)
  assert shown[-1] == (HINT, False)  # set down a while: gone
  h.update(300.0, True, False, False)
  assert len(shown) == 2  # in the car: never


def test_with_bookmarks_waiting_the_first_shake_sends_them_then_shakes_are_calibration_again():
  from openpilot.selfdrive.locationd import shake_calibd as sc
  shown = {}

  class Params:
    def __init__(self):
      self.v = {}

    def get_bool(self, k):
      return self.v.get(k, False)

    def put_bool(self, k, b):
      self.v[k] = b
  params, waiting = Params(), ['r--1', 'r--2']
  marks = sc.Bookmarks(params, pending=lambda: list(waiting), show=lambda k, on, extra=None: shown.__setitem__(k, (on, extra)))
  marks.update(0.0)
  assert marks.to_send and shown.get(sc.SENDING, (False,))[0] is False  # waiting, nothing asked for yet
  marks.send(1.0)  # the first shake
  assert not marks.to_send and shown[sc.SENDING] == (True, '2')  # sending: the next shakes are calibration
  waiting.pop()
  marks.update(10.0)
  assert shown[sc.SENDING] == (True, '1')
  waiting.pop()
  marks.update(20.0)  # all up
  assert shown[sc.SENDING] == (False, None) and not params.get_bool('BookmarksSend') and not marks.to_send


def test_the_hint_asks_for_bookmarks_while_they_wait_then_for_calibration():
  from openpilot.selfdrive.locationd.shake_calibd import HINT, HINT_BOOKMARKS, Hint
  shown = []
  h = Hint(show=lambda key, on, extra=None: shown.append((key, on, extra)))
  h.update(1.0, True, True, False, HINT_BOOKMARKS, '2')
  assert shown == [(HINT_BOOKMARKS, True, '2')]
  h.update(2.0, True, True, False, HINT)  # sent: back to calibration
  assert shown[-2:] == [(HINT_BOOKMARKS, False, None), (HINT, True, None)]
