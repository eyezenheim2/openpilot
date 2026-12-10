"""The auto restore calibration popup (car_profiles.py): "calibrating, looking for a backup", then "backup found",
then "calibration restored" (or "no backup found"), then it closes by itself. Nothing to tap.

car_profilesd writes CalibrationRestoreNotice as it goes: {"id", "state": "looking" | "found" | "restored" | "none",
"source": "saved car" | "drive logs", "label": the car's name}. A step can finish in under a second, so each one stays
up at least STEP_MIN_S before the next is shown; the last one stays DONE_S (NONE_S for "no backup found").
"""
import time

CHECK_S = 0.5
STEP_MIN_S = 2.0
DONE_S = 4.0
NONE_S = 6.0
NAME_CHARS = 20
PARAM = "CalibrationRestoreNotice"

ORDER = ("looking", "found", "restored")  # "none" can follow "looking" in place of "found"

# the card (mici GreyBigButton, 476x180) fits the title and two 36 px lines under it
LOOKING = ("calibrating", "looking for your\nsaved calibration…")


def text(state: str, source: str = "", name: str = "") -> tuple[str, str]:
  name = (name or "this car").split(" …")[0][:NAME_CHARS]
  if state == "found":
    where = "in the drive logs" if source == "drive logs" else "saved for this car"
    return "backup found", f"{where}\nrestoring…"
  if state == "restored":
    return "calibrated", f"{name}\ncalibration restored"
  if state == "none":
    return "no backup", "drive a few minutes\nto calibrate"
  return LOOKING


class Notice:
  """What the popup shows when (pure: the UI loop calls step() and acts on the result)."""

  def __init__(self):
    self.seen: str | None = None  # id of the restore being shown
    self.shown: str | None = None  # the step on the screen now
    self.shown_at = 0.0
    self.target: dict = {}  # the latest notice for that id

  def _next(self) -> str | None:
    """The step after the one shown, toward the target's state (one at a time, so none is skipped)."""
    state = self.target.get("state", "looking")
    if state == self.shown:
      return None
    if state == "none":
      return "none"
    if state in ORDER and self.shown in ORDER and ORDER.index(state) > ORDER.index(self.shown):
      return ORDER[ORDER.index(self.shown) + 1]
    return None

  def step(self, info, now: float) -> tuple[str, tuple[str, str] | None]:
    """-> (action, text): ("open", text), ("set", text), ("close", None) or ("", None)."""
    if isinstance(info, dict) and info.get("id") and info.get("id") != self.seen:
      self.seen, self.shown, self.shown_at, self.target = info["id"], "looking", now, info
      return "open", LOOKING
    if self.shown is None:
      return "", None
    if isinstance(info, dict) and info.get("id") == self.seen:
      self.target = info
    if self.shown in ("restored", "none"):
      if now - self.shown_at >= (DONE_S if self.shown == "restored" else NONE_S):
        self.shown = None
        return "close", None
      return "", None
    nxt = self._next()
    if nxt is not None and now - self.shown_at >= STEP_MIN_S:
      self.shown, self.shown_at = nxt, now
      return "set", text(nxt, self.target.get("source", ""), self.target.get("label", ""))
    return "", None


_notice = Notice()
_dialog = None
_next = 0.0


def check() -> None:
  """Called every frame from the UI loop; looks twice a second."""
  global _next, _dialog
  now = time.monotonic()
  if now < _next:
    return
  _next = now + CHECK_S
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.system.ui.lib.application import gui_app
  action, txt = _notice.step(ui_state.params.get(PARAM), now)
  if action == "open":
    _close()
    _dialog = _popup_class()(*txt)
    gui_app.push_widget(_dialog)
  elif action == "set" and _dialog is not None:
    _dialog._card.set_text(txt[0])
    _dialog._card.set_value(txt[1])
  elif action == "close":
    _close()


def _popup_class():
  from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialog

  class CalibrationDialog(BigDialog):
    @property
    def covers_screen(self) -> bool:
      return False  # the onroad view keeps running under it

  return CalibrationDialog


def _close() -> None:
  """Take the popup off the screen if it's still up (it may have been swiped away already)."""
  global _dialog
  if _dialog is None:
    return
  from openpilot.system.ui.lib.application import gui_app
  stack = gui_app._nav_stack
  if _dialog in stack:
    gui_app.pop_widget(stack.index(_dialog))
  _dialog = None
