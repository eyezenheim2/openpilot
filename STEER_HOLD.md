# Steer Hold: help it round a tight bend, and the wheel stays

Branch: [`speed-lock-steer-hold`](https://github.com/eyezenheim2/openpilot/tree/speed-lock-steer-hold) ·
openpilot (sunnypilot) on a comma four, Honda Accord

> Experimental. The driver is always in charge.

## Why Steer Hold

On some cars openpilot's steering torque is limited. On a tight curve the model wants to turn more, but at full torque
openpilot can't get the wheel there, so you help it round. Then two things went wrong:

- **It pulled against you.** Once your push took the wheel past the model's angle, even by a little, openpilot steered
  back toward it. On a recorded drive it did that 60% of the time the driver was helping (in a replay of that drive).
- **It sprang back.** The moment you let go, that pull won and the wheel rebounded out of the turn.

## Using it

1. On a tight bend, **nudge the wheel further into the turn**. Even a quick nudge works.
2. While you push, openpilot **follows your wheel** instead of pulling back: your help and its torque add up.
3. **Let go.** The wheel stays where you left it, with openpilot's full torque holding it into the turn. As your hand
   eases off, it catches the wheel before it can spring back.

Push the wheel further in during a hold and the held angle moves in with you.

## Then the model takes over

- If the model asks for at least your turn, it has the wheel from there, with the extra torque until the wheel
  catches up.
- If not, your angle is held for a moment, about **1.5 s** in town and **0.75 s** at 55 mph, then it eases back to the
  model's steering over **1 s**. Never more than 8 s in all.

## Safety

- **Push out of the turn** and it lets go at once.
- A **light touch back** (the wheel turning against a resting hand, just over the "driver is steering" line) is
  ignored for the first second; a firm push, or any push back after that, ends it.
- **End of a turn:** when the model already wants much less turn and is straightening (more than 10° less than the
  wheel), the early catch and the ignored light touch are off, so it never holds the wheel in as the road straightens.
- **Never into a bend the other way:** when the model asks for a real bend the other way (the next bend of an S),
  there's no hold, and a hold in progress ends. It goes by the model's own request as well as the smoothed one (Dec 13,
  6:36:04: pulling away at 3 mph, the smoothed angle still lagged near center while the model already wanted the other
  way, and the wheel was held against it for half a second).
- **Only in a real bend:** the wheel at least 10° off center. A plain let go needs 0.3 s of helping; a 0.1 s nudge
  arms it only while the model wants about the wheel's turn.

## Settling after a nudge (Dec 14 2026)

A hand resting on the wheel flickers between pressing and not, and each flicker switched openpilot's target between
the driver's spot and the model's angle, so the wheel bounced. Now, from a press until 1.5 s after it:

- the target moves **toward your hand at once** (it never pulls against a push) but **away from it only gliding**;
- the model's own turning passes straight through;
- after a nudge the damping is **twice as strong**, fading back to normal over 1.5 s, so the wheel settles once.

Replay of the Dec 14 drives (471 nudges): the target switching back and forth 2+ times after a nudge in a bend went from
69% to 52%. The bounce itself can only be measured on the road.

## Its limit

It can't add torque the car doesn't have. When you let go, openpilot goes to full torque, and holding a wheel takes
less than turning it, so mid-bend that's usually enough. But:

- **Slow turn exits (10-15 mph):** if the wheel is already sliding back through your hand as you let go, full torque
  can't stop it. Here the model already wants less turn and the road is straightening, so the wheel comes back
  either way.
- **Highway curves:** at 65 mph a tight curve needs more torque than the car has, so the wheel slips back to what full
  torque can hold whatever the hold does; keep helping until the curve eases. Gentle highway curves (under 10° of
  wheel) never arm it.

## Turning it on

Steer Hold comes with Planted steering, in one toggle: **Planted Steering + Steer Hold**. It's for cars where
openpilot steers with PID control, like many Hondas.

- On the comma: Settings → Developer → **planted + steer hold**
- While driving: swipe down on the road view for **PLANTED + STEER HOLD - TAP TO TOGGLE**, then tap to switch it
  on or off
- In sunnylink: Developer → **Planted Steering + Steer Hold**

## How it did

| | Before | Steer Hold |
|---|---|---|
| openpilot pulling back while the driver helps (replay of the Dec 12 drive) | 60% of the time | 9% |
| Holds after a let go in a bend (same replay) | 72 | 79 |

On the road, with the first version of the hold (Dec 12 morning): 82% of let-gos in the middle of a bend stayed put
(27 of 33), 96% when the wheel was still as the driver let go.

On the road with this version (Dec 12 afternoon, 70 let-gos after helping, on hilly roads):

| | First version | This version |
|---|---|---|
| All let-gos, the wheel stayed | 67% | 73% |
| Middle of a bend | 82% | 86% |
| End of a turn | 25% | 59% |
| openpilot pushing against the driver while they help | 69% of the time | 33% |

By speed:

| Speed | Let-gos | Stayed |
|---|---|---|
| under 10 mph | 10 | 80% |
| 10-15 mph | 27 | 56% |
| 15-20 mph | 17 | 94% |
| 20-25 mph | 16 | 75% |

- Mid-bend it held even where openpilot was already at full torque while the driver helped: 17 of 19 stayed, moving
  0.2° on average. The misses moved 5-7°, the car's torque running out.
- Most springbacks (13 of 19) were slow turn exits with the wheel already sliding back at the let go, the driver
  steering out of the turn within 2.5 s.
- Road grade made no difference: on grades steeper than 7%, 16 of 18 let-gos stayed.
- The "turn exceeds limit" warning came up only when the driver wasn't helping: never after any of the 70 let-gos.

## The steering recorder

Every let go in a bend, at 50 Hz: the wheel, the model's angle, the target, openpilot's torque, the driver's torque,
and what the wheel did after. One JSON a line, one file a day:

```
/data/media/0/steer_rec/YYYY-MM-DD.jsonl
```

Summary over SSH: `cd /data/openpilot && python3 -m openpilot.selfdrive.controls.lib.steer_recorder`; add an event
number for its detail.

## Where it lives

- [openpilot/selfdrive/controls/lib/latcontrol_pid.py](openpilot/selfdrive/controls/lib/latcontrol_pid.py):
  `ReleaseHold`; all the numbers (`RELEASE_*`) are above it, with the drives they came from
- [openpilot/selfdrive/controls/lib/steer_recorder.py](openpilot/selfdrive/controls/lib/steer_recorder.py): the recorder
- Tests: [openpilot/selfdrive/controls/tests/test_release_hold.py](openpilot/selfdrive/controls/tests/test_release_hold.py),
  [test_steer_recorder.py](openpilot/selfdrive/controls/tests/test_steer_recorder.py)
