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

There are four ways to show or hide it, and all of them change the same setting (`ShowBatteryBadge`, on by
default, kept in backups). Change it in one place and the others follow.

1. **Tap the screen:** while driving, tap the top right corner of the driving screen, where the temperature and the
   battery sit, to show it. Tap there again to hide it. It changes right away. A tap anywhere else does what it did
   before (opens the camera-offset bar; a tap on the speed mutes the narrator).
2. **Knock on the comma:** while driving, knock twice on the comma, gently, like on a door (knock-knock, about a
   quarter to half a second apart). It shows the icon; two more knocks hide it. The comma's motion sensor
   (accelerometer) picks it up (`selfdrive/locationd/knockd.py`). It only counts when the comma was steady just
   before and just after, so a bump, a pothole or one knock doesn't flip it. On a rough road the knocks may not count
   either: knock again on smoother road, or tap the corner.
3. **On the comma:** Settings → Developer → **car battery icon**.
4. **In sunnylink:** Developer page → Blind-Spot Camera section (after the dashcam settings) → **Car Battery Icon**.

A knock, or a change made in settings or sunnylink, shows up on the driving screen within about a third of a
second.

## Files

| File | What it does |
|------|--------------|
| `battery_badge.py` | Draws the icon, reads the setting once a second, holds the corner tap zone (`tap_rect`) and `toggle()` |
| `../../../locationd/knockd.py` | Hears the double knock in the accelerometer and flips the setting (runs while driving) |
| `../../../locationd/tests/test_knockd.py` | Double knocks count; single or triple knocks, bumps, potholes and rough roads don't |
| `augmented_road_view.py` | Places the icon left of the temperature and sends corner taps to `toggle()` |
| `../layouts/settings/developer.py` | The "car battery icon" switch on the comma |
| `openpilot/common/params_keys.h` | The `ShowBatteryBadge` setting (persistent, backed up, default on) |
| `openpilot/sunnypilot/sunnylink/settings_ui_src/pages/developer.yaml` | The sunnylink switch. Run `tools/compile_settings_ui.py` after editing to rebuild `settings_ui.json` |

## Notes

- The icon draws only rectangles: `raylib_nb` has no `draw_triangle`, and calling it crashed the UI.
- The icon is only on the custom driving view, not the stock sunnypilot one.
- The tap and the knock were checked only in code and tests, not tried on the comma yet. How hard a "gentle" knock
  reads on the magnetic mount is a guess (`KNOCK_G`, 0.25 g, in `knockd.py`): if gentle knocks don't count, lower
  it; if bumps flip the icon, raise it.

## Changes

1. Car battery icon and its on/off switch on the comma (on by default).
2. The same switch added to sunnylink's Developer page.
3. Tap the top right corner to show or hide it.
4. Knock twice on the comma to show or hide it.
