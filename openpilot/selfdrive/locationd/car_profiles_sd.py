#!/usr/bin/env python3
"""Car profiles onto the SD card as soon as it's in, parked or driving (car_profiles.Profiles.sync_sd).

Always running and light: every CHECK_S it looks whether the card is mounted. With the card in, the cars go onto it
when it has no copy or an older one; after a reset (no cars on the comma), the card's copy comes back right away (the
next drive then puts the car's own calibration in). While driving, car_profilesd also copies after every save.
"""
import time

CHECK_S = 10.0


def main() -> None:
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.locationd.car_profiles import Profiles
  profiles = Profiles(Params())
  while True:
    try:
      if (did := profiles.sync_sd()) is not None:
        cloudlog.event("car_profiles: sd card", did=did)
    except Exception:
      cloudlog.exception("car_profiles: sd card sync failed")
    time.sleep(CHECK_S)


if __name__ == "__main__":
  main()
