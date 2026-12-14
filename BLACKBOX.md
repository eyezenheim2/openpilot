# Black box

One recorder for troubleshooting a drive: everything around every moment worth a look, in one place.
Code: [blackbox.py](openpilot/selfdrive/blackbox/blackbox.py). All recorders: [RECORDERS.md](RECORDERS.md).

## What it saves

Whenever something happens, a **clip from 10 seconds before to 10 seconds after** (longer if more happens, at most
60 s), 20 times a second.

**Triggers**
- You take over: gas, brake, a push on the wheel, or openpilot disengaging
- You say **"Hey comma, mark that"** (she answers "Marked."). Use it for anything that felt off.
- A hard brake (2.5 m/s²), a hard pull (2 m/s²), or the wheel jerking on its own
- Speed Lock starting or ending, openpilot stopping the car
- An alert asking you to act ("Take control" and the like)
- **Past the stop point:** the car stops (or rolls on, the stop still planned) more than 3 m past where the model
  planned to stop, judged from 15 m out. It's the model's own stop point: the comma can't see the painted line.
- **On a lane line:** a side of the car on a lane line for 0.3 s, openpilot steering, no turn signal, above 25 mph.
- **Steering at its limit:** openpilot using all the steering force it's allowed for over a second, no hands on the
  wheel. Those bends are beyond what it may do (the limit stays as it is, for safety).

Each kind counts at most once every 15 s (a mark always counts).

**In each clip:** speed, acceleration, gas, brake, engaged, wheel angle and rate, your force on the wheel, the model's
wheel angle and the one actually steered to (Steer Hold), the steering sent, what the model asked for and what was sent
(stop-line assist and Speed Lock), the model's planned stop and slowest speed, the car ahead, the set speed, Speed
Lock's speed, turn signals; and once per clip: the model, Experimental mode, Planted steering, stop-line assist, GPS,
heading, road name, speed limit.

Added Dec 14 2026:
- **Road photos:** a photo from the wide road camera when the clip starts and at each takeover (gas, brake, a push on
  the wheel, disengaging), up to 4 a clip. They go to Google Drive next to the clip (HH-MM-SS_1.jpg, _2.jpg, ...),
  stay on the comma in /data/media/0/blackbox/photos/YYYY-MM-DD/ (30 days), and aren't in the qlog (too big).
- **Lane:** the gap from each side of the car to its lane line (0 or less: on it).
- **Steering at its limit** (yes/no).
- **The YOLO detector:** a stop sign's score and people / bicycles / motorcycles ahead. Empty unless the **yolo stop
  sign** switch is on.
- **The car's own radar:** the nearest object ahead (distance, side offset, moving / stopped / oncoming code, a kind
  code not decoded yet), how many it sees, and its raw object messages 5 times a second, to finish decoding them.

## Where it goes

- **comma connect:** each clip is written into that minute's drive log (qlog), which the comma uploads on its own
  whenever it has internet (Wi-Fi, hotspot or its own data). The "Ask AI" prompt's qlog links carry the clips.
- **Google Drive:** each clip as its own file, `Comma-Blackbox/YYYY-MM-DD/HH-MM-SS.json` (and its photos), right after
  it's saved.
  Uses the dashcam's Google Drive sign-in and its **google drive** switch (off: nothing goes up). With no internet,
  clips wait on the comma (`/data/media/0/blackbox/outbox`). Once you park, `blackbox_syncd` sends them up as soon as
  the comma has internet (home Wi-Fi), and tries again every minute while any wait. (Before Dec 14 they only went up
  while driving, which on the road usually meant never.)
  With Google Drive for desktop on your PC, Claude can read them there: "how's my drive today?"
- **On the comma:** `/data/media/0/blackbox/YYYY-MM-DD.jsonl`, one clip a line, the last 30 days.

## The icon

Top right of the driving screen, left of Wi-Fi: a small box.

| Looks | Means |
|---|---|
| Grey box | Watching |
| White box, red dot | Saving a clip |
| Amber box (3 s) | Your "mark that" was heard |

No box: the black box isn't running.

## Reading clips

On the comma (SSH, `cd /data/openpilot`):

```
python3 -m openpilot.selfdrive.blackbox.blackbox                  today's clips
python3 -m openpilot.selfdrive.blackbox.blackbox 2026-12-14 3     clip 3 of that day in detail
python3 -m openpilot.selfdrive.blackbox.blackbox qlog.zst         the clips in a qlog from comma connect
```

In a qlog the clips are `blackBox` messages (zlib-compressed JSON). Read them with **this branch's** `cereal`:
upstream openpilot calls the same slot `customReserved11` and can't see inside it.
