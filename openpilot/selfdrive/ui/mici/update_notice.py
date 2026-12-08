"""The update-on-start popup (system/updated/start_update.py): "checking for an update" (only if it takes a moment),
then, when there's a newer version, "update found: slide to update" (StartUpdateYes; a swipe down is no, as is no
answer in 30 s), then "downloading", "restarting", or "update failed". Two lines under the title (the card fits two).

A swipe down while it downloads skips it too: the drive starts on this version (StartUpdateSkip).
It closes by itself when there's nothing to update.
"""
import time

CHECK_S = 0.5
CHECKING_SHOW_AFTER_S = 2.0  # most starts find nothing in a second or two: no popup for those
FAILED_S = 5.0
ASK = "ask"  # text()'s title for the slider dialog


def text(state: dict) -> tuple[str, str] | None:
  s = state.get("state")
  if s == "checking":
    return "starting", "checking for\nan update"
  if s == "asking":
    return ASK, "update found\nslide to update"
  if s == "downloading":
    return "updating", "downloading…\nswipe down to skip"
  if s == "restarting":
    return "restarting", "update ready\nback in a minute"
  if s == "failed":
    return "update failed", "driving on\nthis version"
  return None


class Notice:
  """What the popup shows when (pure: check() acts on it)."""

  def __init__(self):
    self.shown: tuple[str, str] | None = None
    self.failed_at: float | None = None

  def step(self, state, now: float) -> tuple[str, tuple[str, str] | None]:
    """-> ("open" | "set", text), ("close", None) or ("", None)."""
    want = text(state) if isinstance(state, dict) else None
    if want is not None and state.get("state") == "checking" and now - float(state.get("time", now)) < CHECKING_SHOW_AFTER_S:
      want = None
    if want is not None and state.get("state") == "failed":
      self.failed_at = self.failed_at if self.failed_at is not None else now
      if now - self.failed_at >= FAILED_S:
        want = None
    if want == self.shown:
      return "", None
    action = "close" if want is None else ("set" if self.shown is not None else "open")
    self.shown = want
    return action, want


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
  params = ui_state.params
  state = params.get("StartUpdate")
  # swiped away while asking or downloading: no update this time
  if _dialog is not None and _dialog not in gui_app._nav_stack:
    _dialog = None
    if isinstance(state, dict) and state.get("state") in ("asking", "downloading"):
      params.put_bool("StartUpdateSkip", True)
    return
  action, txt = _notice.step(state, now)
  asking_shown = _dialog is not None and getattr(_dialog, "_update_slider", False)
  if action == "set" and (_dialog is None or asking_shown or txt[0] == ASK):  # a different kind of popup
    _close(gui_app)
    action = "open"
  if action == "open":
    if txt[0] == ASK:
      from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationDialog

      def yes():
        params.put_bool("StartUpdateYes", True)
      _dialog = BigConfirmationDialog(txt[1], gui_app.texture("icons_mici/settings/device/update.png", 64, 75), yes,
                                      exit_on_confirm=False)
      _dialog._update_slider = True
    else:
      from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialog
      _dialog = BigDialog(*txt)
    gui_app.push_widget(_dialog)
  elif action == "set" and _dialog is not None:
    _dialog._card.set_text(txt[0])
    _dialog._card.set_value(txt[1])
  elif action == "close":
    _close(gui_app)


def _close(gui_app) -> None:
  global _dialog
  if _dialog is None:
    return
  stack = gui_app._nav_stack
  if _dialog in stack:
    gui_app.pop_widget(stack.index(_dialog))
  _dialog = None
