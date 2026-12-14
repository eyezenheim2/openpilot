# Recorders

Branch: [`speed-lock-steer-hold-part2`](https://github.com/eyezenheim2/openpilot/tree/speed-lock-steer-hold-part2) ·
openpilot (sunnypilot) on a comma four, Honda Accord

Everything the comma records for this fork, where it keeps it and how to read it. All of it stays on the comma (nothing
is uploaded, except the black box clips, which ride in the drive logs to comma connect, and sentry pictures to comma
connect if you turn that on). To copy a file off: SSH in, or the
dashcam's USB share.

## Black box (for troubleshooting)

| Recorder | What it saves | On the comma |
|---|---|---|
| **Black box** | A clip from 10 s before to 10 s after every takeover (gas, brake, wheel, disengage), "Hey comma, mark that", hard braking, Speed Lock on/off, stops and alerts: the car, the model's plan, what was sent, your features, the car ahead, GPS. Also goes up to comma connect inside the drive logs. Icon: the box at the top right. See [BLACKBOX.md](BLACKBOX.md). | `/data/media/0/blackbox/YYYY-MM-DD.jsonl` |

## Driving data (for tuning)

| Recorder | What it saves | On the comma |
|---|---|---|
| **Steering recorder** | Every let go of the wheel in a bend, 50 times a second: the wheel, the model's angle, openpilot's target and torque, your torque, and what the wheel did after (stayed, sprang back, swung past center). One file a day. | `/data/media/0/steer_rec/YYYY-MM-DD.jsonl` |
| **Stop recorder** | Every clean stop openpilot makes by itself (lights, lines, stop signs; no pedals, no car ahead): the coast, the braking, the model's stop point. Used to compare how each model stops (no model copies another's stops any more). The newest 500. | `/data/stop_ref/stops.jsonl` |
| **Speed lock log** | Every let go of the gas (locked or not, and why), every lock and why it ended, how long the model's holding back was lifted. | `/data/media/0/speed_lock/locks.jsonl` |
| **Pothole recorder** | Sharp jolts the comma feels while driving, with GPS position, heading and speed. A spot that jolts on several drives is a pothole. Setting: **Record potholes**. | `/data/media/0/potholes/jolts.jsonl` |

Summaries over SSH (`cd /data/openpilot` first):

```
python3 -m openpilot.selfdrive.controls.lib.steer_recorder        # the let-gos saved
python3 -m openpilot.selfdrive.controls.lib.steer_recorder 12     # event 12 in detail
python3 -m openpilot.selfdrive.controls.lib.stop_recorder         # the stops saved, by model
python3 -m openpilot.selfdrive.controls.lib.stop_recorder 12      # stop 12 in detail
```

## Video and sound

| Recorder | What it saves | On the comma |
|---|---|---|
| **Dashcam** | The drive videos. | `/data/media/0/dashcam` (or the memory card: `/data/media/0/dashcam_card`) |
| **Sentry** | Parked at home with sentry on: one low-res video a minute of all three cameras side by side (AVI, plays in VLC), with the sound. Setting: **Sentry**; **Sentry to comma connect** also shows it on connect. | `/data/media/0/sentry/` |
| **Selfie** | The inside camera with sound, while the selfie view's record button is on. | `/data/media/0/selfie/` |
| **Voice memos** | Notes you record by voice. | `/data/voice/memos/` |

## Test tool

| Recorder | What it saves | On the comma |
|---|---|---|
| **Tap recorder** | Knock on the comma and see what the knock detector sees (how hard, how long, whether it counts as a double knock). You start it yourself. | `/data/media/0/knock_rec/knock_<time>.csv` |
| **Scroll wheel recorder** | Finds which CAN message the steering wheel's left scroll wheel sends (for a future toggle): car on, parked, roll it up, down and press it in turns; it lists the bytes that changed in those bursts. You start it yourself. | `/data/media/0/scroll_rec/scroll_<time>.jsonl` |

```
python3 -m openpilot.selfdrive.locationd.knock_rec              # record until Ctrl+C
python3 -m openpilot.selfdrive.locationd.knock_rec FILE.csv     # play a recording back
python3 -m openpilot.selfdrive.car.scroll_rec                   # record until Ctrl+C, then list the candidates
python3 -m openpilot.selfdrive.car.scroll_rec FILE.jsonl        # list them again from a recording
```

## Where they live

- [blackbox.py](openpilot/selfdrive/blackbox/blackbox.py) · [BLACKBOX.md](BLACKBOX.md)
- [steer_recorder.py](openpilot/selfdrive/controls/lib/steer_recorder.py) · [STEER_HOLD.md](STEER_HOLD.md)
- [stop_recorder.py](openpilot/selfdrive/controls/lib/stop_recorder.py)
- [speed_lock.py](openpilot/selfdrive/car/speed_lock.py) · [SPEED_LOCK.md](SPEED_LOCK.md)
- [jolts.py](openpilot/selfdrive/potholes/jolts.py) · [SHARING.md](openpilot/selfdrive/potholes/SHARING.md)
- [dashcam.py](openpilot/selfdrive/dashcam/dashcam.py) · [sentry_rec.py](openpilot/selfdrive/dashcam/sentry_rec.py) ·
  [selfie_rec.py](openpilot/selfdrive/dashcam/selfie_rec.py) · [DASHCAM.md](openpilot/selfdrive/dashcam/DASHCAM.md)
- [memo.py](openpilot/selfdrive/voice/memo.py)
- [knock_rec.py](openpilot/selfdrive/locationd/knock_rec.py)
