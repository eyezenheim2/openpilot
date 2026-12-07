# Stella: voice commands for the comma

Talk to the comma Alexa-style: **"Stella, …"**. Stella does what you ask and answers in the narrator's voice.
Version 1 is built: `stellad.py` (listening and commands), `intents.py` (what she was asked), `cabin.py`
(the cabin recording for the overlay videos), micd (the USB-C mic first) and `selfdrive/ui/mici/onroad/stella_overlay.py`.

## Setup (once, on the comma, while it's online)

```bash
pip install vosk
mkdir -p /data/stella && cd /data/stella
curl -LO https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip && unzip -q vosk-model-small-en-us-0.15.zip && rm vosk-model-small-en-us-0.15.zip
cd /data/openpilot && python3 -m openpilot.selfdrive.stella.stellad check
```
`check` says whether the model is there and whether it knows all of Stella's words (her name included). Then reboot.
(No `unzip` on the comma? `python3 -m zipfile -e vosk-model-small-en-us-0.15.zip .` does the same.)

Her voice (once, online): `cd /data/openpilot && python3 -m openpilot.selfdrive.stella.make_clips` makes a narrator
clip of every line she says, in all four voices (Piper's LibriTTS voice, fetched into /data/stella/piper). Until then
she answers with a chime and her caption.
Until the setup is done her chip reads **"Stella: setup"** and nothing listens.

## What version 1 does and doesn't do yet
- **Does:** everything in sections 3–5 except the "maybe later" ones; the chip (USB / INT), her captions, the big REC with
  its timer, the hold-the-wheel prompt with its countdown, the recording warning once, the Stella toggle (Settings →
  Device, and sunnylink), the cabin's sound in the overlay videos, and micd on Stella's USB-C mic (the built-in mic off by default).
- **Her voice:** every reply is a narrator line (stellad.LINES, plus the narrator's number clips); `make_clips.py`
  makes the missing ones on the comma (section 7). A line still without its clip is a chime, the numbers, and her caption.
- **Where she shows:** her chip at the bottom left, just over the analog clock (clear of the speed), her captions at the bottom.
- **The big box:** steer ratio results (status, range, a new value, refusals) and the camera offset's status show in
  the same big box as the camera offset's result: green for a value or a change, grey when refused.
- **Not yet:** voice A–D, "how's the drive?", debug and camera-view commands, the small REC dot on the home screen.
- **The dashcam's mic:** with the car on, micd has the USB-C mic, so the front camera's videos take their sound from
  micd (the same samples) instead of their own `arecord`; with the car off (sentry) `arecord` as before.
- **Hands on the wheel** is read from the car's "steering pressed": a light turning force, as when nudging the wheel.

---

## 1. The mic

| | |
|---|---|
| **Mic** | The Type-C microphone (USB). It shows as device 1, "Type-C Microphone: USB Audio (hw:1,0)", 44.1 kHz. |
| **Tested** | It works. Taps show up as sharp clicks (1–8 kHz) and your voice as 60–1000 Hz. Room hiss is about -47 dB, and the level is low: the peak was about 7% of full scale. |
| **To fix first** | micd (openpilot's mic process) records from the **default** input, which is near-silent, not the Type-C mic. It has to be pointed at the Type-C mic, so Stella and comma connect's audio both hear it. |
| **Which mic** | **Stella is the external mic.** With the **Stella toggle on** and the **USB-C mic plugged in**, micd uses it, for Stella, comma connect's audio (when that's on) and openpilot's sound level. Otherwise the comma's **built-in mic**, only if its own **"built-in mic" setting** is on, which is **off by default**. Otherwise no mic at all. Toggles and plugging in or out switch over within a few seconds. Stella **never** listens through the built-in mic. |
| **When it runs** | In the car only, while micd runs. |

### The two toggles (Settings → Device, and sunnylink)
- **"Stella (external mic)"** (StellaEnabled, on by default): Stella listens through the **USB-C mic** while it's
  plugged in. Her chip reads **"Stella USB"**, or **"Stella: plug in the mic"** without it. Off: the USB-C mic is left
  alone and nothing listens for her.
- **"Built-in mic"** (BuiltinMic, **off by default**): the comma's own mic, used only when Stella's USB-C mic isn't.
  With it off (and no USB-C mic in use) openpilot has no sound level, so **alerts don't get louder in a noisy cabin**:
  they stay at their volume floor (AlertVolumeFloor, 30% by default). Yours has tape over it anyway.
- "Record & upload mic audio" (RecordAudio) stays separate: it saves whatever mic micd uses for comma connect.

### Recording notice (California and other all-party consent states)
California requires **everyone** in a private conversation to agree to be recorded (Penal Code § 632, all-party
consent). Passengers' talk in the car can count. This applies to **recording** (the mic setting, RecordAudio, uploaded
to comma connect), not to Stella's listening, which saves nothing.
1. **Spoken notice every time recording starts**, so passengers hear it: "Mic's on. I'm recording the cabin."
2. **A red recording icon** on the home and driving screens the whole time recording is on.
3. **A one-time warning** the first time the mic is turned on (by voice, tap or settings), with an OK:
   "California and some other states require everyone in the car to agree to be recorded. Tell your passengers."
4. **Recording off at the start of every drive**: it has to be turned on each drive, never left on by accident.

(This is a design note, not legal advice.)

### Recognition (on the comma, no cloud)
- **Vosk**, an offline speech recognizer: a one-time `pip install vosk` plus a ~40 MB English model, downloaded once while the comma is online.
- **It only knows Stella's phrases.** The radio or conversation can't trigger anything, and it's light on the CPU while openpilot drives.
- **Nothing is saved**: audio is heard, matched and dropped. Only the command it understood is logged.

### "Mic off" doesn't make Stella deaf
To hear "Stella, mic on", the listener always listens. **Mic off** means **not recording or uploading** the drive's audio (the
`RecordAudio` setting), not that Stella stops listening.

