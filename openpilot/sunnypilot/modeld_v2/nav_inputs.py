"""Navigate on openpilot's two inputs for the driving models that have them (Legacy Models: LAv2 to Duck Amigo).

The route map comes from navmodeld and the upcoming turns from navd. All zeros is what these models saw in training
without a route, so anything missing, stale or odd gives zeros and the model drives on camera alone.
"""
import numpy as np

from openpilot.common.swaglog import cloudlog

FEATURE_LEN = 256
INSTRUCTION_BINS = 50  # 20 m each, from 500 m behind the car to 500 m ahead
INSTRUCTION_LEN = INSTRUCTION_BINS * 3  # (other, left, right) for each
MAX_MAP_AGE = 1.5  # seconds, three navmodeld updates
MAX_INSTRUCTION_AGE = 3.0  # seconds, three navd updates
MAX_LOCATION_AGE = 2.5  # seconds since the GPS fix the map was drawn for
LEFT = ('left', 'slight left', 'sharp left')
RIGHT = ('right', 'slight right', 'sharp right')


def encode_maneuvers(maneuvers) -> np.ndarray:
  instructions = np.zeros(INSTRUCTION_LEN, dtype=np.float32)
  for maneuver in maneuvers:
    if not np.isfinite(maneuver.distance):
      continue
    distance_idx = INSTRUCTION_BINS // 2 + int(maneuver.distance / 20)
    direction_idx = 1 if maneuver.modifier in LEFT else 2 if maneuver.modifier in RIGHT else 0
    if 0 <= distance_idx < INSTRUCTION_BINS:
      instructions[distance_idx * 3 + direction_idx] = 1
  return instructions


class NavInputs:
  def __init__(self):
    self.enabled = False
    self.active = False
    self.features = np.zeros(FEATURE_LEN, dtype=np.float32)
    self.instructions = np.zeros(INSTRUCTION_LEN, dtype=np.float32)

  def _usable(self, sm, now: float) -> bool:
    if not self.enabled:
      return False
    if not (sm.seen['navModel'] and sm.valid['navModel'] and now - sm.recv_time['navModel'] < MAX_MAP_AGE):
      return False
    if not (sm.seen['navInstruction'] and sm.valid['navInstruction'] and now - sm.recv_time['navInstruction'] < MAX_INSTRUCTION_AGE):
      return False
    nav = sm['navModel']
    return now - nav.locationMonoTime / 1e9 < MAX_LOCATION_AGE and len(nav.features) == FEATURE_LEN

  def update(self, sm, now: float) -> tuple[np.ndarray, np.ndarray]:
    active = self._usable(sm, now)
    if active:
      if sm.updated['navModel'] or not self.active:
        self.features = np.array(sm['navModel'].features, dtype=np.float32)
        active = bool(np.isfinite(self.features).all())
      if sm.updated['navInstruction'] or not self.active:
        self.instructions = encode_maneuvers(sm['navInstruction'].allManeuvers)
    if not active:
      self.features = np.zeros(FEATURE_LEN, dtype=np.float32)
      self.instructions = np.zeros(INSTRUCTION_LEN, dtype=np.float32)
    if active != self.active:
      cloudlog.event('navigate on openpilot', active=active)
    self.active = active
    return self.features, self.instructions
