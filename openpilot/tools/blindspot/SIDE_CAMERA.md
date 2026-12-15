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

- **Right blinker on, at 15 mph or faster, with a car there:** it warns right away, once per signal.
- **A car stays beside you for 5 seconds, at 25 mph or faster:** it warns once for that car.
- **Parked, in parking lots and at slow turns:** it stays quiet.
- **A car counts once YOLO sees it twice within 1.5 seconds.** A single glimpse can be a mistake. The car stays counted for 1 second after it's last seen.
- **At night,** when the picture is too dark for YOLO, it goes by headlights instead.
- **Your own window frame and door:** it learns where they sit in the picture while you drive at 10 mph or faster, then ignores them.

## Where the pictures go

- **On the comma:** `/data/media/0/sidecam/<date>/<time>.jpg`. They're saved only while the car is out of Park. When they pass 4 GB, or the comma runs low on space, the oldest are deleted first.
- **On this computer:** double-click **Get Side Camera Pictures** on the desktop. It copies only the new ones into **Documents\Side Camera**. The comma has to be home on Wi-Fi.

## Which camera is the right one

The comma tells cameras apart by the USB port they're plugged into, saved as `BlindspotCamPorts`. Your camera's port, 3-1.4.2, is saved as **right**:

- With only that camera plugged in, it goes with the **right** blinker.
- If you move it to another port, it's treated as the left camera until it's set again.

## Still to do

- **Tune the detector to your camera's view.** Right now it looks at the whole picture, and the smallest car size it accepts is a guess. After a drive, copy the pictures, and I'll set the right part of the picture and the right car size.
