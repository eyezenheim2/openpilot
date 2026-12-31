from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.sunnypilot.modeld_v2.nav_inputs import FEATURE_LEN, INSTRUCTION_LEN, NavInputs, encode_maneuvers

NOW = 1000.


def turn(distance, modifier):
  return SimpleNamespace(distance=distance, modifier=modifier)


class FakeSM(dict):
  def __init__(self):
    super().__init__(navModel=SimpleNamespace(features=[1.] * FEATURE_LEN, locationMonoTime=int((NOW - 0.2) * 1e9)),
                     navInstruction=SimpleNamespace(allManeuvers=[turn(60, 'left')]))
    self.seen, self.valid, self.updated = (dict.fromkeys(self, True) for _ in range(3))
    self.recv_time = dict.fromkeys(self, NOW - 0.1)


def nav():
  n = NavInputs()
  n.enabled = True
  return n


def test_encoding():
  """The same bins and directions as openpilot 0.9.5-0.9.6."""
  out = encode_maneuvers([turn(60, 'left'), turn(0, 'sharp right'), turn(-45, 'straight'), turn(5000, 'left'), turn(499, 'slight left')])
  assert out.shape == (INSTRUCTION_LEN,)
  assert np.flatnonzero(out).tolist() == [23 * 3, 25 * 3 + 2, 28 * 3 + 1, 49 * 3 + 1]
  assert not encode_maneuvers([turn(float('nan'), 'left'), turn(float('inf'), 'left')]).any()


def test_active():
  features, instructions = nav().update(FakeSM(), NOW)
  assert (features == 1).all() and instructions[28 * 3 + 1] == 1


def broken(name):
  sm, n, now = FakeSM(), nav(), NOW
  if name == 'off':
    n.enabled = False
  elif name == 'map invalid':
    sm.valid['navModel'] = False
  elif name == 'map stopped':
    sm.recv_time['navModel'] = NOW - 2
  elif name == 'map never came':
    sm.seen['navModel'] = False
  elif name == 'route invalid':
    sm.valid['navInstruction'] = False
  elif name == 'route stopped':
    sm.recv_time['navInstruction'] = NOW - 4
  elif name == 'old location':
    sm['navModel'].locationMonoTime = int((NOW - 3) * 1e9)
  elif name == 'short':
    sm['navModel'].features = [1.] * 10
  elif name == 'nan':
    sm['navModel'].features = [float('nan')] * FEATURE_LEN
  return sm, n, now


@pytest.mark.parametrize('name', ['off', 'map invalid', 'map stopped', 'map never came', 'route invalid', 'route stopped', 'old location', 'short', 'nan'])
def test_any_doubt_is_zeros(name):
  sm, n, now = broken(name)
  features, instructions = n.update(sm, now)
  assert not features.any() and not instructions.any() and not n.active


def test_drops_and_recovers():
  sm, n = FakeSM(), nav()
  assert n.update(sm, NOW)[0].any()
  assert not n.update(sm, NOW + 5)[0].any()  # both daemons stopped
  sm.recv_time = dict.fromkeys(sm, NOW + 5)
  sm['navModel'].locationMonoTime = int((NOW + 5) * 1e9)
  sm.updated = dict.fromkeys(sm, False)
  features, instructions = n.update(sm, NOW + 5)
  assert features.any() and instructions.any()


def test_kept_between_updates():
  sm, n = FakeSM(), nav()
  n.update(sm, NOW)
  sm.updated = dict.fromkeys(sm, False)
  assert n.update(sm, NOW + 0.3)[0].any()
