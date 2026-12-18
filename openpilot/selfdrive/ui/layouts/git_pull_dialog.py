"""The comma 3X's git pull: hold the settings gear (top left of the sidebar) for PULL_HOLD_S to pull the newest code of
this branch from GitHub, then choose to reboot. A normal tap on the gear still opens Settings.

The same pull as the comma four's long press on its title (mici/layouts/git_pull.py: only your own fork, only
fast-forward, then any missing voice clips are made), drawn at the 3X's size. While driving it doesn't start (parked or
car off only). The new code only runs after the reboot, so nothing changes until you tap Reboot.
"""
import threading

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.label import Label

PULL_HOLD_S = 1.5  # the gear held this long: git pull
MARGIN = 200
PAD = 50
BUTTON_H = 160
BG = rl.Color(27, 27, 27, 255)
GREEN = rl.Color(47, 208, 138, 255)
RED = rl.Color(255, 90, 90, 255)
GREY = rl.Color(201, 201, 201, 255)


def can_pull() -> bool:
  """Not while driving: car off, or in park."""
  if not ui_state.started:
    return True
  try:
    return str(ui_state.sm['carState'].gearShifter) == 'park'
  except Exception:
    return False


class GitPullDialog(Widget):
  def __init__(self, run=None):
    super().__init__()
    if run is None:
      from openpilot.selfdrive.ui.mici.layouts.git_pull import pull as run
    self._result: tuple[bool, str, int] | None = None
    self._title = Label("git pull", 80, FontWeight.BOLD, text_color=rl.WHITE)
    self._msg = Label("Pulling the newest code and voice clips...", 50, FontWeight.MEDIUM, text_color=GREY)
    self._close = Button("Close", self._dismiss)
    self._reboot = Button("Reboot", self._do_reboot, button_style=ButtonStyle.PRIMARY)
    threading.Thread(target=self._work, args=(run,), daemon=True).start()

  def _work(self, run) -> None:
    try:
      self._result = run()
    except Exception as e:  # never leave the dialog stuck on "pulling"
      self._result = (False, str(e)[:80], 0)

  def _dismiss(self) -> None:
    gui_app.pop_widget()  # the pull finishes anyway if it's still going; no reboot without the button

  def _do_reboot(self) -> None:
    gui_app.pop_widget()
    ui_state.params.put_bool("DoReboot", True, block=True)

  def _render(self, _):
    r = rl.Rectangle(MARGIN, MARGIN, gui_app.width - 2 * MARGIN, gui_app.height - 2 * MARGIN)
    rl.draw_rectangle_rec(rl.Rectangle(0, 0, gui_app.width, gui_app.height), rl.Color(0, 0, 0, 160))
    rl.draw_rectangle_rounded(r, 0.06, 12, BG)
    res = self._result
    if res is None:
      self._title.set_text("git pull")
      self._title.set_text_color(rl.WHITE)
    else:
      ok, msg, n = res
      self._title.set_text("Updated" if ok and n else "Up to date" if ok else "Couldn't pull")
      self._title.set_text_color(GREEN if ok else RED)
      self._msg.set_text(msg + (". Reboot to run it." if ok and n else ""))
    self._title.render(rl.Rectangle(r.x + PAD, r.y + PAD, r.width - 2 * PAD, 140))
    self._msg.render(rl.Rectangle(r.x + PAD, r.y + PAD + 150, r.width - 2 * PAD, r.height - 2 * PAD - 150 - BUTTON_H - PAD))
    by = r.y + r.height - PAD - BUTTON_H
    if res is not None and res[0] and res[2]:
      bw = (r.width - 3 * PAD) / 2
      self._close.set_text("Later")
      self._close.render(rl.Rectangle(r.x + PAD, by, bw, BUTTON_H))
      self._reboot.render(rl.Rectangle(r.x + 2 * PAD + bw, by, bw, BUTTON_H))
    else:
      self._close.set_text("Close" if res is not None else "Hide (keeps pulling)")
      self._close.render(rl.Rectangle(r.x + PAD, by, r.width - 2 * PAD, BUTTON_H))
