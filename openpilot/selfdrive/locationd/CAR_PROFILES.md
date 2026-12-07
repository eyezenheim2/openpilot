# Car profiles: one comma, up to 3 cars

Move your comma between cars and each car keeps **its own calibration and learned steering**. No setup: the cars are
added automatically when you drive them.

## Why

The comma sits at a slightly different angle in every car's mount, so a calibration learned in one car is wrong in
another. Stock openpilot keeps only one calibration, so each time you move the comma it relearns by driving, and the
learned steering values (steer ratio, torque, steering delay) are thrown away whenever the car model changes.

## How it works

1. **At the start of every drive** openpilot identifies the car while fingerprinting: its **VIN** (most cars), or its
   **model** when the car doesn't give one.
2. **Same car as last time:** nothing changes.
3. **A different car the comma knows:** that car's own values come back, and openpilot restarts its driving processes
   once (a few seconds, while you're stopped and disengaged) so it starts from them. It's calibrated right away.
4. **A car it hasn't seen:** it starts fresh (it learns that car by driving) instead of using another car's calibration.
   The screen shows it once: **"new car — calibration reset. drive a few minutes, then it's remembered."** Drive
   until it's calibrated (straight roads, over 15 mph); from then on that car is remembered, nothing more to do.
5. **While you drive:** the car's values are saved every minute, and at the end of the drive.
6. **Up to 3 cars.** A 4th replaces the one you drove least recently.

What's kept per car (on the comma in `/data/car_profiles/`, plus copies that survive a reset, below): the camera
calibration, the learned steer ratio / stiffness / angle offset, the learned torque
values and the steering delay.

The switch only happens while **stopped and disengaged**. If the comma starts while you're already moving (say it
rebooted mid-drive), it waits for the next drive.

## Auto restore calibration (toggle)

**Settings → Device → auto restore calibration**, or sunnylink's **Auto Restore Calibration**. With it on, when a drive
starts and the car you're in has **no finished calibration**, its own comes back **by itself**, no button:

1. its **saved car profile**, if that one finished calibrating, else
2. the newest finished calibration in **this car's drive logs**,

then openpilot restarts once (a few seconds, stopped and disengaged) and you're calibrated.

**Reset calibration still means relearn.** Pressing it (Settings, or "Hey comma, reset calibration") tells auto restore
to stay out of it: the car relearns by driving, and auto restore is back on duty once it has calibrated again.

Off (default): nothing restores by itself; **restore calibration** (Settings → Device, or "Hey comma, restore
calibration") does it by hand, the same way: the car you're in, its saved calibration first, else its drive logs.

## After a reset (reflash, reinstall)

A reset erases `/data`, so the cars are also kept **off it**, updated every time a car's values are saved:

| Copy | Survives a reset | You do |
|---|---|---|
| **SD card**: `car_profiles.bin` on the card | Yes: a reset doesn't touch the card | Nothing: copied **as soon as the card is in** (checked every 10 s, parked or driving) and after every save |
| **sunnylink backup**: the `CarProfiles` setting | Yes: it's in your sunnylink backup | Make a backup in sunnylink now and then; after a reset, **restore** it |

After the reset, with the card in, the cars come back from it **within about 10 seconds**, parked; otherwise the
**first drive** puts them back from the sunnylink-restored setting. Then the car you're in gets its own calibration (a few-second restart, stopped
and disengaged) and you're calibrated right away.

Check the copies:

```
ls -l /mnt/external_realdata/car_profiles.bin; wc -c /data/params/d/CarProfiles
```

## See your cars

```
cd /data/openpilot && python3 -m openpilot.selfdrive.locationd.car_profiles list
```

```
* Honda Accord 11G …000001                 last driven Dec 7 12:40 PM   saved: CalibrationParams, LiveDelay, ...
  Honda Civic 2022 …000002                 last driven Dec 5 6:10 PM    saved: CalibrationParams, ...
```

`*` is the car the comma is set up for now. Saved under `/data/car_profiles/`.

## Notes

- Two cars of the **same model that don't report a VIN** share one profile.
- **Reset calibration** resets only the car you're in; your other cars keep theirs.
- At home (no car) none of this runs.
