# Right side camera: blind spot and pictures

A USB camera on the right side of the car, plugged into the comma. The comma uses it in three ways:

1. **Blinker view.** Put the right blinker on and the camera's picture fills the screen.
2. **Blind-spot warning.** YOLO watches the picture and says **"Car on your right."**
3. **Pictures.** It saves two pictures a second while driving, so the detector can be tuned to this camera's view.

## Switches (Settings → Developer)

| Switch | What it does | Now |
|---|---|---|
| side camera blind spot | the "Car on your right." warning | on |
| side camera pictures | saves the pictures | on |

The blind-spot camera itself must be on too. It is.

## When it says "Car on your right."

- **Right blinker on, at 10 mph or faster, with a car close beside or behind you:** it warns right away, once per signal.
- **Right blinker on, with a car further back in the right lane catching up to you:** the same warning. It knows the car is catching up because the car gets bigger and moves forward in the picture. Parked cars do the opposite.
- **The same car stays beside you for 5 seconds, at 25 mph or faster:** it warns once for that car. A row of parked cars doesn't count.
- **Parked, in parking lots and at slow turns:** it stays quiet.
- **A car counts once YOLO sees it twice within 1.5 seconds,** or at once when it's big and clear (right beside you). The car stays counted for 1 second after it's last seen.
- **Cars far away don't count:** across the street, or lanes over (smaller than a quarter of the picture's height).
- **At night,** when the picture is too dark for YOLO, it goes by headlights instead.
- **Your own window frame and door:** it learns where they sit in the picture while you drive at 10 mph or faster, then ignores them.

## Where the pictures go

- **On the comma:** `/data/media/0/sidecam/<date>/<time>.jpg`. They're saved only while the car is out of Park. When they pass 4 GB, or the comma runs low on space, the oldest are deleted first.
- **On this computer:** double-click **Get Side Camera Pictures** on the desktop. It copies only the new ones into **Documents\Side Camera**. The comma has to be home on Wi-Fi.

## Which camera is the right one

The comma tells cameras apart by the USB port they're plugged into, saved as `BlindspotCamPorts`. Your camera's port, 3-1.4.2, is saved as **right**:

- With only that camera plugged in, it goes with the **right** blinker.
- If you move it to another port, it's treated as the left camera until it's set again.

## Tuning

Tuned on Dec 15, 2026 from the first drive's 1,409 pictures. Replaying that drive, it warned 4 times, every time for a
real car beside you, including the merge right at 10:45. Before tuning it also warned for far-away cars and missed
that merge.
