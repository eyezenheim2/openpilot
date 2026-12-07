"""A blinking red light on the comma's screen while it's recording at home or someone's watching it live, so people
around the car can tell (like a camera's recording light; the comma has no LED of its own for this).

On while (at home, no car ignition):
  - sentry records (smart camera mode, sentry on), or the selfie view's record button is on
  - comma connect's live view is open (IsLiveStreaming), or it's streaming to YouTube (GoLive, go_live.py)
Not on a drive: openpilot always records then, and the screen is the driving view.

While the screen is in use: a small blinking red dot (and LIVE when someone's watching) in the top right corner.
When the screen would go to sleep (no taps for a while): it stays on, black, with only a big blinking red light, so the
light keeps showing; that costs a little power (a black screen, low brightness). A tap brings the video back.
"""
import math
import time

import raylib_nb as rl

from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget

RED = rl.Color(255, 30, 30, 255)
BLINK_HZ = 1.0  # on half a second, off half a second
LIGHT_BRIGHTNESS = 35  # % at most while only the light shows: visible at night through the windshield, less power


def recording(ui) -> bool:
  if not ui.smart_camera_mode:
    return False
  selfie = ui.selfie_cam_param or ui.smart_camera_view == 2
  return ui.selfie_recording if selfie else ui.sentry_param


def live(ui) -> bool:
  """Someone can watch: connect's live view open, or on YouTube."""
  return bool(getattr(ui, "live_streaming", False)) or bool(getattr(ui, "go_live_param", False) and ui.smart_camera_mode)


def active(ui) -> bool:
  """Recording at home, or watched live (never with the car's ignition on)."""
  if ui.ignition:
    return False
  return recording(ui) or (live(ui) and not ui.in_car)


def lit(now: float | None = None) -> bool:
  now = time.monotonic() if now is None else now
  return (now * BLINK_HZ) % 1.0 < 0.5


def label(ui) -> str:
  on_air, rec = live(ui), recording(ui)
  return "REC · LIVE" if rec and on_air else "LIVE" if on_air else "REC"


def draw_corner(ui, width: float) -> None:
  """The small light in the top right while the screen's in use."""
  now = time.monotonic()
  cx, cy = width - 26, 26
  if lit(now):
    pulse = 0.5 + 0.5 * math.sin(now * 2 * math.pi * BLINK_HZ)
    rl.draw_circle(int(cx), int(cy), 14 + 4 * pulse, rl.Color(255, 30, 30, int(70 * pulse)))
    rl.draw_circle(int(cx), int(cy), 11, RED)
  if live(ui):
    font = gui_app.font(FontWeight.BOLD)
    tw = measure_text_cached(font, "LIVE", 20, 0).x
    rl.draw_text_ex(font, "LIVE", rl.Vector2(cx - 20 - tw, cy - 10), 20, 0, rl.WHITE)


class RecLightScreen(Widget):
  """The screen when it would otherwise sleep: black, a big blinking red light and REC / LIVE. A tap closes it."""
  def __init__(self, ui, on_tap):
    super().__init__()
    self._ui, self._on_tap = ui, on_tap
    self.set_rect(rl.Rectangle(0, 0, gui_app.width, gui_app.height))

  @property
  def covers_screen(self) -> bool:
    return True  # nothing under it is drawn (or tapped)

  def _handle_mouse_release(self, mouse_pos):
    self._on_tap()
    return super()._handle_mouse_release(mouse_pos)

  def _render(self, rect: rl.Rectangle):
    rl.draw_rectangle_rec(rect, rl.BLACK)
    now = time.monotonic()
    r = min(rect.width, rect.height) * 0.22
    cx, cy = rect.x + rect.width / 2, rect.y + rect.height / 2 - r * 0.25
    if lit(now):
      rl.draw_circle(int(cx), int(cy), r * 1.35, rl.Color(255, 30, 30, 60))
      rl.draw_circle(int(cx), int(cy), r, RED)
    font = gui_app.font(FontWeight.BOLD)
    text, size = label(self._ui), max(20, int(r * 0.45))
    tw = measure_text_cached(font, text, size, 0).x
    rl.draw_text_ex(font, text, rl.Vector2(cx - tw / 2, cy + r * 1.45), size, 0, rl.Color(255, 255, 255, 200))
