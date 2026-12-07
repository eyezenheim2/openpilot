# Smart camera 📷 — your comma as a 3-camera camera at home

Unplug the comma from the car, power it from a charger or a power bank, and it becomes a camera station: the road
camera, the wide camera and the driver (selfie) camera, on screen and recorded, with sound. It can also be a **wifi
webcam and mic** for your computer (Zoom, Teams, Discord through OBS). No car needed.

> **Turn on "home features" first** (Settings → Device, or sunnylink's **Home Features**). It's the master switch for
> every mode on this page and is **off by default**: with it off the comma is stock at home, and these settings are
> hidden.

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
| **wifi webcam** | The driver camera and the built-in mic over Wi-Fi to a computer, as a webcam and mic through OBS. See [WiFi webcam](#wifi-webcam-the-driver-camera-on-your-computer). |
| **Sentry Mode** *(sunnylink only, Developer page)* | Recording on for smart camera mode, and the cabin's sound in the car. **Turns itself off when the comma reboots.** See [Sentry](#sentry-and-sound). |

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
| road, wide, all | **all three cameras** in one low-res video (no HEVC) | automatically, with sentry on |
| selfie | the driver camera, **with sound**, as one MP4 | only while its **record button** is on |

- With sentry on, the view on the screen doesn't change what's recorded: it's always the road, wide and driver cameras
  side by side in one picture, 1052 × 660 at 10 fps, with the date and time in the fourth corner. The comma records
  **no HEVC** at home with sentry on (much less storage and heat than three full-size cameras).
- A red **REC 1:23** in the top left shows while it records. No REC means nothing is being recorded.
- **Recording light:** while it records at home, or someone has comma connect's live view open, a **red light blinks**
  in the top right of the screen (with LIVE while someone's watching). When the screen would go to sleep it stays on,
  black and dim, with just a big blinking red light (REC / LIVE), so people around the car can see it. A tap brings
  the video back. Keeping the screen on uses a little power (a black screen at low brightness).
- The sentry recordings are saved **one file a minute**, kept apart from your drives. The **SD card comes first**:
  with a card in they go to its `sentry` folder, else to the comma:

  | Folder (SD card: `/mnt/external_realdata/sentry/...`, comma: `/data/media/0/sentry/...`) | What |
  |---|---|
  | `video/sentry_2026-12-07_05-30-12.avi` | the three cameras (MJPEG AVI: plays in VLC) |
  | `audio/sentry_2026-12-07_05-30-12.wav` | the mic, for that minute |

  The same name is the same minute. When space runs low, the oldest sentry minutes are deleted first (unless a drive is
  older). Older `narrow` / `wide` / `dm` `.hevc` minutes are deleted the same way.
- **comma connect:** each minute's `qcamera.ts` (526 × 330, H.264) shows the three comma cameras **plus every USB
  camera that's recording** (left, right, rear, front), so connect plays them all like a drive's video. 3–4 cameras
  are 2 × 2, 5–6 are 3 × 2, 7–8 are 4 × 2; a leftover square shows the clock. A USB camera that stops is left out
  within 2 s. The USB cameras' own HD recordings on the card don't change. That needs PyAV with libx264 (the dashcam's). These minutes keep only their qlog and
  that video (no rlog), and they're left out of the dashcam's Google Drive videos.
- Selfie recordings are **one continuous MP4** each, in `/data/media/0/selfie`.
- **comma connect's live view** (the camera button by the battery) works in smart camera mode and *onroad at home*
  too, not just with the comma offroad. It's still blocked on a real drive (car ignition on).
  At home, **ROAD** shows **every camera at once**: road, wide, driver and each recording USB camera, 1052 × 660 at
  10 fps (made on the comma, about a third of a core while you watch). **CABIN** is the driver camera as before. On a
  real drive both are comma's own.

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

## WiFi webcam (the driver camera on your computer)

The driver camera streams over **Wi-Fi** to a computer on the same network, and **OBS** turns it into a webcam.
No cable to the computer.

**On the comma:** Settings → Device → **wifi webcam** on. The screen shows the driver camera with the face box and,
at the bottom, the address to open, like *Webcam: http://192.168.1.50:8090/cam.h264* (green with a viewer count
once something watches). The comma has to be on the same Wi-Fi as the computer (or the computer on its hotspot).

**In OBS** (free, [obsproject.com](https://obsproject.com)):

1. In **Sources**, click **+** → **Media Source** → name it (e.g. *comma*) → **OK**. The properties open.
2. Set it up as in the picture (the numbers match):

![OBS Media Source settings for the comma webcam](docs/obs_media_source.png)

| # | Setting | Set to |
|---|---|---|
| 1 | Local File | unchecked |
| 2 | Restart playback when source becomes active | unchecked |
| 3 | Network Buffering | all the way left, **0 MB** (more = seconds of delay) |
| 4 | Input | the address on the comma's screen, e.g. `http://192.168.1.50:8090/cam.h264` |
| 5 | Input Format | `h264` (without it OBS may stay black) |
| 6 | OK | |
| 7 | **Start Virtual Camera** (Controls) | it reads *Stop Virtual Camera* once it's on |

3. *Optional, less delay:* scroll down in the same window and put `fflags=nobuffer` in **FFmpeg Options**:

![OBS FFmpeg Options: fflags=nobuffer](docs/obs_ffmpeg_options.png)

4. Right-click the source in the preview → **Transform** → **Fit to screen**, so it fills the canvas.
5. In Zoom / Teams / Discord / Google Meet, pick **OBS Virtual Camera** as the camera.

The picture comes up within a second or two of OK (it waits for the comma's next full frame). The comma's screen then
reads *Webcam: streaming to 1 viewer* in green. Still black? Right-click the source → **Restart**, and check
[Troubleshooting](#troubleshooting).

### The comma as a mic too

While the wifi webcam is on, the comma's **built-in mic** streams at the same address with `mic.wav` instead of
`cam.h264`, e.g. `http://192.168.1.50:8090/mic.wav`.

**In OBS**, the comma isn't in *Audio Input Capture*'s list (that's for mics plugged into the computer). It's
another stream, added like the picture:

1. Sources → **+** → **Media Source** (not *Audio Input Capture*) → name it *comma mic* → **OK**.
2. Set it up as in the picture: the same address as the video, ending in **`mic.wav`**, and **Input Format left
   empty**:

![OBS Media Source for the comma mic](docs/obs_mic_source.png)

| # | Setting | Set to |
|---|---|---|
| 1 | Local File | unchecked |
| 2 | Restart playback when source becomes active | unchecked |
| 3 | Network Buffering | **0 MB** |
| 4 | Input | e.g. `http://192.168.1.50:8090/mic.wav` |
| 5 | Input Format | empty |
| 6 | OK | a **comma mic** bar shows in the *Audio Mixer* and moves when you talk near the comma |

3. If the sound runs ahead of the picture: in the *Audio Mixer*, the comma mic's **⋮** → **Advanced Audio
   Properties** → **Sync Offset** (e.g. 300 ms).

**In Zoom / Teams / Discord:** OBS's Virtual Camera carries only the picture, so the sound goes through a free
virtual audio cable:
1. Install **VB-Cable** (vb-audio.com/Cable, Windows/Mac) and restart.
2. OBS → **Settings** → **Audio** → **Monitoring Device**: **CABLE Input**.
3. In the *Audio Mixer*, the comma mic's **⋮** → **Advanced Audio Properties** → **Audio Monitoring**:
   **Monitor and Output**.
4. In Zoom, pick **CABLE Output** as the microphone.

16 kHz mono, as the comma hears it (good for talking). The comma's mic is on only while the wifi webcam is.

Check it without OBS: open `http://<the comma's address>:8090/` in a browser (a help page), or play the stream in VLC
(*Open Network Stream*).

- 1280×720 at 20 fps from the comma's hardware video encoder (almost no extra load), about 0.3–0.5 s behind.
- The picture and, separately, the built-in mic (see below). Mirrored or not is up to the app (Zoom mirrors your
  own preview only).
- Runs fine on a power bank, so the comma can sit anywhere in Wi-Fi range.
- ⚠️ Anyone on the same Wi-Fi can open the stream while it's on. Turn it off when you're done.

---

## Sentry and sound

**Which mic:** the **external USB-C mic** if one is plugged in, else the comma's **built-in mic**.

- **Selfie recordings** always have sound.
- **Smart camera mode with sentry on:** the sound is saved next to each minute, in the sentry `audio` folder.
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

## Go live on YouTube (walking or parked)

The comma streams its cameras and mic **straight to your YouTube channel**: no laptop, no OBS. The full guide, with
troubleshooting: [YOUTUBE_LIVE.md](YOUTUBE_LIVE.md). Unplug it from the car,
power it from the power bank (USB-C straight into the comma), and join your phone's hotspot. Never on a drive.

**Once:** in YouTube Studio → **Go live** → **Stream**, copy the **stream key** (the first time, YouTube may ask you to
verify your phone, and live can take up to 24 h to turn on). Then over SSH:

```
cd /data/openpilot && python3 -c "from openpilot.common.params import Params; Params().put('YouTubeStreamKey', 'PASTE-KEY')"
```

**Going live:** say **"Hey comma, go live"** (with a home mode on, e.g. smart camera mode), or turn on **Go Live on
YouTube** in sunnylink (that puts the comma onroad by itself). **"Hey comma, stop live"** ends it. It's off after a reboot.

| Picture ("Hey comma, … view", or sunnylink's Live Picture) | Viewers see |
|---|---|
| **forward** (default) | the road camera, you (the driver camera) in the bottom right corner |
| **grid** | every camera side by side, the USB ones too |
| **selfie** | just you |

- 1280 × 720 at an exact 30 fps (a new picture 15 times a second), about **2.5 Mbps** (~1.1 GB of data an hour) + the mic (the USB-C mic, else the comma's).
- If the connection drops it reconnects by itself (2 s, 4 s … up to 30 s apart).
- The screen's **red light shows LIVE** while it streams.
- How it's doing: `cat /dev/shm/golive_status.json` (live, connecting, retrying with the error, no_key).
- ⚠️ Filming in public is generally fine; recording private conversations needs everyone's consent in California.
  (Not legal advice.)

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
| Webcam: "connect the comma to Wi-Fi" | The comma isn't on a network: join the same Wi-Fi as the computer. |
| Webcam: "no video, restarting the stream" | It restarts the comma's live encoder by itself (up to 3 times). "reboot the comma" after that: the camera itself is stuck. |
| Webcam mic: no level in OBS's Audio Mixer | Is the mic source's Input the `mic.wav` address (not `cam.h264`)? Check `http://<address>:8090/mic.wav` plays in VLC. |
| Webcam mic: Zoom hears nothing | Zoom's mic must be **CABLE Output**, and the comma mic's Audio Monitoring **Monitor and Output** (OBS's Monitoring Device: CABLE Input). |
| Webcam mic: it's the USB-C mic, not the built-in one | With *hey comma* on and a USB-C mic plugged in, the assistant keeps that one. Unplug it to use the built-in mic. |
| Webcam: OBS shows nothing | Input Format must be `h264`; check `http://<address>:8090/` loads in a browser first; same Wi-Fi? |
| Comma reboots on the power bank | It needs more power: an 18 W+ USB-C PD bank, or *onroad at home* / one camera instead of *all*. |

---

*Part of this fork, not an official comma.ai feature.*
