# Teaching openpilot to see stop signs

Branch: [`planted_steering2_yolo`](https://github.com/eyezenheim2/openpilot/tree/planted_steering2_yolo) ·
openpilot (sunnypilot) on a comma four

> Experimental. The driver is always in charge.

## The problem

On a lot of cars, the stock camera reads speed limit signs, but never tells openpilot about stop signs. This is for
those cars. openpilot's driving model already slows down for stop signs on its own, but it likes to roll through them.

## The idea: give the comma its own eyes

The comma runs **YOLO**, a small object detector (YOLOX-Nano), right on the device, on its own road cameras, a few
times every second. When YOLO sees a stop sign that's close and clear enough, in more than one look, it counts it as
confirmed.

## The cameras take turns

- The comma's **narrow** and **wide** road cameras take turns, one look at a time, so it costs no more than watching
  one camera.
- Whichever camera spots a sign first keeps watching until it's sure, then they go back to taking turns.
- An external **USB front camera** can take over the looking when one is plugged in.

## The stop

1. openpilot's driving model starts slowing down for the sign.
2. YOLO confirms it's a stop sign.
3. Stop-line assist turns the rolling stop into a **full stop** a few metres before the line, holds for a moment,
   then lets the model drive on.

YOLO never starts a stop on its own. It only confirms a stop the driving model already plans, and it only ever adds
braking. Pressing the gas or disengaging cancels it.

## Turning it on

- On the comma: Settings → Developer → **yolo stop signs**. In sunnylink: Developer → **YOLO Stop Signs**.
- It needs Experimental Mode and stop-line assist, and works with the small driving model only.
- Setup steps and all the details are in [selfdrive/dashcam/YOLO.md](openpilot/selfdrive/dashcam/YOLO.md).
