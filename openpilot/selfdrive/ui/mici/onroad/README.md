# Car battery icon (comma 4 driving screen)

A small car-battery icon at the top right of the driving screen, left of the comma's temperature. It shows the
car's 12 V battery as read by the panda (`pandaStates[0].voltage`).

## What it shows

The icon is a white box with two terminal posts that fills up like a phone battery. No number is shown.

- **How full:** empty at 11.8 V, full at 12.7 V. With the engine running the alternator holds it around
  13.5–14.5 V, so it shows full.
- **Colour:**

  | Colour | Voltage       | Meaning                    |
  |--------|---------------|----------------------------|
  | green  | 12.4 V and up | fine                       |
  | orange | 12.0–12.4 V   | low                        |
  | red    | below 12.0 V  | weak / not charging        |

- A low reading while driving means the charging isn't keeping up. A low one at a stop (engine off) means a weak
  battery.
- It only draws with a sane reading (6–20 V), so nothing shows before the panda is up.

## Showing and hiding it

There are three ways to show or hide it, and all of them change the same setting (`ShowBatteryBadge`, on by
default, kept in backups). Change it in one place and the others follow.

1. **Tap the screen:** while driving, tap the top right corner of the driving screen, where the temperature and the
   battery sit, to show it. Tap there again to hide it. It changes right away. A tap anywhere else does what it did
   before (opens the camera-offset bar; a tap on the speed mutes the narrator).
2. **On the comma:** Settings → Developer → **car battery icon**.
3. **In sunnylink:** Developer page → Blind-Spot Camera section (after the dashcam settings) → **Car Battery Icon**.

A change made in settings or sunnylink shows up on the driving screen within about a second.

## Files

| File | What it does |
|------|--------------|
| `battery_badge.py` | Draws the icon, reads the setting once a second, holds the corner tap zone (`tap_rect`) and `toggle()` |
| `augmented_road_view.py` | Places the icon left of the temperature and sends corner taps to `toggle()` |
| `../layouts/settings/developer.py` | The "car battery icon" switch on the comma |
| `openpilot/common/params_keys.h` | The `ShowBatteryBadge` setting (persistent, backed up, default on) |
| `openpilot/sunnypilot/sunnylink/settings_ui_src/pages/developer.yaml` | The sunnylink switch. Run `tools/compile_settings_ui.py` after editing to rebuild `settings_ui.json` |

## Notes

- The icon draws only rectangles: `raylib_nb` has no `draw_triangle`, and calling it crashed the UI.
- The icon is only on the custom driving view, not the stock sunnypilot one.
- The tap was checked only to load, not tried on a comma screen yet.

## Changes

1. `16a0ac6`: car battery icon and its on/off switch on the comma (on by default).
2. `2057889`: the same switch added to sunnylink's Developer page.
3. `156c5d8`: tap the top right corner to show or hide it.
