# Dashcam: folders and Google Drive

The dashcam records every camera a minute at a time, keeps the HD on the card, and uploads 5-minute low-res videos
to Google Drive while you drive, whenever the comma has internet (a phone hotspot too).

## On the card

On the USB card's top level (without a card: /data/media/0/dashcam on the comma):

```
HD/Front/2026-12-04_08-39-39_front.mp4              each minute in HD (the camera's own JPEGs, in an .mp4)
LowRes/Front/2026-12-04_08-39-39_front.mp4          the same minute small: 480x270, 15 fps, H.264
Upload/Front/2026-12-04_08-39-39_front_5minute.mp4  five LowRes minutes joined
qcamera/GH014301.MP4                                five minutes of the comma's own road camera, joined (on the comma only);
                                                    GoPro-style names that sort in filming order: GH + drive + part
```

The qcamera videos are openpilot's own small road-camera files (qcamera.ts, one per minute in /data/media/0/realdata),
five joined, with openpilot's data drawn on like op-replay-clipper's ui-alt (qcam_overlay.py): on the video the set
speed, the speed, the Experimental mark and the alert; a panel beside it with steering target / applied / delta /
actual and the wheel, hands on the wheel, the driver's gas and brake, openpilot's throttle and brake, and
acceleration; the time and segment along the top. That re-encodes the small video (about a minute of one CPU core per
5 minutes, low priority, waiting while the comma is above 80 °C). Only drives from when this was first turned on are sent, and none older than a week (a mark from a wrong clock). To remake a time range, pick it in the developer settings ("redo qcamera").

The qcamera videos are made and kept only on the comma, in /data/media/0/dashcam/qcamera (never on the card); the
oldest go first when it's under 10 GB free. The newest drive is made first, one video at a time while driving, so
older drives never hold up the one just made; at park, after the card is put away, as many as fit in five minutes,
the rest afterwards. openpilot starts a new route when it restarts (an update, a reboot); minutes less than 150 s
apart are joined across routes, so a restart mid-drive doesn't leave short videos. A video cut off partway (`.part`)
is deleted and made again.

Left, Right and Rear alike (a single camera counts as Front). Names are when each minute really started, even right
after a reboot, when the comma's clock can be weeks off until GPS or the internet sets it: until then the minute
being recorded is a hidden working file in its HD folder, named once the time is known.

An Upload video is five minutes in a row; a stop longer than 90 s, or the end of the drive, ends one early. When the
card is 90% full (the comma: 10 GB free), the oldest minutes are deleted first.

## Watching it on the comma

Parked (in park with the car on, or offroad), **tap the play button in the home screen's bottom bar** (or swipe right on the home screen): the last drive plays on the comma's
screen, GoPro style. From the driving screen, tap it to get home first.

- **tap the picture**: pause / play (at the end, play starts over)
- **drag the bar along the bottom**: anywhere in the drive. The whole drive is one bar, minute after minute (minutes
  less than 90 s apart are the same drive), with how far in / how long at its right
- **F L R B** at the top right (with more than one camera): front, left, right, back
- **the time at the top left**: when that moment was filmed
- **swipe down from the top**: close. Driving off closes it too.

It plays the HD minutes from the card (the comma's own storage without a card). The card is put away after a drive;
the player mounts it again and puts it away when it closes ("Card safe to pull" on the home screen), unless the
dashcam is recording to it. If the drive's last minutes are still being saved, it says so and waits for that first.
The screen stays on while it's open (10 minutes). player.py does the decoding in its own process (the JPEGs at 1/4 or
1/2 size, 20 pictures a second); `selfdrive/ui/mici/layouts/video_player.py` draws it.

## In Google Drive

Only the qcamera videos, nothing else (the Front / Left / Right 5-minute videos stay on the card):

```
Comma-Dashcam/qcamera/GH014301.MP4
```