---

### Cabin voice in the overlay videos: only when you tell Stella
- **Nothing is recorded into the overlay videos until you tell Stella.** Every drive starts with it off.
- **"Stella, record"** · "start recording" · "record this" → from that minute on, the cabin audio is saved per minute
  next to each minute's video, from the USB-C mic.
  Stella: **"Recording the cabin."**, and a **big recording icon** shows (below).
- **"Stella, stop recording"** · "stop" · "that's enough" → it stops. Stella: **"Recording stopped."**
  Tapping the red icon also stops it, but it never starts without Stella.
- **The big recording icon**, on the driving screen the whole time it records:
  - a **large red dot that pulses** with **"REC"** beside it, at the top of the screen, readable at a glance
  - **the time recorded so far** under it (for example "REC 2:15")
  - the same red dot, smaller, on the home screen
  - gone the moment recording stops
- The qcamera overlay videos mix **your voice and the narrator's** into one audio track, only for the minutes you
  recorded. Other minutes have the narrator alone, as now.
- The recording notice above applies: the spoken notice, the red icon, the one-time warning, and off at every drive's start.

---

## 2. How talking to Stella works

1. **"Stella"**: she must hear her name first, every time. A soft chime plays and the mic icon glows for about 4 s.
2. **The command, in your own words**: she picks out **keywords** (mic + on, experimental, move + left …).
   - Filler words don't matter ("please", "the", "can you"), word order doesn't matter much, and synonyms count
     (mic / microphone / recording; on / start / enable; off / stop / mute / kill).
3. **She answers** with a short narrator line, under 2 s, and a caption on screen.
4. **Not sure, or the words conflict** (both "on" and "off") → nothing changes: "Sorry, say that again?"
5. **Name but no command** within the 4 s → silence, nothing changes.

---

## 3. The phrases (version 1)

Everything here takes effect **live, with no reboot**. Before building, each one is checked to really apply mid-drive.
Any that only change after a restart get made live or are dropped.

### Recording
| Say "Stella, …" | Does | Stella says |
|---|---|---|
| record · start recording · record this | Records the cabin into the overlay videos, from now on (only ever started by voice) | "Recording the cabin." |
| mic on · turn on the mic | Also records the drive's audio for comma connect (RecordAudio on) | "Mic's on. I'm recording the cabin." |
| stop recording · that's enough | Stops recording the cabin into the overlay videos | "Recording stopped." |
| mic off · turn off the mic · mute | Stops recording the drive's audio for comma connect | "Okay, going quiet." |
| is the mic on? · mic status | Status only | "The mic is on." / "The mic is off." |

### Driving
| Say "Stella, …" | Does | Stella says |
|---|---|---|
| experimental mode on · go experimental | Experimental | "Experimental mode on." |
| chill mode · experimental off | Chill | "Chill mode." |
| follow closer · tighter follow | Follow distance shorter | "Closer follow." |
| give more room · back off · farther follow | Follow distance longer | "Farther follow." |
| stop line assist on / off | StopLineAssist | "Stop line assist on." / "…off." |
| rolling stops on / off | CaliforniaStop | "Rolling stops." / "Full stops at signs." |
| match Fairy Tale on / off | Stop reference matching | "Matching Fairy Tale." / "Own stops." |
| green light alert on / off | GreenLightAlert | "Green light alerts on." / "…off." |
| lead car alert on / off | LeadDepartAlert | "Lead car alerts on." / "…off." |

