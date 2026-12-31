# Right side camera: blind spot and pictures

A USB camera on the right side of the car, plugged into the comma. The comma uses it in three ways:

1. **Blinker view.** Put the right blinker on and the camera's picture fills the screen.
2. **Blind-spot warning, at night only.** It follows headlights beside you and says **"Car on your right."**
3. **Pictures.** It saves two pictures a second while driving, so a daytime check can be built and tested on this camera's view.

## Switches (Settings → Developer)

| Switch | What it does |
|---|---|
| side camera blind spot | the "Car on your right." warning, at night |
| side camera pictures | saves the pictures |

The blind-spot camera itself must be on too. In Cam View, the **BLIND SPOT** button on the right camera's picture is the
same switch as side camera blind spot.

## When it says "Car on your right."

Only at night, at 25 mph or faster:

- **Right blinker on, with a car beside you in the next lane:** it warns right away, once per signal.
- **A car stays beside you for 5 seconds:** it warns once for that car.

It follows headlights that keep up with you. Street lights slide back and don't count, and neither do cars two lanes over.

**It can miss a vehicle**, above all one whose headlights the camera can't see, like a truck alongside. Silence never means
the lane is clear: always check your mirror and shoulder.

**By day nothing is checked.** YOLO did that until Dec 31, 2026, and was taken out: it rested while the big model was on. A
daytime check without it needs daytime recordings first.

## Where the pictures go

- **On the comma:** `/data/media/0/sidecam/<date>/<time>.jpg`. They're saved only while the car is out of Park. When they pass 4 GB, or the comma runs low on space, the oldest are deleted first.
- **On this computer:** double-click **Get Side Camera Pictures** on the desktop. It copies only the new ones into **Documents\Side Camera**. The comma has to be home on Wi-Fi.

## Which camera is the right one

The comma tells cameras apart by the USB port they're plugged into, saved as `BlindspotCamPorts`. Your camera's port, 3-1.4.2, is saved as **right**:

- With only that camera plugged in, it goes with the **right** blinker.
- If you move it to another port, it's treated as the left camera until it's set again.

## Tuning

Tuned on two wet night drives, Dec 30 and 31, 2026. On the first, 20 of the 22 cars it counted were in the next lane. The
lane check depends on where the camera is mounted, so moving the camera means tuning it again.