Each goes up as soon as it's made while the comma is online; made offline, it goes up once the internet is back.
Google Drive plays them in the browser. About 2 MB a minute per camera at most: ~240 MB an hour with two cameras,
~350 MB with three; a free 15 GB Drive holds about 40 hours.

## How

| File | Job |
|---|---|
| `selfdrive/dashcam/blindspotd.py` | records each camera's minutes into HD/<Camera>/ |
| `selfdrive/dashcam/dashcam.py` | the folders: names the minutes, HD .mp4, LowRes, Upload videos, uploads, deletes the oldest |
| `selfdrive/dashcam/smalld.py` | runs dashcam.py every 15 s, onroad and off; works out the time (GPS, internet) |
| `selfdrive/dashcam/small.py` | the low-res encoding |
| `selfdrive/dashcam/player.py` | plays the last drive on the comma's screen (swipe right on the home screen) |

At park, `python -m openpilot.selfdrive.dashcam.dashcam finish <folder> [--unmount]` does the drive's last
minutes, uploads them if online, and puts the card away. Made at low priority on one core; no new LowRes while the
comma is above 80 °C.

## Settings

| Setting | What it does | Default |
|---|---|---|
| **google drive** (`BlindspotSmall`) | makes the LowRes and Upload videos, uploads the Upload ones | on |
| **BlindspotCam** | the camera feature itself; nothing records without it | off |
| **dashcam mic** (`BlindspotMic`) | a separate USB mic's sound on the front camera's videos | on |

## The mic

Plug a USB mic (a USB-C lav mic is fine) into the hub. While the dashcam records, it records the mic's sound (16 kHz
mono) and adds it to the front camera's videos as an AAC track: HD, LowRes, and so the Upload videos in Google Drive.
The picture isn't re-encoded; the sound costs about 1% of one core and ~0.25 MB a minute. A camera's own mic is never
used: taking a webcam's sound made its video drop. While a drive is being recorded the sound sits in a hidden
HD/Front/.mic_... file, deleted once its minutes are made. audio.py. In California, recording a conversation
generally needs everyone's consent: tell passengers, or turn the setting off.

## Setting it up (someone new to this fork)

Nothing of anyone else's (Google sign-in, Drive) is in the fork: your videos go to **your own** Google Drive.

1. **Cameras on.** Turn on the USB camera setting (`BlindspotCam`) and tell the cameras apart once, as in
   README.md, "Two or three cameras".
2. **rclone and your Google sign-in** in `/data/rclone/` (`rclone` and `rclone.conf`, remote named `gdrive`):
   README.md, "Upload to Google Drive".
3. **The video encoder (PyAV)**, which openpilot's Python doesn't have:
   ```
   python -m pip install --target /data/dashcam/pylib av
   ```
   In `/data`, so it survives comma updates but not a factory reset.
4. **Reboot.** In developer settings, "google drive" says **ready** when everything's set.

## Checking it (on the comma, ssh)

```
pgrep -af smalld                                                    # the worker is running
ls /data/media/0/dashcam_card/Upload/*/ 2>/dev/null | tail        # Upload videos made (card)
cat /data/media/0/dashcam_card/Upload/*/.uploaded 2>/dev/null     # and which went up
/data/rclone/rclone about gdrive: --config /data/rclone/rclone.conf # the right Google account
arecord -l                                                          # the USB mic is seen (a "USB Audio" card)
ls -la /data/media/0/dashcam_card/HD/Front/ | grep mic              # its sound being recorded (while driving)
grep -h "dashcam" /data/log/swaglog* 2>/dev/null | tail -15 | cut -c1-400
```

## Switching Google accounts

On the PC, in the rclone folder (PowerShell needs the `.\`): `.\rclone config reconnect gdrive:`, sign in with the
other email, then copy `%APPDATA%\rclone\rclone.conf` to `/data/rclone/rclone.conf` on the comma and `chmod 600` it.
