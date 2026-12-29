"""
Let go of the wheel before the driver runs it into its end stop.

The 2023+ Accord's steering unit (EPS) drops LKAS once the driver's torque passes ~4100 (STEER_TORQUE_SENSOR), which
in practice is the wheel being pushed against its stop in a tight, slow turn. If openpilot is requesting steering at
that moment and the push is held, the EPS can go on to LOW_SPEED_LOCKOUT and stay there, at any speed
(000005bd--eb5ce25d9b: locked out from 140 s to the end, up to 25 mph). With no request active the same push only
raised NO_TORQUE_ALERT_2, which cleared as soon as the torque eased (0000045d--14bc23ce1d--15).

So: at parking speeds, with the driver turning the wheel far over, stop requesting until it comes back.
This only ever takes steering away while the driver is steering; it never adds any.
"""
from opendbc.car.honda.values import CAR
from opendbc.car.structs import car

from openpilot.common.constants import CV

SUPPORTED_CARS = (CAR.HONDA_ACCORD_11G,)

ENTER_ANGLE = 360.   # deg; the stop is at ~475-490
EXIT_ANGLE = 330.    # deg
ENTER_TORQUE = 3500.  # STEER_TORQUE_SENSOR units; the EPS gives up at ~4100
EXIT_TORQUE = 2500.
ENTER_SPEED = 10. * CV.MPH_TO_MS
EXIT_SPEED = 12. * CV.MPH_TO_MS
EXIT_TIME = 0.3      # s back inside the limits before steering resumes


class FullLockYield:
  def __init__(self, CP: car.CarParams, dt: float = 0.01):
    self.enabled = CP.carFingerprint in SUPPORTED_CARS
    self.dt = dt
    self.active = False
    self.clear_time = 0.

  def update(self, CS: car.CarState) -> bool:
    """True while openpilot should not be steering."""
    if not self.enabled:
      return False

    angle, torque = abs(CS.steeringAngleDeg), abs(CS.steeringTorque)
    if not self.active:
      if CS.vEgo < ENTER_SPEED and CS.steeringPressed and (angle > ENTER_ANGLE or torque > ENTER_TORQUE):
        self.active = True
        self.clear_time = 0.
    elif CS.vEgo > EXIT_SPEED:
      self.active = False
    else:
      clear = angle < EXIT_ANGLE and torque < EXIT_TORQUE
      self.clear_time = self.clear_time + self.dt if clear else 0.
      if self.clear_time >= EXIT_TIME:
        self.active = False
    return self.active
