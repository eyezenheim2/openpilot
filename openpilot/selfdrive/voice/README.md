# Hey comma 🎙️ (unofficial) — voice commands for your comma

Say **"Hey comma, …"** while you drive and it does it, then answers out loud in the narrator's voice with a caption on screen.
No phone, no cloud, no taking your eyes off the road.

- **Offline.** Speech recognition runs on the comma itself (Vosk). Nothing goes to the internet.
- **Only listens for its own words.** The radio or a conversation in the car can't trigger anything.
- **Saves nothing it hears.** Audio is matched and dropped; only the command it understood is logged.
- **Live.** Every command takes effect right away, no reboot.
- **Careful with steering.** Camera offset and steer ratio changes go one small step at a time, with safety checks.

Part of the `planted_steering2` branch (sunnypilot-based, Honda). The design notes are in [VOICE_DESIGN.md](VOICE_DESIGN.md).

---

## What you need

- A comma four running this branch
- A **USB-C microphone** (plugged into the comma, or into a powered USB-C hub on the comma)
- Internet on the comma once, for setup (Wi-Fi or a phone hotspot)

The assistant **only** listens through the USB-C mic, never through the comma's built-in mic.

## Setup

Once, on the comma, while it's online (SSH in):

```bash
pip install vosk
mkdir -p /data/voice && cd /data/voice
curl -LO https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
unzip -q vosk-model-small-en-us-0.15.zip && rm vosk-model-small-en-us-0.15.zip
# no unzip? python3 -m zipfile -e vosk-model-small-en-us-0.15.zip .
cd /data/openpilot && python3 -m openpilot.selfdrive.voice.voiced check
```

`check` tells you whether the speech model is there and knows all of the assistant's words.

Then give it a voice (also once, online). This makes a narrator clip of every line it says, in all four narrator voices:

```bash
cd /data/openpilot && python3 -m openpilot.selfdrive.voice.make_clips
```

Reboot. Until setup is done the chip reads **"comma: setup"** and nothing listens. Without the voice clips it still
works, answering with a chime and a caption.

### Settings (Settings → Device, also in sunnylink)

