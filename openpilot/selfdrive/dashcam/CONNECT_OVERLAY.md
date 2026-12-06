# Overlay on comma connect: start to finish

This makes comma connect play your drives with openpilot's overlay drawn on the video. The overlay shows your speed,
the set speed, openpilot's planned path, alerts, the Experimental mode mark and the driver-monitoring icon. The video
stays the same size as comma's (526×330), with no side panel.

It works on the comma itself. Before each minute of road video (`qcamera.ts`) is uploaded, the comma redraws it with
the overlay, and comma's uploader waits for that. Nothing changes on comma's servers, so comma connect plays it like
any other drive.

## Why: it saves bandwidth

Since the overlay went away, many people upload HD video (fcamera) just to render the overlay in replay. That's the
expensive way to do it. This draws the overlay on the small qcamera video instead, so there's no HD upload.

What it costs, measured on a test drive:

| | Per minute | Per hour of driving |
|---|---|---|
| Plain qcamera | about 2.3 MB | about 138 MB |
| qcamera with the overlay | about 2.5 MB | about 151 MB |
| **Extra for the overlay** | **about 0.2 MB** | **about 13 MB (roughly 10%)** |

What the HD way costs: openpilot records the road camera at 5 to 10 Mbps depending on the device
(`system/loggerd/loggerd.h`), so **five minutes of HD is about 190 to 375 MB**.

One five-minute HD upload costs as much as **15 to 30 hours** of the extra overlay data. If all you want is to see what
openpilot was doing, the overlay on qcamera is much cheaper for comma's servers and for your own data plan. HD is
still there when you need the full resolution.

*The overlay sizes come from one minute of driving, so a busier drive can change them a little.*

---

## 1. Install the fork

**New install:** on the comma's setup screen, choose **Custom Software** and enter:

```
installer.comma.ai/eyezenheim2/planted_steering2
```

**Already running openpilot or sunnypilot:** SSH in (see step 2) and switch branches:

```
cd /data && rm -rf openpilot && git clone -b planted_steering2 --depth 1 https://github.com/eyezenheim2/openpilot openpilot && sudo reboot
```

The first boot takes a few minutes because it builds.

## 2. Turn on SSH

1. On the comma, go to **Settings → Developer**, turn on **Enable SSH**, and add your **GitHub username** under SSH
   Keys. The comma uses the SSH keys on your GitHub account.
2. From your computer, connect on the same Wi‑Fi. The comma's IP is under **Settings → Network → Advanced**:

   ```
   ssh comma@<comma-ip>
   ```

## 3. Install the video encoder (once)

The overlay needs PyAV with the x264 encoder. openpilot's Python doesn't include it, so install it into `/data`,
where it survives updates:

```
python -m pip install --target /data/dashcam/pylib av
```

## 4. Make sure the setting is on

The setting is **on by default**. You'll find it in sunnylink under **Developer → Blind-Spot Camera → Overlay on comma
connect** (`ConnectOverlay`).

## 5. Reboot and check everything

Reboot the comma once (from Settings, or `sudo reboot`). Then SSH in and run:

```
cd /data/openpilot && git log -1 --oneline
ps aux | grep -v grep | grep connect_overlay
cat /data/params/d/ConnectOverlay; echo
python3 -c "from openpilot.selfdrive.dashcam import small; print(small.have_encoder())"
```

What you should see:

| Check | Good result |
|---|---|
| `git log` | a recent commit on `planted_steering2`, including *"comma connect plays the overlay"* or later |
| `ps aux` | a line with `connect_overlay` (the process is running) |
| `ConnectOverlay` | `1` |
| `have_encoder()` | `True` |

## 6. Drive

Drive as normal. The overlay is drawn in the background at low priority, oldest minute first, while you drive too.
It pauses while the comma is above 80 °C.

## 7. Watch it on comma connect

After the minutes upload (on Wi‑Fi, or on a hotspot or SIM), open the drive on **connect.comma.ai**.

> **"Unable to load video" right after a drive is normal.** comma connect needs a few minutes to process newly
> uploaded video. Reload in a few minutes.

## 8. Confirm a drive was drawn (optional)

This lists your last six minutes of video. For each one it shows whether the overlay was drawn and whether it
uploaded:

```
python3 - <<'E'
import os
r='/data/media/0/realdata'
for d in sorted(os.listdir(r), key=lambda d: os.path.getmtime(os.path.join(r,d)))[-6:]:
  q=os.path.join(r,d,'qcamera.ts')
  def x(a):
    try: return os.getxattr(q,a)
    except OSError: return None
  print(d, sorted(os.listdir(os.path.join(r,d))), 'overlay', x('user.overlay'), 'uploaded', x('user.upload'))
E
```

- `overlay b'1'`: drawn. A `qcamera_plain.ts` next to it is the original, kept on the comma.
- `overlay b'0'`: it gave up on that minute (no qlog, no encoder, or a damaged video), so the plain one was sent.
- `overlay None, uploaded b'1'`: recorded before the overlay was installed, or it uploaded plain.

---

## Troubleshooting

| What you see | Why, and what to do |
|---|---|
| No overlay on any drive | The comma probably hasn't updated yet. Check `git log -1 --oneline`. To update: **Settings → Software → Check for update**, then **Reboot and Update** with the car off and on Wi‑Fi. |
| Old drives have no overlay | Expected. Only drives recorded after the update get it. Minutes that were already uploaded aren't redone. |
| "Unable to load video" | comma connect is still processing. Wait a few minutes and reload. If older drives also won't load, it's comma connect, not the overlay. |
| `have_encoder()` prints `False` | Run the install in step 3 again, then reboot. |
| Later minutes of a long drive are plain | Each minute waits at most **an hour** for its overlay. If drawing falls behind (a long drive, or a hot comma), comma connect gets the plain video for those minutes. |
| Videos reach comma connect later than before | Expected. Each minute is uploaded only after its overlay is drawn. |

## Turning it off

Turn off **Overlay on comma connect** in sunnylink. comma's uploader then sends the plain videos right away, as stock
openpilot does.

## Where it lives in the code

- `selfdrive/dashcam/connect_overlay.py`: the `connect_overlayd` process that redraws each minute
- `selfdrive/dashcam/qcam_overlay.py`: `render_connect()`, the drawing and encoding
- `system/loggerd/uploader.py`: holds each `qcamera.ts` until it's drawn
- `selfdrive/dashcam/README.md`: more detail
