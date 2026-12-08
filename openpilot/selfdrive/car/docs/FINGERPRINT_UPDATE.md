# Fingerprint update

Automatic, no setting. A dealer software update or a replaced module can give the car firmware openpilot's
tables don't have; the car then doesn't fingerprint and openpilot drops to dashcam mode. With this, a car the
comma has recognized before (same VIN) learns its new firmware at the drive's start instead
(`selfdrive/car/fingerprint_update.py`).

1. Unrecognized, but the VIN is a car the comma knows (`KnownCarPlatforms`, else the last drive's CarParams).
2. The firmware the car reported is added to that model's tables: only the modules that model has, only versions it
   doesn't have yet.
3. The car has to match that model, and only that model. Otherwise nothing is kept.
4. The learned firmware is saved (`LearnedFingerprints`, backed up by sunnylink) and loaded at every start, so the
   next drive is recognized straight away.

A module that didn't answer at startup gets asked again, each time with a longer wait (0.3, 0.6, 1.0, 1.5 s,
1 s apart, 20 s at most). An unreadable VIN is asked again too (0.5, then 1 s), when the comma knows any car.
A car it never recognized, no readable VIN, or a car picked by hand in sunnypilot's car selection: plain dashcam
mode, it never guesses.

## On the screen

The popup (mici `BigDialog`, closes by itself; the onroad view keeps running under it so the narrator can speak):

| | |
|---|---|
| ![updating](popup_1_updating.png) | First ask: a chime ("Updating fingerprint." once the clips are made) |
| ![asking again](popup_2_asking_again.png) | A module didn't answer: asking the car again |
| ![car recognized](popup_3_car_recognized.png) | Recognized: a chime ("Car recognized."), up 4 s |
| ![narrator caption](caption_car_recognized.png) | The narrator's caption after the popup closes |
| ![dashcam mode](popup_4_dashcam_mode.png) | Couldn't match: stays in dashcam mode, tries again next start (no chime) |

## Demo (to film it)

One shot, nothing saved. By voice while onroad: **"Hey comma, fingerprint demo"** (with "asking the car again"),
**"Hey comma, quick fingerprint demo"** (straight through) or **"Hey comma, fingerprint demo off"**. Or over SSH.
Then turn the car off and on again within 10 minutes (the update runs at the drive's start):

    echo -n "retry@$(date +%s)" > /data/params/d/FingerprintUpdateDemo   # with "asking the car again"
    echo -n "1@$(date +%s)" > /data/params/d/FingerprintUpdateDemo       # straight through

It's off for every other restart: it runs once, and an armed demo older than 10 minutes is cleared unused (the comma
loses power with the car, so a restart of the car is a reboot of the comma too).

At that start the comma acts as if the car's front camera had firmware openpilot has never seen. The real update
runs: popups, chimes, the narrator, and with `retry` the camera's first answer is dropped so it really asks the car
again. The car is recognized and drives as usual; the tables go back as they were and nothing is learned. The
switch clears itself as soon as it's read, so the start after that is a normal one.

## Voice

The two lines play the narrator's chime until their clips exist. To make them (once, while the comma is online):

    cd /data/openpilot && python3 -m openpilot.selfdrive.voice.make_clips