### Screen
| Say "Stella, …" | Does | Stella says |
|---|---|---|
| show the battery / hide the battery | Battery icon | "Battery shown." / "Battery hidden." |
| show debug / hide debug | ShowDebugInfo | "Debug on." / "Debug off." |
| rear camera · side cameras · front camera · cameras off | BlindspotCamView | "Rear camera." … |

### Timer
| Say "Stella, …" | Does | Stella says |
|---|---|---|
| set a timer for ten minutes · timer forty five seconds · timer an hour · timer one and a half hours | Starts the timer (up to 160 minutes; a number alone is minutes; a new one replaces the old) | "Timer set for 10 minutes." |
| how much time is left · what's the timer | Status | "5 minutes left." |
| cancel the timer · stop the timer | Stops it | "Timer cancelled." |
| (when it's up) | Chime, the big box "Timer done" | "Timer done." |

While it runs, a **big countdown** ("TIMER 9:05") sits at the top of the driving screen. It lives in stellad, so it
ends if the car is turned off.

### Voice memos
| Say "Stella, …" | Does | Stella says |
|---|---|---|
| take a memo · voice memo · record a memo · new note | Chime, then records you (the USB-C mic) until 3 s of quiet once you've talked (8 s to start), up to 2 minutes; a big pulsing "MEMO 0:12" while it records | "Memo saved." (or "Nothing to save." if you said nothing) |
| play my memo · play the last memo | Plays the newest memo through the narrator | — |
| delete my memo | Deletes the newest memo | "Memo deleted." |
| cancel the memo | Stops one being recorded, nothing kept | "Memo cancelled." |

Memos are in /data/stella/memos (memo_YYYYMMDD_HHMMSS.wav, 16 kHz), kept until deleted.

### Stella herself
| Say "Stella, …" | Does | Stella says |
|---|---|---|
| quiet · be quiet | Narrator off (QuietMode) | "Going quiet." |
| talk to me · I'm back | Narrator on | "I'm back." |
| voice A / B / C / D | Narrator voice | Answers in the new voice |
| how's the drive? | Status: speed limit, model, temperature | e.g. "Speed limit 45. Fairy Tale. 68 degrees." |

---

## 4. Camera offset (careful changes)

The camera offset shifts where the car sits in the lane: **+ = left, − = right**, range **±35 cm**.
There's **no "center"**: every mount is different, so zero isn't anyone's real center. You find your own spot.

| Say "Stella, …" | Does | Stella says |
|---|---|---|
| move left · a bit left · scoot left | **+1 cm** | "Hands on the wheel." … "Three centimeters left." |
| move right · a bit right · scoot right | **−1 cm** | "Hands on the wheel." … "One centimeter left." |
| what's the offset? | Status only, no hands needed | "Two centimeters left." |

### Every change goes like this
1. "Stella, move left."
2. Stella: **"Hands on the wheel."** Nothing changes yet.
3. The driving screen shows **"Hold the wheel to move left 1 cm"**, with a **5-second countdown**. The message stays up the whole time.
4. **You hold the wheel with a slight turning force**, picked up by the car's steering sensor.
   - **Force detected** → the message turns green, **"Moved: 3 cm left"** → exactly **one 1 cm step** is applied.
   - **No force within 5 s** → the message turns grey, **"No change"** → "No change. Hands on the wheel first."

### Rules
- **One value at a time**: never more than 1 cm per command, never a second step before this one is done.
- **Force on the wheel is required before any change.** Resting hands aren't enough; a light turning force is.
  The force that counts is tuned in your car (logged during testing), so a natural grip works and a road bump doesn't.
- **A new command while one is waiting or settling** (about 2 s) → refused: "One at a time."
- **At ±35 cm** → "That's as far as it goes."
- The on-screen tap bar keeps working and shows the new value.

---

## 5. Steer ratio (careful changes)

The steer ratio can be changed on screen **at a standstill, engaged or not** (the car on).
Voice keeps that rule and **one value per command**. **No hands on the wheel needed**: the car is standing still,
so a change can't move it. While driving, Stella refuses with a warning instead.

### The list of values
The allowed values run from **min to max in steps of 0.10**, around the ratio openpilot has **learned** for your car:
- **min** = 75% of the learned ratio
- **max** = 125% of it, never above 23.33
- every value in between, in 0.10 steps

Example, with a learned ratio of 15.30: **11.50, 11.60, 11.70 … 16.00, 16.10, 16.20 … 19.00, 19.10**
(77 values). Stella works the list out from your car's learned ratio when fixed steer ratio is switched on,
and keeps it until it's switched off.

### Phrases
| Say "Stella, …" | Does | Stella says |
|---|---|---|
| fixed steer ratio on / off | Use a fixed ratio (starts at the learned one) / back to learned | "Fixed steer ratio, 15.30." / "Learned steer ratio." |
| **change steer ratio to 16.10** · steer ratio 16.10 · set steer ratio sixteen point one | **Sets that value from the list** | "Steer ratio 16.10." |
| steering tighter · ratio down | **−0.10** (the next value down the list) | "Steer ratio 15.20." |
| steering looser · ratio up | **+0.10** (the next value up the list) | "Steer ratio 15.40." |
| what's the steer ratio? | Status only | "Steer ratio 16.10, fixed." |
| what's the steer ratio range? | Status only | "From 11.50 to 19.10." |

Numbers can be said like "sixteen point one", "sixteen point one zero" or "sixteen ten".

### Every change goes like this
1. "Stella, change steer ratio to 16.10."
2. Checks, in order:
   - **Driving (moving)** → a **warning** on the driving screen, **"Steer ratio can't be changed while driving"**,
     and Stella says **"Can't change the steer ratio while driving. Stop first."** Nothing changes.
   - **Not on the list** (outside min–max) → "16.10 isn't in range. From 11.50 to 19.10." Nothing changes.
   - **Heard a number she isn't sure of** → "Did you say 16.10?", and "yes" sets it, "no" or silence doesn't.
3. All good → **set** → "Steer ratio 16.10.", and the screen shows **"Steer ratio 16.10"**. controlsd eases it in
   **one value at a time** (0.10 every 0.25 s), so 15.30 → 16.10 takes 2 s, and every change is smooth, whatever it
   comes from (the screen, sunnylink, Stella, or fixed ↔ learned).

### Rules
- **Only at a standstill** (engaged or not), like the screen control. Asking while driving gets the warning, never a change.
- **One value per command**: one value from the list, or one 0.10 step.
- **No hands-on-the-wheel check**: the car is standing still. (The camera offset still needs one, since it changes while driving.)
- **Only values on the list**, so never outside 75–125% of the learned ratio or above 23.33.

---

## 5b. The final result on screen (camera offset and steer ratio)

Every change shows its **final value** on the driving screen, in the same bar as the on-screen control, for about 3 s:
- camera offset: **"CAMERA OFFSET +0.03"** (3 cm left), the value it ends at, not the one it's passing through
- steer ratio: **"FIXED STEER RATIO ON 16.1"**, the final value right away, while controlsd eases the steering into it
  0.1 at a time behind the scenes
- refused changes show why instead ("Can't change the steer ratio while driving", "No change"), and the value stays

---

## 6. Maybe later
- **Volume**: "Stella, louder / softer"
- **Planted steering**: "Stella, planted on / off"
- **Bookmark**: "Stella, save that" (marks the last minute for the dashcam)

---

## 7. Narrator lines (done)

Every line Stella says is in `stellad.LINES`; numbers and "point" come from the narrator's existing clips.
`make_clips.py` (run on the comma, online) makes each missing line in all four voices with Piper's LibriTTS voice, the
same speakers as the narrator (narration_text.VOICES), 22050 Hz mono, ends trimmed, the narrator's peak level.
Clips already there are kept; `--force` remakes them. New lines: add them to LINES and run it again.

---

## 8. Build order
1. micd: the USB-C mic while Stella is on; the built-in mic only with its own setting (off by default); switching live.
2. Stella's listener: the wake word plus keyword matching (Vosk, offline), with the Stella toggle, on the USB-C mic only.
3. Recording commands plus the mic icon on the home and driving screens (tap the icon to toggle too), with the
   recording notice: spoken notice, red icon, one-time warning, off at the start of every drive.
4. Driving, screen and "Stella herself" commands.
5. Camera offset (hold-the-wheel check, force threshold tuned in your car) and steer ratio (the value list, said
   numbers, standstill only with a warning while driving).
6. Test drive: log what Stella heard and matched, and the wheel force, then tune.
