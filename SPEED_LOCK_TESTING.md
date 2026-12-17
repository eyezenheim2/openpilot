# Speed Lock: a tester's guide

Branch: [`UI`](https://github.com/eyezenheim2/openpilot/tree/UI) · openpilot (sunnypilot) on a comma 3X or comma four,
Honda Accord · how it works inside: [SPEED_LOCK.md](SPEED_LOCK.md)

> Experimental. You are always the driver: keep your hands on the wheel and your foot ready for the brake.

Every "Real example" below comes from the comma 3X's own speed lock log: 236 entries from its drives on the evening of
Dec 16 and the morning of Dec 17 2026, 94 let-gos. That 3X has **speed lock time 2 s** and **rounds to 5** on, and
**yolo stop sign** off.

## What it is, in one line

Hold the gas for 3 seconds and let go: openpilot **locks the speed you let go at**, and keeps the driving model from
drifting below it, until you brake, press a cruise button, or the road really calls for slowing down.

## Before you drive

| Check | Where |
|---|---|
| **Speed lock** is on | 3X: Settings → Extras → Speed Lock · four: Settings → Developer · sunnylink: Cruise |
| **Experimental Mode** is on (works best there) | Settings → Toggles |
| openpilot longitudinal control | Your car needs it (the Accord has it) |
| Optional: **narration** on, to hear it | 3X: Settings → Extras |

The other speed lock settings (defaults are fine for testing): **speed lock time** 2/3/4/5 s (3), **rounds to 5**
(off), **border** (on), **after lights** (on), **off for people** (on, needs **yolo stop sign**).

## What you'll see and hear

| | comma 3X | comma four |
|---|---|---|
| Locked | Your speed turns **purple**, a **padlock** and **MAX 40** appear next to it | A **purple glow** around the screen |
| A car ahead is holding you under it | Same | The glow dims |
| Ended | Everything fades back to white | The glow fades out |
| Caption | **Speed lock 40 · Locked in**, then **Speed lock off · Brake** (the reason) | Same |
| Voice | "Speed lock 40." · "Speed lock off." | Same |

## The scenarios

### 1. Lock it on a city street

**Do:** engaged, at **25 mph or more**, press the gas to the speed you want, keep it there **3 seconds** (your
**speed lock time**), let go.

**Expect:** the set speed becomes the speed you let go at, to the nearest mph (or 5 mph with **rounds to 5**), and
"Speed lock 30" plays.

- If you haven't changed the set speed since engaging (it's still the **Initial Max Speed**, 65 on the 3X), the lock is
  your let-go speed **even when that's lower**.
- If you set a speed yourself (buttons or voice), it's only ever **raised**: let go under it and you lock the set speed.

**Real example:** Dec 17, 8:16 am. Let go at 31 mph with 65 set: locked **30** ("lowered from the initial set speed").
At 8:17, a hold let go at 38 mph **raised** it to 40 (rounds to 5).

### 2. Cruise with no car ahead

**Expect:** the speed stays within a couple of mph of the lock where the model would drift slower. Speeding up is
always gentle: at most 0.4 m/s² (about 1 mph a second), building up over 2 seconds.

**Real example:** Dec 17, 8:16 am, locked at 30: the model was held up for 26 of 32 seconds, speed 29–31 mph.

### 3. Follow a car

**Expect:** a slower car ahead slows you down; **the lock stays on**. You follow at your normal distance. When it
speeds up, you follow it back up gently (at most 0.3 m/s² while it's close), never past the lock.

**Real example:** in the logs a car was ahead for **about half** of all locked time. Plan on that: in traffic, the car
ahead sets the pace, not the lock.

### 4. The car ahead pulls away

**Expect:** once it's faster than you and its gap is growing (and it's at least 1.5 seconds ahead), you pick back up
toward the lock. Changed Dec 17: before, a car within 70–90 m held you back even as it drove off.

**Real example:** Dec 17, 8:18–8:21 am, lock 40: the car ahead pulled away about 70 times (half-second readings), and
openpilot kept speeding up every time.

### 5. Hold the gas again to raise it

**Do:** during a lock, hold the gas 3 seconds at a higher speed and let go.
**Expect:** the lock moves up ("Speed lock 45"). Never over **70 mph**: let go faster and it's 70.

### 6. Red light, then green

