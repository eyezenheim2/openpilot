# YOLO stop signs (branch planted_steering2_yolo)

The comma's road cameras spot stop signs with YOLO (YOLOX-Nano, the pedestrian test's model; COCO class 11 is a stop
sign), so stop-line assist can make a full stop at stop signs on a car whose own Traffic Sign Recognition only reads
speed limits. Code: `stopsignd.py` (the detector) and `selfdrive/controls/lib/stop_line_assist.py` (the stop).

## Setup (once)

Over SSH on the comma:

```
cd /data/openpilot && git checkout planted_steering2_yolo && git pull
pip install onnxruntime
python -m openpilot.selfdrive.dashcam.stopsignd setup     # model -> /data/dashcam/yolox_nano.onnx
echo -n 1 > /data/params/d/YoloStopSign                    # or the switch, see below
sudo reboot
```

- The switch is **yolo stop signs**: on the comma in Settings → Developer, just below "california stop", and in
  SunnyLink on the Developer page as **YOLO Stop Signs**, below California Stop.
- onnxruntime is installed outside `/data`, so an AGNOS update can remove it. If stop signs stop being seen after an
  update, run `pip install onnxruntime` again.

## When it stops

- **It waits for you.** After a stop-sign stop the car stays stopped until you press the gas (or disengage). It never
  drives on by itself: not after a timer, not when a car pulls up ahead.
- **Small model only.** While the chestnut (Fairy Tale) is loading or running, stopsignd checks nothing.
- With the switch on, **only YOLO** counts: the car's own stop sign recognition is ignored, so the test is clean.
- YOLO never starts a stop by itself. It only confirms a rolling stop the driving model already plans. All of these
  have to be true while the sighting still counts:
  - the model plans to slow below ~2.6 m/s (about 6 mph) with the slow point 2–35 m ahead
  - you're doing about 7–27 mph (3–12 m/s)
  - no lead car before the stop
  - Experimental mode on and openpilot engaged
- A sign counts when it's at least 45% sure and big enough to be close (2.5% of the picture's height).
- After a stop-sign stop, the car has to drive 15 m before another can trigger.

## How the cameras are used

- The **narrow and wide road cameras take turns**: one frame per check, so it costs no more than one camera.
- **Whoever sees a sign first keeps looking**: that camera is checked again until the sign is confirmed, or until
  2.5 s pass, then the two go back to taking turns.
- Without a wide camera it checks the narrow one only.
- **A USB front camera takes over.** When an external front camera is plugged in and the blind-spot camera recorder is
  running, it alone is checked and the comma's narrow and wide cameras are skipped. Its frames come from the recorder
  (blindspotd, 5 a second, the camera set as front or the only one plugged in). Unplug it, or turn the recorder off,
  and within a second it goes back to the narrow and wide taking turns.

## Timing (changed after the first test drive)

