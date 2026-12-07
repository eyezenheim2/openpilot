"""The "new car" popup: the first time the comma is in a car it hasn't seen (car_profiles.py), once, while parked.

car_profilesd starts that car fresh (calibration reset for it) and sets CarProfileNotice to the car's name; this shows
it once and clears it. After that car has calibrated, it's remembered: nothing more to do.
"""
import time

CHECK_S = 1.0
NAME_CHARS = 20
_next = 0.0


def text(label: str) -> tuple[str, str]:
  """(title, description) for the popup: the dialog's lines are set by hand (no wrapping)."""
  name = (label or "this car").split(" …")[0][:NAME_CHARS]
  return "new car", f"{name}\ncalibration reset.\ndrive a few minutes,\nthen it's remembered"


def take(params) -> tuple[str, str] | None:
  """The popup's text if car_profilesd left one; clears it so it shows once."""
  label = params.get("CarProfileNotice")
  if not label:
    return None
  params.remove("CarProfileNotice")
  return text(label if isinstance(label, str) else label.decode())


def check() -> None:
  """Called every frame from the UI loop; looks once a second."""
  global _next
  now = time.monotonic()
  if now < _next:
    return
  _next = now + CHECK_S
  from openpilot.selfdrive.ui.ui_state import ui_state
  popup = take(ui_state.params)
  if popup is None:
    return
  from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialog
  from openpilot.system.ui.lib.application import gui_app
  gui_app.push_widget(BigDialog(*popup))
