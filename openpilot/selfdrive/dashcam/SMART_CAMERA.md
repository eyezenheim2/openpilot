# Smart camera 📷 — your comma as a 3-camera camera at home

Unplug the comma from the car, power it from a charger or a power bank, and it becomes a camera station: the road
camera, the wide camera and the driver (selfie) camera, on screen and recorded, with sound. No car needed.

Part of the `planted_steering2` branch. **It never does anything in the car** (see [Safety](#safety)).

---

## The toggles

On the comma: **Settings → Device**, after *built-in mic*. In sunnylink: the **Toggles** page, under *Built-in Mic*.

| Toggle | What it does |
|---|---|
| **onroad at home** | Shows the normal driving screen at home, to try the screen and the voice assistant. Never records. |
| **smart camera mode** | The cameras full screen, with no overlays. Records with **sentry** on. |
| **smart camera** | Which camera smart camera mode starts on: **road**, **wide**, **driver** or **all**. |
| **selfie cam** | Starts straight on the driver camera, mirrored like a selfie. Records only with its record button. |
| **usb webcam** | The driver camera to a computer over the USB-C cable, as a webcam through OBS. See [USB webcam](#usb-webcam-the-driver-camera-on-your-computer). |
| **Sentry Mode** *(sunnylink only, Developer page)* | Recording on for smart camera mode, and the cabin's sound in the car. See [Sentry](#sentry-and-sound). |

Each one starts openpilot by itself within about a second of turning it on (no need to turn on *onroad at home* too),
and turning it off goes back to the home screen.

---

## Smart camera mode

### Switching cameras: just tap

Tap anywhere on the screen to go to the next camera:

**all → road → wide → selfie → all → …**

| View | On screen |
|---|---|
| **all** | The road camera on the left half, the wide camera top right, the driver camera bottom right, each labelled |
| **road** | The narrow road camera, full screen |
| **wide** | The wide road camera, full screen |
| **selfie** | The driver camera, full screen, mirrored |

The view you're on is remembered for next time. **Swipe** to get back to the home screen (a tap changes the camera).

### Recording

| View | Records | When |
|---|---|---|
| road | the road camera (plus its small qcamera copy) | automatically, with sentry on |
| wide | the wide camera | automatically, with sentry on |
| all | all three cameras | automatically, with sentry on |
| selfie | the driver camera, **with sound**, as one MP4 | only while its **record button** is on |

- Only the camera(s) **on the screen** are recorded. Changing camera starts a new recording (a ~2 s gap).
- A red **REC 1:23** in the top left shows while it records. No REC means nothing is being recorded.
- The road, wide and all recordings are saved like a drive (one-minute segments in `/data/media/0/realdata`) and
  upload with your usual settings (comma connect, Google Drive).

### The selfie record button

In the selfie view, a camera-app record button sits in the bottom right:

- **Tap it** to start: the red dot turns into a red square and REC counts up.
- **Tap it again** to stop.
- **Tap anywhere else** to change camera. That also stops the recording, so it never keeps recording a view you've left.

**Green box = you're in the shot.** In the selfie view, a green box sits on your face whenever the comma sees it (the
driver monitoring model, the same one that watches you while driving, runs in the selfie view only). No face in view:
*"no face"* at the top. It takes a few seconds to start after switching to selfie.

When it stops, the video and the sound are put together into **one MP4** in:

```
/data/media/0/selfie/selfie_2026-12-07_03-21-05.mp4
```

named for when it started. Copy it off with SSH/SFTP. If the MP4 can't be made right then (you turned the mode off
right after stopping), the sound is kept as a `.wav` and the MP4 is made the next time a home mode starts.

---

## USB webcam (the driver camera on your computer)

The comma's kernel can't be a true plug-in USB camera, but it can be a **USB network adapter** (the same thing its
ADB uses). So the driver camera streams to your computer over the cable, and **OBS** turns it into a webcam.

**On the comma:** Settings → Device → **usb webcam** on. The screen shows the driver camera with the face box and, at
the bottom, *USB webcam ready: http://192.168.47.1:8090/cam.h264* (green with a viewer count once something watches).

**Plug in:** a USB-C cable from the comma to the computer. Unplug the USB-C hub / mic first: the port is the
computer's now. The computer sees a new network adapter and gets an address (192.168.47.x) on its own. Your
internet isn't affected: the cable only reaches the comma.

**In OBS** (free, obsproject.com):
1. Sources → **+** → **Media Source**.
2. Uncheck **Local File**. **Input:** `http://192.168.47.1:8090/cam.h264`. **Input Format:** `h264`.
   Uncheck *Restart playback when source becomes active*; set *Network Buffering* to the lowest.
3. Resize it to fill the canvas, then **Start Virtual Camera**.
4. In Zoom / Teams / Discord / the browser, pick **OBS Virtual Camera** as the camera.

Check it without OBS: open `http://192.168.47.1:8090/` in a browser (a help page), or play the stream in VLC
(*Open Network Stream*).

- 1280×720 at 20 fps from the comma's hardware video encoder (almost no extra load), about 0.3 s behind.
- Video only. Mirrored or not is up to the app (Zoom mirrors your own preview only).
- The computer powers the comma through the cable. If it reboots, use a powered USB-C port or a power bank on a
  USB-C splitter.
- **Windows:** Windows 10 (2004+) and 11 have the driver built in; if the adapter shows a yellow mark in Device
  Manager, update its driver and pick *UsbNcm Host Device*. **Mac / Linux:** nothing to install.

---

## Sentry and sound

**Which mic:** the **external USB-C mic** if one is plugged in, else the comma's **built-in mic**.

- **Selfie recordings** always have sound.
- **Smart camera mode with sentry on:** the road camera's qcamera gets the sound too.
- **In the car:** with sentry on, the dashcam records the cabin's sound from the USB-C mic onto its videos **all the time** (driving
  and parked), even with *Dashcam Mic* off.

