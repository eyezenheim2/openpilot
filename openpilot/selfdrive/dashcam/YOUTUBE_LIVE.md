# YouTube Live: start to finish

The comma streams its cameras and mic **straight to your YouTube channel**: no laptop, no OBS, no phone app. Take it
walking (on a power bank and your phone's hotspot) or leave it parked. It never streams on a drive.

What viewers see is picked by you: the road ahead with you in the corner, every camera at once, or just you.

---

## What you need

| | |
|---|---|
| **This fork** | `planted_steering2` (or `planted_steering`) with Go Live (the toggle shows up as **youtube live**) |
| **PyAV with x264** | Already on the comma if the dashcam's videos or the sentry grid work. Check below. |
| **A YouTube channel with live turned on** | The first time, YouTube may ask you to verify your phone, and live can take up to 24 hours to switch on |
| **Your stream key** | From YouTube Studio (step 2) |
| **Internet** | Wi-Fi, or your phone's hotspot when you're out |
| **Power** (walking) | A USB-C PD power bank, 45 W or more, 40,000 mAh (about 150 Wh) or bigger |

Check the comma has what it needs (it should print the version, `x264` and `rtmp ok`):

```
cd /data/openpilot && python3 -c "from openpilot.selfdrive.dashcam import small; av=small._av(); print('PyAV', av.__version__, 'x264' if 'libx264' in av.codecs_available else 'NO x264'); av.open('rtmp://127.0.0.1:1/x','w',format='flv'); print('rtmp ok')"
```

---

## 1. Install the fork

**New install:** on the comma's setup screen, choose **Custom Software** and enter:

```
installer.comma.ai/eyezenheim2/planted_steering2
```

**Already on it:** update and reboot (the first boot after an update takes a few minutes while it builds):

```
cd /data/openpilot && git pull && sudo reboot
```

## 2. Get your stream key

1. Go to **studio.youtube.com** and sign in to the channel you'll stream to.
2. Top right: **Create** → **Go live**. The Live Control Room opens.
3. On the left, click **Stream** (the **((•))** icon). The first time, edit your stream and click **Create stream**.
4. Under **Stream settings**, copy the **Stream key** (it looks like `abcd-efgh-ijkl-mnop-qrst`).

Worth setting while you're there:

- **Auto-start: on.** YouTube goes live as soon as the comma starts sending. Off: you click **Go live** in Studio each
  time.
- **A custom (reusable) stream key.** Under *Select stream key*, **Create new stream key**. Then the key on the comma
  never needs changing.

> 🔒 The stream key is a password: anyone who has it can broadcast on your channel. Don't show it on screen or share
> it. If it leaks, reset it in the Live Control Room and save the new one on the comma.

## 3. Save the key on the comma (once)

SSH in (Settings → Developer → Enable SSH, your GitHub username under SSH Keys; then `ssh comma@<comma-ip>`), and paste
your key **between the single quotes**:

```
cd /data/openpilot && python3 -c "from openpilot.common.params import Params; Params().put('YouTubeStreamKey', 'PASTE-KEY-HERE')"
```

Check it saved:

```
cat /data/params/d/YouTubeStreamKey; echo
```

## 4. Set up for walking

1. **Unplug the comma from the car.** Pull the car's OBD-C cable out of the comma.
2. **Plug in the power bank** to that same port with a **USB-C to USB-C cable rated 5 A / 100 W** (no adapter needed).
   A cheap 3 A / 60 W cable can let the voltage sag and the comma reboot.
3. **Join your phone's hotspot** in the comma's Wi-Fi settings.
4. Optional: the **USB-C mic** and your **USB cameras** on the hub in the comma's other port. The mic sounds better than
   the comma's own, and the USB cameras show up in the grid picture.
5. **Mount it**: a chest or shoulder mount, or a gimbal. The comma has no stabilizer.

## 5. Go live

First, once: turn on **home features** (Settings → Device, or sunnylink's **Home Features**). It's the master switch for
everything at home and is **off by default** (stock): with it off, YouTube live, smart camera mode and the other home
modes don't start and their settings are hidden.

Then any of these:

| How | |
|---|---|
| **On the comma** | Settings → Device → **youtube live** on |
| **sunnylink** | **Go Live on YouTube** on |
| **Voice** | "Hey comma, **go live**" (needs a home mode on first, e.g. smart camera mode; she only listens onroad) |
| **SSH** | `cd /data/openpilot && python3 -c "from openpilot.common.params import Params; Params().put_bool('GoLive', True)"` |

Turning it on also puts the comma onroad by itself (like smart camera mode), so the cameras and mic start. Within
about 10 to 20 seconds the stream shows in YouTube Studio's **Stream** page with a preview and **Stream health**.

**To stop:** "Hey comma, **stop live**", the toggle off, or:

```
cd /data/openpilot && python3 -c "from openpilot.common.params import Params; Params().put_bool('GoLive', False)"
```

It also turns itself off when the comma reboots.

## 6. What viewers see

Switch any time while live: Settings → Device → **live picture**, sunnylink's **Live Picture**, or by voice.

| Picture | Say | Viewers see |
|---|---|---|
| **forward** (default) | "Hey comma, forward view" | The road camera full frame, you (the driver camera) in the bottom right corner: the IRL look |
| **grid** | "Hey comma, grid view" | Every camera side by side: road, wide, driver and each USB camera, with the date and time |
| **selfie** | "Hey comma, selfie view" | Just you |

The comma's screen shows a **blinking red light with LIVE** while it streams, so people around you can tell.

---

## Data, power and heat

Measured on a comma four, streaming the forward picture for about 9 minutes (before the switch to 30 fps, at 20):

| | |
|---|---|
| **Video** | 1280 × 720 at an exact 30 frames a second (a new picture 15 times a second, each sent twice, like OBS), H.264, about 2.5 Mbps (a full frame every 2 s) |
| **Sound** | The USB-C mic if plugged in, else the comma's own, as AAC 48 kHz. No mic: silence, so YouTube keeps the stream |
| **Data** | About **1.1 GB an hour** of your phone plan |
| **Frames** | 10,337 sent in 8.6 minutes: the full 20 a second, none dropped |
| **CPU** | The stream itself: about **120%** (1.2 of the comma's 8 cores) |
| **Temperature** | **63 °C / 145 °F** max, thermal ok, fan 7% (indoors) |
| **Power bank** | Several hours from a 150 Wh bank (estimate) |

Temperatures: under 70 °C / 158 °F is comfortable, 70 to 80 °C / 158 to 176 °F is warm, and over 80 °C / 176 °F the
comma slows itself down. A hot day in the sun or in a pocket can push it up.

A quick temperature check (saved once, then just type `/data/cputemp`):

```
cat > /data/cputemp <<'EOF'
#!/bin/bash
cd /data/openpilot && python3 -c "
import openpilot.cereal.messaging as m
sm = m.SubMaster(['deviceState']); sm.update(2000); d = sm['deviceState']
f = lambda c: round(c * 9 / 5 + 32)
print('CPU max:', f(d.maxTempC), 'F (', round(d.maxTempC), 'C )  thermal:', d.thermalStatus, ' fan:', d.fanSpeedPercentDesired, '%')
print('cores F:', [f(x) for x in d.cpuTempC])"
EOF
chmod +x /data/cputemp
```

---

## Is it working?

```
date +%s; cat /dev/shm/golive_status.json; echo; pgrep -af go_live
```

Good: `"state": "live"`, the `time` within a second or two of the first number, `frames` going up about 30 a second,
and a `go_live` process.

| State | Means |
|---|---|
| `live` | Sending. If Studio shows nothing, check its stream key matches the comma's |
| `connecting` | Connecting to YouTube, or connected but no frames sent yet |
| `retrying` | It lost the connection or couldn't connect; the `error` says why, and `wait` is when it tries again (2 s, 4 s, 8 s, 15 s, then every 30 s) |
| `no_key` | No `YouTubeStreamKey` saved (step 3) |
| `no_encoder` | No PyAV with x264 on the comma |
| `off` | Stopped |

## Troubleshooting

| What you see | Try |
|---|---|
| Studio says "Connect streaming software to go live" while the comma says `live` | The key on the comma isn't the one selected in Studio: compare them under Stream settings |
| Studio shows the preview but viewers don't | Auto-start is off: click **Go live** in Studio |
| Studio stays on "Preparing stream" with Excellent health | Check the **Stream health** tab's messages; an older version sent an uneven 20 fps that YouTube couldn't process: update |
| `retrying` with a network error | Check the hotspot has internet. A weak signal while walking: it reconnects by itself |
| "Not while driving." when you say go live | The car's harness is plugged in: unplug the comma from the car |
| The youtube live toggle isn't there, or turning it on does nothing | Turn on **home features** first (Settings → Device) |
| "No YouTube stream key yet." | Step 3 |
| It stutters on YouTube, or Stream health warns about the bitrate | A weak signal: ask for a lower setting (15 fps / 960 × 540 / ~1.5 Mbps) |
| The comma reboots on the power bank | A 5 A / 100 W cable, a 45 W+ bank, or feed the USB hub from the bank's second port |
| Anything else | `grep -i golive /data/log/swaglog.* \| tail -20` |

To try the connection by itself (sends 5 seconds of a grey picture to your channel; stop the stream first):

```
cd /data/openpilot && python3 - <<'EOF'
import time
from openpilot.common.params import Params
from openpilot.selfdrive.dashcam import small
av = small._av()
url = "rtmp://a.rtmp.youtube.com/live2/" + Params().get("YouTubeStreamKey").strip()
c = av.open(url, "w", format="flv", timeout=10)
s = c.add_stream("libx264", rate=20, options={"tune": "zerolatency", "preset": "ultrafast"})
s.width, s.height, s.pix_fmt = 1280, 720, "yuv420p"
t = time.time()
try:
  for k in range(100):
    f = av.VideoFrame(1280, 720, "yuv420p"); f.pts = k
    for pl in f.planes: pl.update(bytes([128]) * pl.buffer_size)
    c.mux(s.encode(f)); time.sleep(0.05)
  c.mux(s.encode(None)); c.close(); print("CONNECTED OK in", round(time.time() - t, 1), "s")
except Exception as e:
  print("FAILED:", type(e).__name__, e)
EOF
```

---

## Recording people

Filming in public is generally fine in the US. Recording **private conversations** needs everyone's consent in
California and some other states, and a live broadcast makes that matter more. Let the people you're with know, and
keep the mic off private talk. The screen's red **LIVE** light helps. *(Not legal advice.)*

---

## How it works

For anyone reading the code:

- **`selfdrive/dashcam/go_live.py`** (`golived`): runs only onroad at home (`HomeOnroadActive`: no car harness, no
  ignition) with `GoLive` on (`process_config.go_live`). `GoLive` itself counts as a home mode in hardwared, so turning it
  on brings the comma onroad, as long as `HomeFeatures` (the home modes' master switch) is on.
- **Pictures**: the cameras come straight from camerad over VisionIPC and are shrunk by picking pixels out of the NV12
  buffers (`sentry_grid.Shrinker`). Forward and selfie are drawn in `go_live.Frame`; grid reuses the sentry minutes'
  layout (`sentry_grid.ConnectGrid` at 1280 × 720, the clock square says LIVE). USB cameras come from blindspotd through
  `usb_share.py`, only while the grid is showing.
- **Sending**: PyAV, H.264 (x264 ultrafast, zerolatency) + AAC over RTMP (FLV) to `rtmp://a.rtmp.youtube.com/live2/<key>`.
  All the network work runs in `Sender`, a thread with **every signal blocked**: openpilot's messaging wakes processes
  with signals for each new message, and one landing in the DNS lookup or connect failed it ("Interrupted system call").
  The main thread reads the cameras and mic and hands frames over a queue. If the network is slow, video frames are
  dropped instead of the stream falling behind.
- **Sound**: micd's `rawAudioData` (16 kHz) resampled to 48 kHz; micd keeps a mic on while `GoLive` is (`_home_recording`).
  Silence fills any gap longer than 0.3 s.
- **Settings**: `GoLive` (clears on reboot), `GoLiveLayout` (0 forward, 1 grid, 2 selfie), `YouTubeStreamKey` (not logged).
- **Voice**: `intents.py` (go live, stop live, forward / grid / selfie view), `voiced.py` (no key, not while driving).
- **Screen**: `selfdrive/ui/rec_light.py` shows LIVE.
- **Tests**: `selfdrive/dashcam/test_go_live.py`. They stream to a local RTMP server and check the pictures and sound
  arrive, and that the sending thread has the signals blocked.
