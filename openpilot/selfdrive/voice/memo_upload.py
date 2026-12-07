"""The assistant's voice memos to Google Drive, only when asked: "Hey comma, send my memo to Google Drive" (the newest) or
"Hey comma, upload all my memos" (every one not sent yet). They go into FOLDER at the top of the Drive the dashcam
uploads to (the same rclone and sign-in, selfdrive/dashcam/upload.py); rclone makes the folder the first time.
The memos stay on the comma too; the ones sent are listed in SENT_FILE so "all" doesn't send them twice.
The upload runs in the background (voiced keeps listening); poll() says when it's done.
"""
import subprocess
import threading
from pathlib import Path

from openpilot.selfdrive.dashcam import upload
from openpilot.selfdrive.voice.memo import MEMO_DIR

FOLDER = 'Voice Memos'
SENT_FILE = MEMO_DIR / 'sent.txt'
TIMEOUT_S = 120  # per memo: a 2-minute memo is ~4 MB


def _copy(path: Path) -> bool:
  dest = f"{upload.REMOTE}:{FOLDER}/{path.name}"
  cmd = [str(upload.RCLONE), 'copyto', str(path), dest, '--contimeout', '15s', '--timeout', '60s'] + \
        upload._rclone_opts(upload.CONFIG)
  try:
    return subprocess.run(cmd, check=False, timeout=TIMEOUT_S, capture_output=True).returncode == 0
  except (OSError, subprocess.TimeoutExpired):
    return False


class MemoUploader:
  def __init__(self, sent_file: Path = SENT_FILE, copy=_copy, configured=upload.configured, threaded: bool = True):
    self.sent_file = sent_file
    self.copy = copy
    self.configured = configured
    self.threaded = threaded
    self._thread: threading.Thread | None = None
    self._result: tuple[int, int] | None = None  # (sent, tried), when an upload just finished

  @property
  def busy(self) -> bool:
    return self._thread is not None and self._thread.is_alive()

  def sent(self) -> set[str]:
    try:
      return {x.strip() for x in self.sent_file.read_text().splitlines() if x.strip()}
    except OSError:
      return set()

  def unsent(self, memos: list[Path]) -> list[Path]:
    done = self.sent()
    return [p for p in memos if p.name not in done]

  def start(self, paths: list[Path]) -> None:
    self._result = None
    if self.threaded:
      self._thread = threading.Thread(target=self._run, args=(list(paths),), daemon=True)
      self._thread.start()
    else:
      self._run(list(paths))

  def _run(self, paths: list[Path]) -> None:
    ok = 0
    for p in paths:
      if self.copy(p):
        ok += 1
        try:
          self.sent_file.parent.mkdir(parents=True, exist_ok=True)
          with open(self.sent_file, 'a') as f:
            f.write(p.name + '\n')
        except OSError:
          pass
    self._result = (ok, len(paths))

  def poll(self) -> tuple[int, int] | None:
    """(sent, tried) once, when an upload has just finished; else None."""
    if self.busy or self._result is None:
      return None
    r, self._result = self._result, None
    self._thread = None
    return r
