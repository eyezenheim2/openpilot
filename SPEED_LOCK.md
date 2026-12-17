# Speed Lock: hold the gas to set the speed

Branch: [`speed-lock-steer-hold`](https://github.com/eyezenheim2/openpilot/tree/speed-lock-steer-hold) ·
openpilot (sunnypilot) on a comma four, Honda Accord

> Experimental. The driver is always in charge.

Testing it? Start with the tester's guide: [SPEED_LOCK_TESTING.md](SPEED_LOCK_TESTING.md).

## Why Speed Lock

Different driving models behave differently, so your mileage may vary. Some are very good, but some slow down on an
open highway for no reason at all: no car ahead, no curve, the set speed well above. In Experimental Mode the model is
one of the limits on the speed, so pressing the gas gets you back up, but the moment you let go it drifts right back
down.

## The idea

Hold the gas for a few seconds and let go: openpilot takes the speed you let go at as the set speed **and keeps it**,
even where the model would rather go slower.

## Using it

1. Engaged, at **25 mph or more** (city streets too), press the gas to the speed you want.
2. Keep it down for **3 seconds** (or the speed lock time you picked), then let go.
3. The set speed goes up to the speed you let go at (to the nearest mph, or 5 mph with *rounds to 5*), and the screen
   shows **Speed lock 65** while it's on. The narrator says it too.

Hold the gas again during a speed lock to raise it again.

In the normal driving view the screen's edge glows **purple** while a speed lock is on (*speed lock border*):

- **Purple:** locked, keeping your speed.
- **Dimmer purple:** a car close ahead is holding you under the locked speed. You'll follow it back up.
- **Fades out:** the speed lock ended.

It shows only while engaged, and hides while openpilot shows an alert.

The dashcam videos show it too, as two rings: while a speed lock is on the video's frame gets a purple ring outside
and keeps openpilot's state colour inside (green engaged, grey while you override, blue disengaged), both in comma
connect's qcamera video and in the Drive video that goes to Google Drive. The narrator writes the border's state into the drive's log once a
second, and the videos read it from there. Drives recorded before this update have no purple frame. With the setting
off, the videos stay green.

- From the set speed openpilot engaged with (the Initial Max Speed, 65 on the 3X), it takes the speed you let go at,
  even lower (Dec 17 2026: let go at 31 with 65 set, it locks 30). A set speed you changed yourself (buttons, voice) is
  only ever **raised**: let go under it and the set speed stays, locked at it.
- Never over **70 mph** (Dec 14 2026, was 80): let go faster and the set speed is 70.
- Your pickup (Dec 14 2026): when Speed Lock comes back on after a red light (at 15 mph), it climbs to the locked
  speed like you do: 15 to 30 mph in about 5 seconds, easing off over the last 5 mph. It's a table tuned by hand
  (PICKUP_MPH / PICKUP_A in speed_lock.py). A car near ahead, firm braking or a planned stop still win.
- Safety (Dec 14 2026):
  - At freeway speed the model's braking counts as firm sooner, so Speed Lock overrides it less.
  - The model slowing steadily for 2 seconds or more at 40 mph and up goes through (stopped traffic far ahead).
  - A car cutting in close: no speeding up for 3 seconds.
  - Held more than 10 mph over a known speed limit: Speed Lock stops overriding the model's slowing.
  - Closing guard (always on, lock or not, 40 mph and up): if the gap to the car ahead shrinks faster than its
    reported speed says, the car brakes from how fast the gap really shrinks. Dec 14 2026 night: it braked at 80-90 m
    behind cars only a few mph slower (the camera's distance jumping), so now it doesn't brake at all 3 s or more back,
    only eases off at ~2 s, and brakes firmly only close in; it judges the gap over 3.5 s instead of 2.5.
- A foot **resting** on the pedal while the car slows doesn't count: no speed lock.

## While it's locked

- openpilot keeps the held speed where the model would only drift slower.
- On the freeway (Dec 14 2026 night): the model cruising 10 mph under the lock (53 mph under a 65 lock) is drifting
  slower, not a real slowdown, so it's picked back up to 65. A real slowdown is now judged from the speed you're at, not
  the locked speed. A car well ahead (not close) that's pulling away no longer holds you back either: the gap has to grow
  2 m over 3 s. A car keeping pace, or getting closer, still counts.
- It **never goes over** the held speed: a faster car ahead is let go.
- A car ahead that slows you keeps the speed lock. When it speeds up again you follow it back up to the held speed,
  **gently** (no chasing, at your follow distance).
- All speeding up while locked is **gentle**, the model's own too: at most 0.3 m/s² (0.25 m/s² with a car close
  ahead), about 22 seconds from 50 to 65 mph. It **builds up gradually** (0 to 0.3 m/s² over about 2 seconds),
  never in one step: as smooth as the smoothest pickup of the Dec 13 drive (6:51:35, behind a car: 0 to 0.36 in
  about 2.4 s, and the car followed it exactly).
- Why, from the Dec 13 drive (6:38:04, 47 to 51 mph): a car ahead moved over and the old cap (0.8 m/s²) was asked
  for at once, from a light brake to 0.8 in 0.3 s. The Accord overshot to **1.58 m/s²**, about double what was
  asked, and the driver took over. The same at 6:51:52 on the highway (59 to 68 mph): 0.8 asked at once, 1.28
  actual. The one city pickup with a lock on (6:34:49, 23 to 27 mph) asked for 0.61 and
  got 0.68.
- Everything that really slows the car still does: a car ahead (radar), the model braking firmly or planning a real
  slowdown (a curve, a turn, an exit), curve speed and stop-line assist.
- **Red lights:** once the model plans a full stop anywhere ahead (a red light, a stop line), nothing is held back:
  its early, gentle slowing goes straight through, so the stop starts early and soft instead of late and firm.

## When it ends

The set speed stays where it was; only the speed lock ends. The screen shows **Speed lock off** with the reason.

- The **brake**, **disengaging**, any **cruise button**, or a set speed by voice
- The set speed changed by anything else (speed limit assist)
- A **real slowdown** with no car close ahead: 10 mph below the held speed, or under 25 mph (a stop, a turn, an exit,
  traffic the radar hasn't got). It doesn't speed back up after one, except after a red light (below).
- A **person, bicycle or motorcycle ahead** near the road, seen by the comma's camera: **Speed lock off · Person or bike
  ahead**. This one is for good, like the brake. It uses the same small YOLO detector that confirms stop signs (needs
  **yolo stop sign** on), on the narrow and wide road cameras about twice a second, and counts a sighting seen twice
  within 3 s, in the middle of the picture and close enough (roughly the road ahead within ~45 m). At night it misses
  people outside the headlights: an extra layer, not a guarantee. openpilot's own braking is unchanged.

## Back on after a red light

A speed lock a red light ended comes back by itself (**Speed lock 45** again) once you're going, only when **all** of
these are true:

| Rule | Why |
|---|---|
| openpilot made the stop by itself | The brake, a cruise button or disengaging end it for good |
| The car stood still, and no stop was over 2 minutes | A long stop is a different situation |
| No turn signal and the wheel never past 30° since it ended | A turn onto another, maybe slower, street |
| Back to 15 mph or more, within 60 s of moving off | Past the intersection |
| No car close ahead, and the model isn't slowing or planning a stop | Nothing in the way |
| No person or bike seen for 5 s | Pedestrians and cyclists at the crossing |
| The held speed isn't more than 10 mph over the speed limit (when the map knows it) | Never far past the limit |

It doesn't decide when to go on green: openpilot (or you) starts moving, exactly as before. Once back on, it speeds up
as gently as any speed lock (at most 0.3 m/s², building up). Until you're back over the usual line (10 mph under the
held speed, or 25 mph), slowing under 10 mph ends it again (the next light), and it can come back after that one too.
The speed lock log has a **back on** line for each one (or **not back on** and why), and the black box saves a
**speed lock on** clip.

## Settings

| On the comma (Settings → Developer) | In sunnylink (Cruise) | |
|---|---|---|
| **speed lock** | Speed Lock | On / off (off by default) |
| **speed lock time** | Speed Lock Time | 2, 3 (default), 4 or 5 s |
| **speed lock rounds to 5** | Speed Lock Rounds to 5 | Let go at 63 and it holds 65 |
| **speed lock border** | Speed Lock Border | The purple border in the normal driving view (on by default) |
| **speed lock after lights** | Speed Lock After Red Lights | Back on after a red light (on by default) |
| **speed lock off for people** | Speed Lock Off For People And Bikes | A person or bike ahead ends it (on by default; needs yolo stop sign) |

It needs openpilot's own longitudinal control and works best in Experimental Mode.

## How it did

Dec 12 drive (about 47 minutes, city and freeway): 16 let-gos, 11 raised the set speed (33 to 66 mph), the rest held
at a set speed that was already higher. Locked speeds stayed close:

| Speed lock | Within 2 mph of the locked speed | Ended by |
|---|---|---|
| 45 mph | 100% | disengaged |
| 64 mph | 98% | holding the gas again |
| 66 mph | 88% | slowing to 56 mph (traffic) |

City speed locks (33-42 mph) ended on real slowdowns, the brake or a cruise button, as they should.

## The speed lock log

Every let go (locked or not, and why), every speed lock's end and why, and per lock how long the model's holding back was
lifted and how firmly it braked where it wasn't, one JSON a line:

```
/data/media/0/speed_lock/locks.jsonl
```

Read it over SSH, e.g. `tail -20 /data/media/0/speed_lock/locks.jsonl`.

## Where it lives

- [openpilot/selfdrive/car/speed_lock.py](openpilot/selfdrive/car/speed_lock.py): the speed lock (card's side), the planner's
  side, the log and the screen's watcher; all the numbers are at the top of the file
- [openpilot/selfdrive/car/cruise.py](openpilot/selfdrive/car/cruise.py): raises the set speed
- [openpilot/selfdrive/controls/lib/longitudinal_planner.py](openpilot/selfdrive/controls/lib/longitudinal_planner.py):
  lifts the model's holding back
- [openpilot/selfdrive/ui/mici/onroad/drive_narrator.py](openpilot/selfdrive/ui/mici/onroad/drive_narrator.py):
  "Speed lock 65" and "Speed lock off" on screen and in the narrator's voice
- [openpilot/selfdrive/ui/mici/onroad/speed_lock_border.py](openpilot/selfdrive/ui/mici/onroad/speed_lock_border.py):
  the purple border in the normal driving view
- [openpilot/selfdrive/dashcam/qcam_overlay.py](openpilot/selfdrive/dashcam/qcam_overlay.py): the purple frame
  in the dashcam videos
- Tests: [openpilot/selfdrive/car/tests/test_speed_lock.py](openpilot/selfdrive/car/tests/test_speed_lock.py),
  [openpilot/selfdrive/ui/tests/test_speed_lock_border.py](openpilot/selfdrive/ui/tests/test_speed_lock_border.py)
