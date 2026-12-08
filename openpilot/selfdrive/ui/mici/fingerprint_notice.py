"""The fingerprint update popup (selfdrive/car/fingerprint_update.py): "updating fingerprint…", then "car recognized"
with the car's name, then it closes by itself. Nothing to tap.

card writes FingerprintUpdate as it goes; the whole thing can take under a second, so each step stays up long enough
to read: "updating" at least UPDATING_MIN_S, "car recognized" RECOGNIZED_S, "couldn't update" FAILED_S.
When a module didn't answer, card asks the car again: the popup counts the tries ("asking the car again, 2 of 5").
"""
import time

CHECK_S = 0.5
UPDATING_MIN_S = 2.0
RECOGNIZED_S = 4.0
FAILED_S = 6.0
NAME_CHARS = 20

# the card (mici GreyBigButton, 476x180) fits the title and two 36 px lines under it
UPDATING = ("updating", "fingerprint…\nnew firmware found")


def updating_text(attempt: int = 1, attempts: int = 1) -> tuple[str, str]:
  if attempt <= 1:
    return UPDATING
  return "updating", f"asking the car\nagain ({attempt} of {attempts})"


def text(state: str, name: str) -> tuple[str, str]:
  name = (name or "this car")[:NAME_CHARS]
  if state == "recognized":
    return "car recognized", f"{name}\nfingerprint updated"
  if state == "failed":
    return "dashcam mode", f"{name}\ncouldn't update"
  return UPDATING


class Notice:
  """What the popup shows when (pure: the UI loop calls step() and acts on the result)."""

  def __init__(self):
    self.seen: str | None = None  # id of the update being shown
    self.shown_state: str | None = None
    self.shown_at = 0.0
    self.target: dict = {}  # the latest FingerprintUpdate for that id
    self.shown_attempt = 1

  def step(self, info, now: float) -> tuple[str, tuple[str, str] | None]:
    """-> (action, text): ("open", text), ("set", text), ("close", None) or ("", None)."""
    if isinstance(info, dict) and info.get("id") and info.get("id") != self.seen:
      self.seen, self.shown_state, self.shown_at = info["id"], "updating", now
      self.target = info
      self.shown_attempt = int(info.get("attempt", 1) or 1)
      return "open", updating_text(self.shown_attempt, int(info.get("attempts", 1) or 1))
    if self.shown_state is None:
      return "", None
    if isinstance(info, dict) and info.get("id") == self.seen:
      self.target = info
    target = self.target
    state = target.get("state", "updating")
    if self.shown_state == "updating":
      if state in ("recognized", "failed") and now - self.shown_at >= UPDATING_MIN_S:
        self.shown_state, self.shown_at = state, now
        return "set", text(state, target.get("label", ""))
      attempt = int(target.get("attempt", 1) or 1)
      if state == "updating" and attempt != self.shown_attempt:
        self.shown_attempt = attempt
        return "set", updating_text(attempt, int(target.get("attempts", 1) or 1))
      return "", None
    if now - self.shown_at >= (RECOGNIZED_S if self.shown_state == "recognized" else FAILED_S):
      self.shown_state = None
      return "close", None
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
  action, txt = _notice.step(ui_state.params.get("FingerprintUpdate"), now)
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

  class FingerprintDialog(BigDialog):
    @property
    def covers_screen(self) -> bool:
      return False  # the onroad view keeps running under it, so the narrator can speak while it's up

  return FingerprintDialog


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
