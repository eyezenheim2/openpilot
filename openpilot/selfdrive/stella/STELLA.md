# Stella 🎙️ — voice commands for your comma

Say **"Stella, …"** while you drive and she does it, then answers out loud in the narrator's voice with a caption on screen.
No phone, no cloud, no taking your eyes off the road.

- **Offline.** Speech recognition runs on the comma itself (Vosk). Nothing goes to the internet.
- **Only listens for her own words.** The radio or a conversation in the car can't trigger anything.
- **Saves nothing she hears.** Audio is matched and dropped; only the command she understood is logged.
- **Live.** Every command takes effect right away, no reboot.
- **Careful with steering.** Camera offset and steer ratio changes go one small step at a time, with safety checks.

Part of the `planted_steering2` branch (sunnypilot-based, Honda). The design notes are in [STELLA_DESIGN.md](STELLA_DESIGN.md).

---

## What you need

- A comma four running this branch
- A **USB-C microphone** (plugged into the comma, or into a powered USB-C hub on the comma)
- Internet on the comma once, for setup (Wi-Fi or a phone hotspot)

Stella **only** listens through the USB-C mic, never through the comma's built-in mic.

## Setup

Once, on the comma, while it's online (SSH in):

```bash
pip install vosk
mkdir -p /data/stella && cd /data/stella
curl -LO https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
unzip -q vosk-model-small-en-us-0.15.zip && rm vosk-model-small-en-us-0.15.zip
# no unzip? python3 -m zipfile -e vosk-model-small-en-us-0.15.zip .
cd /data/openpilot && python3 -m openpilot.selfdrive.stella.stellad check
```

`check` tells you whether the speech model is there and knows all of Stella's words.

Then give her a voice (also once, online). This makes a narrator clip of every line she says, in all four narrator voices:

```bash
cd /data/openpilot && python3 -m openpilot.selfdrive.stella.make_clips
```

Reboot. Until setup is done her chip reads **"Stella: setup"** and nothing listens. Without the voice clips she still
works, answering with a chime and a caption.

### Settings (Settings → Device, also in sunnylink)

| Toggle | Default | What it does |
|---|---|---|
| **Stella (external mic)** | On | Stella listens through the USB-C mic while it's plugged in. Her chip reads **"Stella USB"**, or **"Stella: plug in the mic"** without one. |
| **Built-in mic** | Off | The comma's own mic, used only for openpilot's sound level and comma connect audio when the USB-C mic isn't in use. Stella never uses it. |

Plugging the mic in or out, or flipping a toggle, switches over within a few seconds.

---

## How talking to Stella works

1. **Say "Stella"** first, every time. A soft chime plays and she listens for about 4 seconds.
   You can say it all in one breath: *"Stella, experimental mode on."*
2. **Say the command in your own words.** She picks out keywords: filler words ("please", "can you", "the") don't
   matter, word order doesn't matter much, and synonyms count (mic / microphone; on / start / enable; off / stop / mute).
3. **She answers** with a short line and a caption at the bottom of the screen.
4. **Not sure, or the words conflict** (like "on" and "off" together)? Nothing changes. She says *"Sorry, say that again?"*
5. **Just her name and nothing else?** She waits a few seconds, then does nothing.

---

## Commands

All start with **"Stella, …"**.

### 🚗 Driving

| Say | Does | Stella says |
|---|---|---|
| experimental mode on · go experimental | Experimental mode | "Experimental mode on." |
| chill mode · experimental off | Chill mode | "Chill mode." |
| follow closer · tighter follow | Shorter follow distance | "Closer follow." |
| give more room · back off · farther follow | Longer follow distance | "Farther follow." |
| stop line assist on / off | Stop line assist | "Stop line assist on." / "…off." |
| rolling stops on / off | Rolling or full stops at stop signs | "Rolling stops." / "Full stops at signs." |
| match Fairy Tale on / off | Stop reference matching | "Matching Fairy Tale." / "Own stops." |
| green light alert on / off | Green light alert | "Green light alerts on." / "…off." |
| lead car alert on / off | Lead car departure alert | "Lead car alerts on." / "…off." |

### ⏱️ Timer

