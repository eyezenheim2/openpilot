"""The narrator's on-device voice clips ("Speed lock", "Speed lock off.", "Car recognized.", ...), made by the comma itself.

They aren't in the repo: make_clips.py makes them on the comma with Piper. The comma four runs it after its git pull
(mici/layouts/git_pull.py), but the comma 3X has no such screen, so its clips were never made and the speed lock was
only ever a chime there (Dec 16 2026). The UI calls check() every frame: while parked (offroad) with a clip missing, it
runs make_clips.py in the background, at the lowest CPU priority. Also with the car on but in Park and standing still
(the car kept on for its battery, Dec 31 2026). Never while driving: out of Park, it's stopped and tried again the next
time the car is parked. No internet the first time (Piper and its voice, ~80 MB, are fetched
once): tried again a few minutes later.
"""
import subprocess
import sys
import time
from pathlib import Path

from openpilot.common.basedir import BASEDIR
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.narration_text import ON_DEVICE_CLIPS, VOICES, clip_name

NARRATION = Path(__file__).resolve().parents[1] / 'assets' / 'sounds' / 'narration'
LOOK_EVERY_S = 10.0  # s between looks (offroad)
RETRY_S = 600.0  # after a failed run (no internet, ...): wait this long before the next
MAX_TRIES = 6  # per boot: never keep downloading in a loop


def missing(narration: Path = NARRATION) -> list[Path]:
  """The on-device clips not made yet, in every voice."""
  return [narration / vdir / f"{clip_name(line)}.wav" for vdir, _label, _spk in VOICES for line in ON_DEVICE_CLIPS
          if not (narration / vdir / f"{clip_name(line)}.wav").exists()]


class ClipMaker:
  def __init__(self, clock=time.monotonic):
    self.clock = clock
    self.proc: subprocess.Popen | None = None
    self.next_look = 0.0
    self.tries = 0
    self.done = False

  def _start(self) -> None:
    self.tries += 1
    cloudlog.info(f"clip_maker: making the narrator's missing voice clips (try {self.tries})")
    self.proc = subprocess.Popen(["nice", "-n", "19", sys.executable, "-m", "openpilot.selfdrive.voice.make_clips"],
                                 cwd=BASEDIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

  def check(self, onroad: bool) -> None:
    if self.done:
      return
    now = self.clock()
    if self.proc is not None:
      if onroad and self.proc.poll() is None:  # never while driving: stop, try again once parked
        self.proc.kill()
        self.proc.wait()
        self.proc, self.tries = None, max(0, self.tries - 1)
        cloudlog.info("clip_maker: the car started, stopped making clips")
        return
      code = self.proc.poll()
      if code is None:
        return
      self.proc = None
      cloudlog.info(f"clip_maker: make_clips finished ({code})")
      self.next_look = now + (0.0 if code == 0 else RETRY_S)
    if onroad or now < self.next_look:
      return
    self.next_look = now + LOOK_EVERY_S
    try:
      if not missing():
        self.done = True
        return
      if self.tries >= MAX_TRIES:
        self.done = True
        cloudlog.warning("clip_maker: couldn't make the voice clips, giving up until the next boot")
        return
      self._start()
    except Exception:
      cloudlog.exception("clip_maker: failed")
      self.done = True


_maker: ClipMaker | None = None


def driving(started: bool, gear, v_ego: float) -> bool:
  """Onroad and not parked: in Park and standing still is parked, the car can stay on (its battery)."""
  return started and not (gear == 'park' and abs(v_ego) < 0.3)


def check(ui_state) -> None:
  """From the UI's loop: cheap (a few file checks every 10 s, none once the clips are there)."""
  global _maker
  if _maker is None:
    _maker = ClipMaker()
  started = bool(ui_state.started)
  gear, v = None, 0.0
  if started:
    try:
      cs = ui_state.sm['carState']
      gear, v = str(cs.gearShifter), float(cs.vEgo)
    except Exception:
      pass
  _maker.check(driving(started, gear, v))