> ⚠️ **Recording people:** California and some other US states require everyone in a private conversation to agree
> to be recorded. Tell your passengers (and anyone in the room), or turn sentry off. (Not legal advice.)

---

## Onroad at home

The normal driving screen (your custom one: speed, PRNDL, mic meter, brake %) at home, to try the screen and
"Hey comma". There's no car, so the speed is 0, nothing engages, and the path isn't drawn (the driving model is off).
openpilot's alerts ("sunnypilot Unavailable") are hidden, since that's on purpose. Nothing is recorded.

---

## Power bank

It works on a power bank, not just a wall charger. At home only what's needed runs:

- **On:** the cameras, the screen, the car interface, the voice assistant, and the recorder only when recording.
- **Off:** the driving model, controls, planning, localization, radar, and driver monitoring (except in the selfie
  view, for the face box).
- The fan runs only as the temperature needs, and the screen is never brighter than the home screen.

Use a **USB-C PD power bank of 18 W or more**. A small 5 V / 2 A one may not keep up and the comma can reboot.
*onroad at home* draws the least; *all* cameras, or recording, the most.

---

## Safety

- Every home mode needs **no car harness connected and no ignition**. In the car, they can't turn on.
- **The car's ignition always wins:** turning the car on during a home mode restarts openpilot for a second, and it
  comes up exactly as for a normal drive (all processes, normal recording, alerts back).
- The "home mode is on" flag is cleared at every boot.
- If anything went wrong, the worst case is openpilot showing *unavailable* and not engaging. It can't steer or brake
  differently because of these modes.

---

## Troubleshooting

| Problem | Try |
|---|---|
| The toggles aren't there | `cat /data/params/d/GitCommit` should be the latest commit; `git pull`, then reboot and wait for the build. |
| Turned it on, still the home screen | Is the harness unplugged? Check `cat /data/params/d/HomeOnroadActive` (1 = on). Too hot, or low on storage, also keeps it offroad. |
| "Reboot" error after an update | The build failed: `tmux capture-pane -pt comma -S -80 \| tail -40` shows the error. |
| No REC in road / wide / all | Sentry is off (sunnylink → Developer → Sentry Mode). |
| Selfie: only a `.wav`, no `.mp4` | Making the MP4 needs PyAV (the dashcam's). `grep selfie /data/log/swaglog.* \| tail` shows what happened. |
| No sound | Plug in the USB-C mic (or the built-in one is used). Check the mic meter on the driving screen. |
| USB webcam: no network adapter on the computer | Use a data USB-C cable (not charge-only); unplug and replug; the screen should say *ready*. |
| USB webcam: OBS shows nothing | Input Format must be `h264`; check `http://192.168.47.1:8090/` loads in a browser first. |
| Comma reboots on the power bank | It needs more power: an 18 W+ USB-C PD bank, or *onroad at home* / one camera instead of *all*. |

---

*Part of this fork, not an official comma.ai feature.*