| Say | Does | Stella says |
|---|---|---|
| set a timer for ten minutes · timer forty five seconds · timer an hour · timer one and a half hours | Starts a timer, up to 160 minutes (a number alone means minutes; a new timer replaces the old one) | "Timer set for 10 minutes." |
| how much time is left · what's the timer | Time remaining | "5 minutes left." |
| cancel the timer · stop the timer | Cancels it | "Timer cancelled." |
| *(when it's up)* | Chime and a big "Timer done" | "Timer done." |

A big **TIMER 9:05** countdown shows at the top of the driving screen while it runs. Turning the car off ends it.

### 📝 Voice memos

| Say | Does | Stella says |
|---|---|---|
| take a memo · voice memo · record a memo · new note | Chime, then records you until you stop talking (3 s of quiet), up to 2 minutes. A pulsing **MEMO 0:12** shows while recording. | "Memo saved." (or "Nothing to save.") |
| play my memo · play the last memo | Plays your newest memo | — |
| delete my memo | Deletes your newest memo | "Memo deleted." |
| cancel the memo | Stops the one being recorded, keeps nothing | "Memo cancelled." |

| send my memo to Google Drive · upload my memo · send the last memo to drive | Uploads your newest memo to the **Voice Memos** folder in Google Drive | "Sending your memo to Google Drive." … "Memo sent to Google Drive." |
| upload all my memos · send all my memos to Google Drive | Uploads every memo not sent yet | "Sending your memos to Google Drive." … "Memos sent to Google Drive." |

Memos are saved on the comma in `/data/stella/memos` and kept until you delete them.

**Google Drive:** memos only go up when you ask. They go into a **Voice Memos** folder at the top of the same Google
Drive the dashcam uploads to (the same rclone sign-in, see the dashcam's README, "Upload to Google Drive"); the folder
is made the first time. The upload runs in the background, so Stella keeps listening, and it needs internet (Wi-Fi or a
phone hotspot). Memos stay on the comma too, and "all" never sends one twice. If it can't upload she says *"Couldn't
send it. Check the internet."*; without rclone set up, *"Google Drive isn't set up."*

### 🎤 Recording the cabin

Stella can add your voice to the dashcam overlay videos, mixed with the narrator. **It's off at the start of every
drive and only ever starts by voice.**

| Say | Does | Stella says |
|---|---|---|
| record · start recording · record this | Records cabin audio into the overlay videos from now on | "Recording the cabin." |
| stop recording · that's enough | Stops it (tapping the red REC also stops it) | "Recording stopped." |
| mic on · turn on the mic | Records the drive's audio for comma connect | "Mic's on. I'm recording the cabin for comma connect." |
| mic off · mute | Stops recording for comma connect | "Okay, going quiet." |
| is the mic on? · mic status | Tells you | "The mic is on." / "The mic is off." |

While recording, a big pulsing red **REC 2:15** shows at the top of the driving screen.
"Mic off" doesn't make Stella deaf: she always listens for her name, she just isn't recording.

> **Recording and passengers:** some US states, including California, require everyone in a private conversation to
> agree to be recorded. Stella announces when recording starts, shows the red REC the whole time, warns you once the
> first time you turn it on, and turns recording off at the start of every drive. Tell your passengers. (Not legal advice.)

### 🖥️ Screen and Stella herself

| Say | Does | Stella says |
|---|---|---|
| show the battery · hide the battery | Battery icon on screen | "Battery shown." / "Battery hidden." |
| quiet · be quiet | Turns the narrator off | "Going quiet." |
| talk to me · I'm back | Turns the narrator back on | "I'm back." |

---

## Careful changes: camera offset and steer ratio

These change how the car steers, so Stella is strict about them.

### ↔️ Camera offset (while driving)

Shifts where the car sits in the lane: **+ is left, − is right**, up to **±35 cm**. There's no "center", since every
mount is different; you find your own spot.

| Say | Does |
|---|---|
| move left · a bit left · scoot left | **+1 cm** (left) |
| move right · a bit right · scoot right | **−1 cm** (right) |
| what's the offset? · where am I | Tells you the current value, no change |

**Every change needs your hands on the wheel:**

1. *"Stella, move left."* → She says **"Hands on the wheel."** Nothing changes yet.
2. The screen shows **"Hold the wheel to move left 1 cm"** with a 5-second countdown.
3. **Hold the wheel with a light turning force** (the car's steering sensor has to feel it; resting hands aren't enough).
   - Felt → green **"Moved: 3 cm left"**, and exactly one 1 cm step is applied.
   - Not felt in 5 s → grey **"No change"**, and she says *"No change. Hands on the wheel first."*

Only one step at a time: asking again while one is pending or settling gets *"One at a time."* At the limit:
*"That's as far as it goes."*

### 🎛️ Steer ratio (stopped only)

| Say | Does | Stella says |
|---|---|---|
| fixed steer ratio on / off | Use a fixed ratio (starting from the learned one) / back to learned | "Steer ratio 15.30, fixed." / "Learned steer ratio." |
| change steer ratio to sixteen point one · steer ratio 16.10 | Sets that value | "Steer ratio 16.10." |
| steering tighter · ratio down | −0.10 | "Steer ratio 15.20." |
| steering looser · ratio up | +0.10 | "Steer ratio 15.40." |
| what's the steer ratio? | Tells you | "Steer ratio 16.10, fixed." |
| what's the steer ratio range? | Tells you the allowed range | "From 11.50 to 19.10." |

- **Only at a standstill.** Ask while moving and you get a warning on screen and *"Can't change the steer ratio while
  driving. Stop first."*
- **Only safe values:** 75% to 125% of the ratio openpilot learned for your car (never above 23.33), in 0.10 steps.
  Anything else: *"… isn't in range."*
- **Not sure of the number?** She asks *"Did you say 16.10?"* and only "yes" sets it.
- **Smooth:** the new ratio eases in 0.10 every quarter second, however it was changed (screen, sunnylink or Stella).

The final value shows on the driving screen for a few seconds after every change (for example **CAMERA OFFSET +0.03**
or **FIXED STEER RATIO ON 16.1**).

### 🎯 Reset calibration (stopped and disengaged only)

The same reset as **Settings → Device → Reset Calibration**: it clears the learned camera calibration (and the learned
torque, vehicle and steering-delay values) and restarts openpilot's driving processes, so openpilot relearns them as you drive.

| Say | Stella says |
|---|---|
| reset calibration · recalibrate · redo the calibration | "Reset calibration? Say yes or no." |
| *(then)* yes | "Calibration reset. It relearns as you drive." |
| *(then)* no · *(or nothing for 5 s)* | "Okay, no change." / nothing changes |

- **She always asks first.** Only "yes" within 5 seconds resets; "no" or silence leaves everything as it was.
- **Disengaged only**, like the Settings button (openpilot and MADS both off): *"Disengage to reset calibration."*
- **Stopped only**, since the reset briefly restarts openpilot: *"Stop first to reset calibration."*
- **She finishes talking first.** The reset happens about 3 seconds after her answer, and only if you're still stopped
  and disengaged.

---

## On screen

- **Stella's chip**, bottom left above the clock: *Stella USB*, *Stella: plug in the mic* or *Stella: setup*. It glows while she's listening.
- **Captions** at the bottom for everything she says.
- **REC**, **TIMER** and **MEMO** banners at the top while they're running.
- **Hold-the-wheel prompt** with its countdown for camera offset changes.

## Coming later

- Narrator voice by voice ("Stella, voice B")
- "Stella, how's the drive?" (speed limit, model, temperature)
- Debug info and camera view commands
- Volume ("louder / softer"), planted steering on/off, and "save that" to bookmark a dashcam clip

## Troubleshooting

| Problem | Try |
|---|---|
| Chip says **Stella: setup** | Run the setup steps, then `stellad check`, then reboot. |
| Chip says **plug in the mic** | Check the USB-C mic; with a hub, use a powered one. |
| She hears her name but not the command | Speak a little slower, keep it short, and say the keywords from the tables. |
| She answers with only a chime | Run `make_clips` once while online. |
| Camera offset always "No change" | Give the wheel a light turning push during the 5-second countdown, not just a resting grip. |

---

Stella is a convenience feature on a driver-assist system. **You are the driver.** Keep your eyes on the road and your
hands ready to take over.
