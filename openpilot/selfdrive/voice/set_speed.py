"""The set speed by voice ("Hey comma, set speed to forty five"): voiced asks, card does it.

voiced writes a request (the new set speed in km/h) to a small file in /dev/shm; card's set-speed logic
(selfdrive/car/cruise.py) picks it up within a tenth of a second and sets it, exactly as if the cruise buttons had
been pressed to that speed. Only with openpilot's own cruise (not the car's stock cruise), only while openpilot is
engaged, and clipped to openpilot's own limits; a request older than FRESH_S, or one made while disengaged, is
dropped, never kept for later. voiced then watches carState.vCruiseCluster to say whether it took.

Kept free of openpilot imports: card reads it at 100 Hz.
"""
import json
import os
import time
import uuid
from pathlib import Path

REQUEST_PATH = Path('/dev/shm/voice_set_speed.json')
FRESH_S = 1.5  # s a request stays good
POLL_S = 0.1  # s between card's looks at the file


def request(kph: float, path: Path = REQUEST_PATH, now: float | None = None) -> str:
  """voiced's side: ask for this set speed (km/h). Returns the request's id."""
  rid = uuid.uuid4().hex
  data = {'id': rid, 'kph': float(kph), 't': time.monotonic() if now is None else now}
  tmp = path.with_name(path.name + '.tmp')
  tmp.write_text(json.dumps(data))
  os.replace(tmp, path)
  return rid


class SpeedRequests:
  """card's side: the new set speed asked for by voice, once, if it's fresh."""
  def __init__(self, path: Path = REQUEST_PATH, clock=time.monotonic):
    self.path = path
    self.clock = clock
    self.next_look = 0.0
    self.mtime = None
    self.done: set[str] = set()

  def take(self) -> float | None:
    now = self.clock()
    if now < self.next_look:
      return None
    self.next_look = now + POLL_S
    try:
      mtime = self.path.stat().st_mtime_ns
    except OSError:
      return None
    if mtime == self.mtime:
      return None
    self.mtime = mtime
    try:
      data = json.loads(self.path.read_text())
      rid, kph, t = str(data['id']), float(data['kph']), float(data['t'])
    except (OSError, ValueError, KeyError, TypeError):
      return None
    if rid in self.done or not (0 <= now - t <= FRESH_S) or not (0 < kph < 300):
      return None
    self.done.add(rid)
    return kph
