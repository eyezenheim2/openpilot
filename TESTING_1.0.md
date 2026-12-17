# Testing comma's openpilot 1.0 (branch openpilot-1.0-test)

This branch is planted-steering-sliders plus everything comma added up to openpilot 1.0 (Dec 15, 2026).

## What's from 1.0

- **Autospeed, always on.** openpilot decides the speed: it stops at red lights, goes on green, slows for curves and follows traffic. Your set speed is only a maximum. The Experimental mode switch no longer turns this off.
- **Cruise speed-up from the planned speed.** It speeds up toward your set speed from the speed openpilot plans to be going, which is smoother.
- **Retuned personalities, with the fix for the personality flickering back.**
- **Always-on sleep detection.** Driver monitoring warns if you fall asleep, even when openpilot is off. After 15 sleep warnings in one drive, openpilot locks out until the comma restarts.
- **Full braking kept when the driver doesn't respond.**
- **Lane changes ignore a wheel you were already holding when you engaged.**
- **Fixes.** comma's modeld, location, GPS, connection and update fixes, and their comma four screen fixes where they didn't clash with yours.
- **Scarab,** comma's 1.0 model, is in the model list.

## What's kept from your branch on purpose

- **The comma's operating system is AGNOS 20.8**, the version comma's openpilot 1.0 asks for (e3ede2a5b). The comma updates AGNOS itself on the first boot after installing this branch: it takes a few minutes and reboots, so do it parked on Wi-Fi. The `UI` branch stays on 20.6.
- **Your driving screen.** Where comma's screen changes clashed with yours, yours were kept: the Tesla-style view, the rainbow path, the torque bar, the setup screens and the badges.
- **No new training at startup.** comma's 1.0 asks every device to redo the training. This branch doesn't.
- **The big model (chestnut) still works.** comma's 1.0 turns it off for everyone.

## Your own features to turn off (Settings → Developer)

Turn these off to drive on plain 1.0:

| Switch | Now |
|---|---|
| speed lock | on: turn off |
| stop-line assist | on: turn off |
| planted + steer hold | on: turn off |
| side camera blind spot | on (it only warns; leave it on or off) |
| yolo stop signs | already off |
| california stop | already off |
| SPLC (StarPilot Lane Centering) | already off |

On a fresh install all of these start off, so someone installing this branch drives on plain 1.0 until they turn one on. Still on from sunnypilot itself: MADS (steering that stays on with cruise off) and its steering-lag learning.

With **speed lock** and **stop-line assist** both off, your closing guard turns itself off and comma's own gas boost is used, the same as 1.0.

Also choose **Scarab** under Models, so you're driving on comma's 1.0 model. Chronos is selected now.

To go back, update the comma to planted-steering-sliders and turn your switches back on.