| Toggle | Default | What it does |
|---|---|---|
| **hey comma (external mic)** | On | The assistant listens through the USB-C mic while it's plugged in. The chip reads **"Hey Comma USB"**, or **"comma: plug in the mic"** without one. |
| **Built-in mic** | Off | The comma's own mic, used only for openpilot's sound level and comma connect audio when the USB-C mic isn't in use. The assistant never uses it. |
| **trigger words** | *hey comma* | What you say before a command. On the comma only (sunnylink has no text settings); see [Trigger words](#trigger-words). |
| **record my trigger words** | Off | Record your trigger words in your own voice so they're picked up faster and more surely. A box pops up and walks you through it; see [Your own voice](#your-own-voice). |

Plugging the mic in or out, or flipping a toggle, switches over within a few seconds.

Set it up before as "Stella"? Nothing to redo: the first time it runs, everything in `/data/stella` (the speech model,
the voice clips, your memos) moves to `/data/voice`. The on/off toggle starts on again, since it has a new name.

### Trigger words

**"Hey comma"** by default (*"okay comma"* works too). To pick your own, go to **Settings → Device → trigger words**
on the comma and type them with the on-screen keyboard:

- **2–3 words, or one word of 6+ letters**, that you don't say in normal talk or hear on the radio: *"hey juniper"*,
  *"computer"*, *"okay copilot"*. Leave it empty to go back to "hey comma".
- The words must come **together and in order**: "comma" on its own (*"put a comma here"*) never calls it.
- The speech model only knows the words in its dictionary. **A word it doesn't know could never be heard**, so
  "hey comma" is used instead. The chip on the driving screen always shows the trigger words in use, so you can tell.
- New trigger words work within a few seconds. No reboot.

### The stalk

Pushing the high-beam stalk forward calls her too, just like saying the trigger words: the chime, then she listens
a few seconds for your command. The same push opens the rear camera full screen (selfdrive/dashcam). (Honda
STALK_STATUS 0x374 byte 5 bit 7: on the 2025 Accord it flips once per push.)

### Your own voice

**Settings → Device → record my trigger words** (right under *trigger words*). Turn it on and a box pops up:

1. It asks you to **say your trigger words** ("hey comma"), once, then pause. A red dot shows while it's taking you down.
2. **"Got it"**, a chime, and the next one: **8 takes** in all. Too long? It asks again.
3. **"Done"**: the takes are saved in `/data/voice/wake/`, the toggle turns itself off and the box goes away.

Best in the car, parked with the engine on, with the USB-C mic where it always is, saying it the way you would
driving. It needs the car on (or onroad at home) and the USB-C mic plugged in; the box says so otherwise. You can swipe
the box away; the recording goes on until it's done or you turn the toggle off (then the set from before stays).

After that, every time you pause after talking it compares what you said with your takes, and if it's your trigger
words the chime plays right away instead of waiting for the speech recognizer. Saying it all in one breath works as
before. Change the trigger words and the takes are set aside until you record the new ones. Record again any time to
replace them.

---

## How talking to it works

1. **Say "Hey comma"** first, every time (or your own [trigger words](#trigger-words)). A soft chime plays and it listens for about 4 seconds.
   You can say it all in one breath: *"Hey comma, experimental mode on."*
2. **Say the command in your own words.** It picks out keywords: filler words ("please", "can you", "the") don't
   matter, word order doesn't matter much, and synonyms count (mic / microphone; on / start / enable; off / stop / mute).
3. **It answers** with a short line and a caption at the bottom of the screen.
4. **Not sure, or the words conflict** (like "on" and "off" together)? Nothing changes. It says *"Sorry, say that again?"*
5. **Just the trigger words and nothing else?** It waits a few seconds, then does nothing.

---

## Commands

All start with **"Hey comma, …"** (or your own trigger words).

### 🚗 Driving

| Say | Does | It says |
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
| set speed to forty five · set speed 45 · cruise sixty | Sets openpilot's set speed (see [Set speed](#-set-speed-engaged-only)) | "Set speed 45." |
| set speed · what's my set speed | Tells you | "Set speed 45." |

### 👋 Good morning, weather and status

| Say | Does | It says |
|---|---|---|
| good morning · good afternoon · good evening · hello | Greets you by name (the narrator's *Your Name* setting), with a greeting for the time of day, one of its own lines and the weather | "Eyezenheim, good morning. Ready when you are. Great day for a drive. Currently 58 degrees and sunny." |
| weather today · what's the weather · forecast | The weather now, then today's high and low (fetched if there's none saved for this hour) | "Currently 58 degrees and sunny. Today, a high of 64 and a low of 49." |
| car status · how's the car doing | Engaged or not, the set speed, the 12 V battery, doors and seatbelt, the comma's temperature | "openpilot is engaged. Set speed 45. Battery 12 point 4 volts. Doors closed. The comma is 54 degrees Celsius." |
| comma four temperature | The comma's temperature (its hottest sensor) | "The comma is 54 degrees Celsius." |
| chestnut temperature | The chestnut's GPU temperature (power, GPU load and fan on screen) | "The chestnut is 61 degrees Celsius." / "The chestnut isn't connected." |
| temperature | Both | |
| sd card storage · storage · how much space | The dashcam's SD card: how full, and how much is free (no card: the comma's own free space) | "SD card 25 percent full. 96 gigabytes free." |

Device temperatures are always in Celsius. The weather follows your unit setting (°F, or °C with metric on). A number
over 160 (like a 192 GB free card) is shown on screen but not said.

### 📷 The OBSBOT camera

| Say | Does | It says |
|---|---|---|
| pan to the left · pan left | Turns the gimbal camera 15° left | "Panning left." |
| pan to the right · pan right | Turns it 15° right | "Panning right." |
| pan center · pan straight ahead · pan back | Points it straight ahead | "Camera centered." |

It moves the camera the dashcam is recording with (the same as `python -m openpilot.selfdrive.dashcam.ptz left`).
No camera that can pan, or the dashcam not recording: *"The camera can't pan right now."*

### ⏱️ Timer

| Say | Does | It says |
|---|---|---|
| set a timer for ten minutes · timer forty five seconds · timer an hour · timer one and a half hours | Starts a timer, up to 160 minutes (a number alone means minutes; a new timer replaces the old one) | "Timer set for 10 minutes." |
| how much time is left · what's the timer | Time remaining | "5 minutes left." |
| cancel the timer · stop the timer | Cancels it | "Timer cancelled." |
| *(when it's up)* | Chime and a big "Timer done" | "Timer done." |

A big **TIMER 9:05** countdown shows at the top of the driving screen while it runs. Turning the car off ends it.

### 📝 Voice memos

| Say | Does | It says |
|---|---|---|
| take a memo · voice memo · record a memo · new note | Chime, then records you until you stop talking (3 s of quiet), up to 2 minutes. A pulsing **MEMO 0:12** shows while recording. | "Memo saved." (or "Nothing to save.") |
| play my memo · play the last memo | Plays your newest memo | — |
| delete my memo | Deletes your newest memo | "Memo deleted." |
| cancel the memo | Stops the one being recorded, keeps nothing | "Memo cancelled." |

| send my memo to Google Drive · upload my memo · send the last memo to drive | Uploads your newest memo to the **Voice Memos** folder in Google Drive | "Sending your memo to Google Drive." … "Memo sent to Google Drive." |
| upload all my memos · send all my memos to Google Drive | Uploads every memo not sent yet | "Sending your memos to Google Drive." … "Memos sent to Google Drive." |

Memos are saved on the comma in `/data/voice/memos` and kept until you delete them.

**Google Drive:** memos only go up when you ask. They go into a **Voice Memos** folder at the top of the same Google
Drive the dashcam uploads to (the same rclone sign-in, see the dashcam's README, "Upload to Google Drive"); the folder
is made the first time. The upload runs in the background, so the assistant keeps listening, and it needs internet (Wi-Fi or a
phone hotspot). Memos stay on the comma too, and "all" never sends one twice. If it can't upload it says *"Couldn't
send it. Check the internet."*; without rclone set up, *"Google Drive isn't set up."*

### 🎤 Recording the cabin

The assistant can add your voice to the dashcam overlay videos, mixed with the narrator. **It's off at the start of every
drive and only ever starts by voice.**

| Say | Does | It says |
|---|---|---|
| record · start recording · record this | Records cabin audio into the overlay videos from now on | "Recording the cabin." |
| stop recording · that's enough | Stops it (tapping the red REC also stops it) | "Recording stopped." |
| mic on · turn on the mic | Records the drive's audio for comma connect | "Mic's on. I'm recording the cabin for comma connect." |
| mic off · mute | Stops recording for comma connect | "Okay, going quiet." |
| is the mic on? · mic status | Tells you | "The mic is on." / "The mic is off." |

While recording, a big pulsing red **REC 2:15** shows at the top of the driving screen.
"Mic off" doesn't make the assistant deaf: it always listens for the trigger words; it just isn't recording.

> **Recording and passengers:** some US states, including California, require everyone in a private conversation to
> agree to be recorded. The assistant announces when recording starts, shows the red REC the whole time, warns you once the
> first time you turn it on, and turns recording off at the start of every drive. Tell your passengers. (Not legal advice.)

### 🖥️ Screen and the assistant itself

| Say | Does | It says |
|---|---|---|
| show the battery · hide the battery | Battery icon on screen | "Battery shown." / "Battery hidden." |
| mark that · mark it | The black box saves a clip around now (BLACKBOX.md) | "Marked." |
| sentry mode · sentry mode off · is sentry on | Sentry mode (recording parked / at home) | "Sentry mode on." / "Sentry mode off." / "Sentry mode is on." |
| quiet · be quiet | Turns the narrator off | "Going quiet." |
| talk to me · I'm back | Turns the narrator back on | "I'm back." |
| speaker volume up · louder · volume up | Its voice 10% louder (up to 100%) | "Volume 90 percent." |
| speaker volume down · softer · volume down | 10% softer (down to 10%) | "Volume 70 percent." |
| volume | Tells you | "Volume 80 percent." |
| increase mic level · mic level up | Hears you better: the USB-C mic turned up one step (up to 8x) | "Mic level 4." |
| decrease mic level · mic level down | One step less (down to 1x), if road noise sets it off | "Mic level 2." |
| mic level | Tells you | "Mic level 3." |

Volume is the narrator's own level (the narrator volume setting). openpilot's alerts aren't changed by it.

---

## Careful changes: camera offset and steer ratio

These change how the car steers, so the assistant is strict about them.

### ↔️ Camera offset (while driving)

Shifts where the car sits in the lane: **+ is left, − is right**, up to **±0.35**, read out just as the screen shows it (e.g. "minus zero point zero three" for −0.03). There's no "center", since every
mount is different; you find your own spot.

| Say | Does |
|---|---|
| move left · a bit left · scoot left | **+0.01** (left) |
| move right · a bit right · scoot right | **−0.01** (right) |
| camera offset up | **+0.01** (left) |
| camera offset down | **−0.01** (right) |
| what's the offset? · where am I | Tells you the current value, no change |

**Every change needs your hands on the wheel:**

1. *"Hey comma, move left."* → It says **"Hands on the wheel."** Nothing changes yet.
2. The screen shows **"Hold the wheel to move left"** (plus) or **"Hold the wheel to move right"** (minus) with a 5-second countdown.
3. **Hold the wheel with a light turning force** (the car's steering sensor has to feel it; resting hands aren't enough).
   - Felt → green **"Moved: +0.03"** (it says "Camera offset, plus zero point zero three"), and exactly one 0.01 step is applied.
   - Not felt in 5 s → grey **"No change"**, and it says *"No change. Hands on the wheel first."*

Only one step at a time: asking again while one is pending or settling gets *"One at a time."* At the limit:
*"That's as far as it goes."*

### 🎛️ Steer ratio (stopped only)

| Say | Does | It says |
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
- **Not sure of the number?** It asks *"Did you say 16.10?"* and only "yes" sets it.
- **Smooth:** the new ratio eases in 0.10 every quarter second, however it was changed (screen, sunnylink or voice).

The final value shows on the driving screen for a few seconds after every change (for example **CAMERA OFFSET +0.03**
or **FIXED STEER RATIO ON 16.1**).

### 🚦 Set speed (engaged only)

| Say | Does |
|---|---|
| set speed to forty five · set speed 45 | Sets openpilot's set speed to 45 (mph, or km/h with metric on) |

- **openpilot's own cruise only**, with openpilot engaged. It's set exactly as if you'd pressed the cruise buttons up or
  down to it, so openpilot speeds up or slows down to it the same smooth way. Disengaged: *"Engage openpilot first."*
  With the car's stock cruise: *"Set speed works with openpilot's own cruise only."*
- **20 to 90 mph** (30 to 145 km/h). Anything else: *"95 isn't in range. From 20 to 90."*
- **A big jump up is asked first:** more than 15 over the current set speed and it says *"Did you say 70? Say yes or
  no."* Only "yes" sets it.
- It only says *"Set speed 45."* once the car shows it. If it didn't take: *"Couldn't change the set speed."*
- The cruise buttons work as always and win over it.

### 🎯 Reset calibration (stopped and disengaged only)

The same reset as **Settings → Device → Reset Calibration**: it clears the learned camera calibration (and the learned
torque, vehicle and steering-delay values) and restarts openpilot's driving processes, so openpilot relearns them as you drive.

| Say | It says |
|---|---|
| reset calibration · recalibrate · redo the calibration | "Reset calibration? Say yes or no." |
| *(then)* yes | "Calibration reset. It relearns as you drive." |
| *(then)* no · *(or nothing for 5 s)* | "Okay, no change." / nothing changes |

- **It always asks first.** Only "yes" within 5 seconds resets; "no" or silence leaves everything as it was.
- **Disengaged only**, like the Settings button (openpilot and MADS both off): *"Disengage to reset calibration."*
- **Stopped only**, since the reset briefly restarts openpilot: *"Stop first to reset calibration."*
- **It finishes talking first.** The reset happens about 3 seconds after its answer, and only if you're still stopped
  and disengaged.

### 🎯 Restore calibration (stopped and disengaged only)

After a reset, puts back the **most recent finished calibration from your drive logs**, so you don't have to drive to
relearn it. The same as **Settings → Device → restore calibration**. Only the camera calibration; the learned steering
values relearn by themselves.

| Say | It says |
|---|---|
| restore calibration · restore my calibration | "Restore the last calibration? Say yes or no." |
| *(then)* yes | "Restoring calibration." then, a few seconds later, "Calibration restored." |
| *(none finished in the logs)* | "No calibration to restore." |

- Asks first, and only when **stopped and disengaged**, like the reset: *"Disengage to restore calibration."* /
  *"Stop first to restore calibration."*
- It looks through the drives still on the comma, newest first, and takes the last calibration of the newest one that
  had finished (calibrated, 10+ blocks). The screen shows which (date, pitch, yaw).
  Only drives in the **car you're in now** ([car profiles](../locationd/CAR_PROFILES.md)), never another car's.
- Only right if the comma **hasn't been moved** since that drive. Moved or re-mounted: reset and let it relearn.
- Over SSH: `cd /data/openpilot && python3 -m openpilot.selfdrive.locationd.restore_calibration`

---

## On screen

- **The chip**, bottom left above the clock: your trigger words (*Hey Comma* USB), *comma: plug in the mic* or *comma: setup*. It glows while listening.
- **Captions** at the bottom for everything it says.
- **REC**, **TIMER** and **MEMO** banners at the top while they're running.
- **The mic meter**, just under the brake-pressure dashes: what the USB-C mic hears while it waits for the trigger
  words (after its boost), "MIC" on the left and the mic level (*3x*) on the right. Talking normally should light about
  half; the last two dashes are red (too loud).
- **Hold-the-wheel prompt** with its countdown for camera offset changes.

## Coming later

- Narrator voice by voice ("Hey comma, voice B")
- "Hey comma, how's the drive?" (speed limit, model, temperature)
- Debug info and camera view commands
- Planted steering on/off, and "save that" to bookmark a dashcam clip

## Troubleshooting

| Problem | Try |
|---|---|
| Chip says **comma: setup** | Run the setup steps, then `voiced check`, then reboot. |
| Chip says **plug in the mic** | Check the USB-C mic; with a hub, use a powered one. |
| You have to say "Hey comma" loudly | The USB-C mic's own level is set to full when it's opened, and its sound is turned up 3x for listening. Say *"Hey comma, increase mic level"* (1-8x; too high makes road noise sound like words). |
| It hears the trigger words but not the command | Speak a little slower, keep it short, and say the keywords from the tables. |
| It answers with only a chime | Run `make_clips` once while online (again after an update that adds commands). |
| The chip shows *Hey Comma*, not your trigger words | A word isn't in the speech model's dictionary, or it's too short: pick other words. |
| Camera offset always "No change" | Give the wheel a light turning push during the 5-second countdown, not just a resting grip. |

---

The assistant is a convenience feature on a driver-assist system. **You are the driver.** Keep your eyes on the road and your
hands ready to take over.

*Hey comma is part of this fork, not an official comma.ai feature, and isn't affiliated with or endorsed by comma.ai.*
