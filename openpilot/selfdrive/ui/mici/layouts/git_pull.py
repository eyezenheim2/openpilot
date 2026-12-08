"""Long press on the home screen's title ("sunnypilot"): pull the newest code of this branch from GitHub, then ask to reboot.

The same as, over SSH:  cd /data/openpilot && git pull --ff-only origin <branch> && git submodule update --init --recursive
Only from github.com/eyezenheim2/openpilot (common/own_fork.py), never sunnypilot's code, and only
fast-forward: anything changed by hand on the comma is never written over (it says what's in the way instead).
The new code only runs after the reboot, so nothing changes until you slide to reboot.
Then the assistant's voice clips: any line an update added that has no clip yet is made (make_clips.py, the same as
over SSH; it does nothing when they're all there), so her answers have a voice, not just a chime.
"""
import subprocess
import threading
import time

import raylib_nb as rl

from openpilot.common.basedir import BASEDIR
from openpilot.common.own_fork import OWN_REPO, is_own_fork
from openpilot.selfdrive.ui.mici.widgets.button import GreyBigButton
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationDialog, BigDialogBase
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app

FETCH_S = 120
SUBMODULE_S = 300
CLIPS_S = 900  # making voice clips (the first time it also fetches the voice, ~80 MB)
RESULT_S = 2.0  # s the result shows before the reboot slider


def _git(*args: str, timeout: float = 30) -> str:
  out = subprocess.run(["git", "-C", BASEDIR, *args], capture_output=True, text=True, timeout=timeout)
  if out.returncode != 0:
    raise RuntimeError((out.stderr or out.stdout).strip())
  return out.stdout.strip()


def explain(err: str) -> str:
  """git's error, in a few words for the screen."""
  e = err.lower()
  if "could not resolve host" in e or "unable to access" in e or "timed out" in e or "network" in e:
    return "no internet. Check Wi-Fi or the hotspot"
  if "not possible to fast-forward" in e or "diverging" in e or "would be overwritten" in e or "local changes" in e:
    return "changes on the comma are in the way. Sort it out over SSH"
  if "couldn't find remote ref" in e:
    return "this branch isn't on GitHub"
  return (err.splitlines() or ["unknown error"])[-1][:80]


def make_clips() -> tuple[int, str]:
  """The assistant's missing voice clips. (clips made, "" or what went wrong)."""
  import sys
  try:
    out = subprocess.run([sys.executable, "-m", "openpilot.selfdrive.voice.make_clips"], cwd=BASEDIR, capture_output=True,
                         text=True, timeout=CLIPS_S)
  except subprocess.TimeoutExpired:
    return 0, "voice clips took too long"
  except OSError as e:
    return 0, str(e)[:60]
  made = sum(1 for line in out.stdout.splitlines() if line.startswith("["))
  return made, "" if out.returncode == 0 else "couldn't make the voice clips"


def with_clips(ok: bool, msg: str, n: int) -> tuple[bool, str, int]:
  made, err = make_clips()
  if made:
    msg += f" + {made} voice clip{'s' if made != 1 else ''}"
  elif err:
    msg += f" ({err})"
  return ok, msg, n


def pull() -> tuple[bool, str, int]:
  """(ok, message, new commits)."""
  if not is_own_fork(BASEDIR):  # only ever your own fork: never sunnypilot's updates
    return False, f"not pulling: this comma's code isn't from {OWN_REPO}", 0
  try:
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if branch == "HEAD":
      return False, "not on a branch", 0
    old = _git("rev-parse", "HEAD")
    _git("fetch", "origin", branch, timeout=FETCH_S)
    _git("merge", "--ff-only", "FETCH_HEAD", timeout=60)
    new = _git("rev-parse", "HEAD")
    if new == old:
      return with_clips(True, f"nothing new on {branch}", 0)
    _git("submodule", "update", "--init", "--recursive", timeout=SUBMODULE_S)
    n = int(_git("rev-list", "--count", f"{old}..{new}") or 0)
    return with_clips(True, f"{branch}: {n} new commit{'s' if n != 1 else ''}, {new[:7]}", n)
  except subprocess.TimeoutExpired:
    return False, "took too long. Check the internet", 0
  except (RuntimeError, OSError, ValueError) as e:
    return False, explain(str(e)), 0


class GitPullDialog(BigDialogBase):
  """"pulling..." while git runs, then what came in; new code: the reboot slider. Swipe away any time (the pull
  finishes anyway; no reboot without the slider)."""
  def __init__(self, run=pull):
    super().__init__()
    self._card = GreyBigButton("git pull", "pulling the newest code and voice clips...")
    self._result: tuple[bool, str, int] | None = None
    self._shown_at: float | None = None
    self._asked = False
    threading.Thread(target=self._work, args=(run,), daemon=True).start()

  def _work(self, run) -> None:
    self._result = run()

  def _update_state(self):
    super()._update_state()
    r = self._result
    if r is None:
      return
    if self._shown_at is None:
      ok, msg, n = r
      self._card.set_text("updated" if ok and n else "up to date" if ok else "couldn't pull")
      self._card.set_value(msg)
      self._shown_at = time.monotonic()
    elif r[0] and r[2] and not self._asked and time.monotonic() - self._shown_at > RESULT_S:
      self._asked = True
      self.dismiss(lambda: gui_app.push_widget(BigConfirmationDialog(
        "slide to reboot", gui_app.texture("icons_mici/settings/device/reboot.png", 64, 70),
        lambda: ui_state.params.put_bool("DoReboot", True, block=True), exit_on_confirm=False)))

  def _render(self, _):
    self._card.render(rl.Rectangle(
      self._rect.x + self._rect.width / 2 - self._card.rect.width / 2,
      self._rect.y + self._rect.height / 2 - self._card.rect.height / 2,
      self._card.rect.width,
      self._card.rect.height,
    ))