The first drive stopped at one stop sign but not the next three. The status file showed `"ms": 449` (a check takes
~0.45 s, so ~2 checks a second, not the planned 4) and `"last_stop": null` (YOLO never confirmed a sign: that first
stop was the model's own). Fixes:

- Two sightings needed within **2.5 s** (was 1.2 s): at ~2 checks a second, one missed frame no longer drops the sign.
- A YOLO sighting counts for **6 s** (was 3 s): the narrow camera sees the sign well before the model starts slowing
  for it. The car's own sign recognition still uses 3 s.

## Checking it

During or right after a drive (the file is in memory, so it's gone after a reboot):

```
cat /dev/shm/stopsign_status.json
```

- `mode`: `checking narrow + wide` when running, `checking usb` with a USB front camera; `chestnut (big model): off`, `waiting for the road cameras`,
  `waiting for the usb front camera` or `no detector: …` (setup not done) otherwise
- `ms`: how long a check takes
- `last_stop`: the last confirmed stop sign (time, camera, score, box)
- `seen`: the last 10 sightings, confirmed or not (time, camera, score, box height in px, confirmed)
- `errors`, `last_error`: checks that failed since start, and why (should stay 0 / null)

If a sign was missed: nothing in `seen` means YOLO never saw it; one unconfirmed entry means it saw it only once; a
confirmed entry with no stop means the stop side (speed, lead car, model not slowing, timing) didn't line up.

Test on a recorded drive at home:

```
python -m openpilot.selfdrive.dashcam.stopsignd scan /data/media/0/realdata/<segment>/fcamera.hevc
```

## Second test drive (Dec 10)

Every check failed: the message to stop-line assist couldn't be built (a capnp error on the raw-bytes field), so
nothing was sent for the whole drive and the stops were all the model's own. Fixed; the status file now shows
`errors` so this can't hide again.

## Ideas for later

- **Red lights**: YOLO finds traffic lights (COCO class 9) but not their color. Reading red would need cropping each
  light and checking the lit part. The driving model already stops for red lights by itself.
- **A "why didn't it stop" check**: read a drive's log and say, for each sign YOLO saw, which condition blocked the stop.

## Stop signs without YOLO (switch: stop signs without yolo, `StopSignShape`)

With **yolo stop signs** on, this switch finds stop signs by their own look instead of YOLO (`stopsign_shape.py`):
a red octagon with a thin white rim and white letters across its middle, whose bottom is above the horizon (a sign
on a post is higher than the camera; tail lights, brake lights and red cars are lower). No onnxruntime and no model
download needed, and only numpy: a few ms a check on a PC. The narrow camera is checked at full size (1280 x 724 on
the comma four; YOLO got 640 x 362). A sign's letters need ~24 px, so a 30 in sign counts from ~34 m (36 in: ~41 m),
about when the model starts slowing for it; stop-line assist only confirms a stop the model plans within 35 m anyway. Everything after (2 sightings within 2.5 s,
the message, stop-line assist's full stop) is the same as with YOLO, and still only with the small model.

Not counted: do-not-enter signs (one white bar), red traffic lights (a red ring round one white middle), red cars and
billboards (red into their corners), a cross street's sign seen edge-on, a STOP below the horizon (on a truck).

It's tuned on drawn scenes only so far. Check it on your own drives before driving with it:

```
python -m openpilot.selfdrive.dashcam.stopsignd scan --shape /data/media/0/realdata/<segment>/fcamera.hevc
python -m openpilot.selfdrive.dashcam.stopsignd scan --compare /data/media/0/realdata/<segment>/fcamera.hevc
```

`--compare` runs YOLO (needs the model) and the look on every checked frame and prints where they disagree.

## Red lights (switch: yolo red lights, `YoloRedLight`)

The same YOLO pass also finds traffic lights (COCO class 9), on the **wide road camera only**: it keeps the light in
view right up to the line and at the stop (the narrow one loses a light hung overhead as you get close), but sees it
later, from about 30 m. YOLO doesn't know the colour, so the light's own lit pixels decide red / yellow / green.

- **Works hand in hand with the model.** It never starts a stop by itself. Only when the model is already slowing for
  the light (planned speed below ~10 mph within 60 m) but not planning a full stop, the slowdown becomes a full stop
  before the line, like a stop sign. When the model plans a full stop itself, stop-line assist handles it as before.
- **Never with a lead car.** With any lead car ahead, however far, it doesn't start a stop: the model follows the lead.
- **City streets only.** Never on a freeway: by the map's speed limit (50 mph or more) or road name, or without the
  map by speed (45 mph or more).
- **It waits for you**, also after the light turns green: press the gas to go.
- Only lights near the middle of the picture count, and the strongest lamp there (bigger, nearer the middle) decides red or green: a cross street's green seen from the side doesn't hide your red, and your green still beats a red arrow beside it. Tiny far red dots (single taillights) don't count.
- Small model only, like stop signs. Stop signs and red lights are separate switches; with both on, the wide camera
  takes turns with the narrow one (or the USB front camera).
- Status: `last_red` in /dev/shm/stopsign_status.json.
- Stop snapshots, for tuning the red light detector: at every stop with no car within 25 m (openpilot engaged or not),
  the top of the wide camera at 1280 px, 2 s in, then every 8 s (4 at most), and once as the car moves off. Kept on the
  comma in /data/media/0/yolo_lights/snaps (snaps.jsonl says when, speed, engaged, lead), the newest 600.
- Red lights don't use YOLO (it hardly ever found a red signal on the Dec 11 drives): `find_lamps` looks for the lit
  lamp itself, a small round bright red/amber/green blob in a dark housing, in our box.
- (Off now: amber vehicle lights were taken for red; full-size lamps read red fine.) Red or yellow (never green) in our box for 4 s counted as red: the wide camera sees red LEDs as orange, which reads
  yellow. Our box: 25-85% across, top half, no taller than 40% of the picture.
- Lights log: every wide-camera check that finds a traffic light goes to /data/media/0/yolo_lights/<date>.jsonl (kept on
  the comma, never uploaded), whether the red light switch is on or off, as long as stopsignd runs (YOLO stop signs on).

```
echo -n 1 > /data/params/d/YoloRedLight
```