**Expect:** the model stops for the red as it always does ("Speed lock off · Slowing down"). If openpilot made the
whole stop by itself, the lock **comes back by itself** at **15 mph** after you pull away, and climbs back up like a
driver would (15 to 30 mph in about 5 seconds).

It does **not** come back if: you braked, pressed a cruise button or disengaged; the stop was over 2 minutes; you
turned (signal on, or the wheel past 30°); a person or bike was seen in the last 5 s; the model is slowing or planning
a stop; or the lock is more than 10 mph over the posted limit.

**Real example:** Dec 17, 8:17 am: stopped 15 s at a light, back on at 15.1 mph, lock 30. At 8:31: stopped 10 s, back on
at 15.0 mph, lock 40.

### 7. A curve, a turn or an exit

**Expect:** the lock ends ("Slowing down") when the car slows **10 mph under** the lock, or under 25 mph, with no car
close ahead. It doesn't come back on its own (only after a red light, scenario 6).

**Real example:** 17 locks in the logs ended this way.

### 8. A person or bike ahead

**Expect:** "Speed lock off · Person or bike ahead": the lock ends for good, like the brake. Needs **yolo stop sign**
on. At night it can miss people outside the headlights: it's an extra layer, not a guarantee.

## How it ends

| What ends it | Caption | Times in the logs |
|---|---|---|
| The brake | Speed lock off · **Brake** | 15 |
| A cruise button (or a set speed by voice) | Speed lock off · **Cruise button** | 11 |
| Disengaging | Speed lock off · **Disengaged** | 1 |
| The road slows you (scenario 7) | Speed lock off · **Slowing down** | 17 |
| A person or bike (scenario 8) | Speed lock off · **Person or bike ahead** | 0 (off on that 3X) |

The **set speed stays** where it was: only the lock ends.

## What it won't do (so you're not surprised)

- **It won't go over the posted limit by much.** If the lock is more than **10 mph over** a known limit, it stops helping
  the model, so the model's own speed wins, and it won't come back after a light. Real example: Dec 17, 8:32 am,
  lock 40 on a 25–30 mph street: the model drifted to 28–32 mph; the log says "not back on: over the speed limit
  (25–30 mph)" three times that morning. Want it to help there? Lock lower.
- **It never sets the speed from the posted limit.** The lock is always the speed you let go at (or your set speed).
- **It never overrides firm braking.** The model braking harder than about −1.0 m/s² (−0.7 on the freeway) is treated
  as braking for something real and goes through.
- **It won't lock if you were coasting.** If the car slows more than 1 mph while your foot is "on" the gas, it treats
  it as a foot resting on the pedal: no lock. Real example: 10 of the 94 let-gos.
- **No speeding up for 3 seconds** after a car cuts in close.
- **It never goes past the lock**: a faster car ahead is let go.

## Known issues (please report when you see them)

1. **Braking at a green light.** Dec 17, 8:31 am: 37 mph, lock 40, green light, a red **left-turn** arrow on the median.
   The model (Chronos) braked hard (−2.2 m/s², 37 → 30 mph) and the driver pressed the gas. Speed lock can't help
   here: it doesn't know the light's colour, and it never overrides firm braking. Same thing more gently at 8:16 am.
2. **"Speed lock 40" every gas press.** Each time you press and release the gas during a lock, it's announced again
   (5 times in a minute on Dec 17).

## Reporting a problem

1. Say **"mark that"** (or note the time). The black box saves 20 seconds around it and uploads it to Google Drive
   when you park on Wi-Fi.
2. Send the time, what you did, what you expected and what happened.
3. The speed lock log has every let-go, lock and end, with the reason:

   ```
   ssh comma@<comma ip>
   tail -30 /data/media/0/speed_lock/locks.jsonl
   ```

   Each line is one event: `let go` (and `result`: raised, lowered, held, not held and why), `end`, `hold done` (with
   how long the model was helped, `lifted_s`, and how long a car was ahead, `lead_s`), `back on`, `not back on`.

## A five-minute test drive

1. On a 30–40 mph street with no car ahead: lock at 30 (scenario 1). See purple + padlock, hear "Speed lock 30".
2. Hold the gas to 38 and let go: it says "Speed lock 40" (scenario 5).
3. Tap the brake: "Speed lock off · Brake", everything back to white.
4. Lock again and drive up to a red light; let openpilot stop and go: it says "Speed lock 40" again past 15 mph
   (scenario 6).
5. Behind a car that speeds away: you follow it back up to 40 (scenario 4).
