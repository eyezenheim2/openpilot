# Hold the gas to set the speed

Branch: [`gas-hold-steer-hold`](https://github.com/eyezenheim2/openpilot/tree/gas-hold-steer-hold) ·
openpilot (sunnypilot) on a comma four, Honda Accord

> Experimental. The driver is always in charge.

## The problem

In Experimental Mode the driving model is one of the limits on the speed, and it often holds back below the traffic,
even with the set speed well above it. Pressing the gas gets you up to speed, but the moment you let go the model
drifts back down to its own, slower speed.

## The idea

Hold the gas for a few seconds and let go: openpilot takes the speed you let go at as the set speed **and keeps it**,
even where the model would rather go slower.

## Using it

1. Engaged, at **30 mph or more** (city streets too), press the gas to the speed you want.
2. Keep it down for **3 seconds** (or the gas hold time you picked), then let go.
3. The set speed goes up to the speed you let go at (to the nearest mph, or 5 mph with *rounds to 5*), and the screen
   shows **Holding 65** while the hold is on. The narrator says it too.

Hold the gas again during a hold to raise it again.

- It only ever **raises** the set speed. Let go under it (you used the gas to get back up to it) and the set speed
  stays, with the hold at it.
- Never over **80 mph** (the most the driving model handles): let go faster and the set speed is 80.
- A foot **resting** on the pedal while the car slows doesn't count: no hold.

## During a hold

- openpilot keeps the held speed where the model would only drift slower.
- It **never goes over** the held speed: a faster car ahead is let go.
- A car ahead that slows you keeps the hold. When it speeds up again you follow it back up to the held speed,
  **gently** (no chasing, at your follow distance). Getting back up to the held speed is relaxed too.
- Everything that really slows the car still does: a car ahead (radar), the model braking firmly or planning a real
  slowdown (a curve, a turn, an exit), curve speed and stop-line assist.

## When it ends

The set speed stays where it was; only the hold ends. The screen shows **Hold off** with the reason.

- The **brake**, **disengaging**, any **cruise button**, or a set speed by voice
- The set speed changed by anything else (speed limit assist)
- A **real slowdown** with no car close ahead: 10 mph below the held speed, or under 30 mph (a stop, a turn, an exit,
  traffic the radar hasn't got). It never speeds back up after one.

## Settings

| On the comma (Settings → Developer) | In sunnylink (Cruise) | |
|---|---|---|
| **hold gas to set speed** | Hold Gas to Set Speed | On / off (off by default) |
| **gas hold time** | Gas Hold Time | 2, 3 (default), 4 or 5 s |
| **gas hold rounds to 5** | Gas Hold Rounds to 5 | Let go at 63 and it holds 65 |

It needs openpilot's own longitudinal control and works best in Experimental Mode.

## How it did

Dec 12 drive (about 47 minutes, city and freeway): 16 let-gos, 11 raised the set speed (33 to 66 mph), the rest held
at a set speed that was already higher. Held speeds stayed close:

| Hold | Within 2 mph of the held speed | Ended by |
|---|---|---|
| 45 mph | 100% | disengaged |
| 64 mph | 98% | holding the gas again |
| 66 mph | 88% | slowing to 56 mph (traffic) |

City holds (33-42 mph) ended on real slowdowns, the brake or a cruise button, as they should.

## The hold log

Every let go (held or not, and why), every hold's end and why, and per hold how long the model's holding back was
lifted and how firmly it braked where it wasn't, one JSON a line:

```
/data/media/0/gas_hold/holds.jsonl
```

Read it over SSH, e.g. `tail -20 /data/media/0/gas_hold/holds.jsonl`.

## Where it lives

- [openpilot/selfdrive/car/gas_hold.py](openpilot/selfdrive/car/gas_hold.py): the hold (card's side), the planner's
  side, the log and the screen's watcher; all the numbers are at the top of the file
- [openpilot/selfdrive/car/cruise.py](openpilot/selfdrive/car/cruise.py): raises the set speed
- [openpilot/selfdrive/controls/lib/longitudinal_planner.py](openpilot/selfdrive/controls/lib/longitudinal_planner.py):
  lifts the model's holding back
- [openpilot/selfdrive/ui/mici/onroad/drive_narrator.py](openpilot/selfdrive/ui/mici/onroad/drive_narrator.py):
  "Holding 65" and "Hold off" on screen and in the narrator's voice
- Tests: [openpilot/selfdrive/car/tests/test_gas_hold.py](openpilot/selfdrive/car/tests/test_gas_hold.py)
