from datetime import UTC
from types import SimpleNamespace as NS

from openpilot.selfdrive.ui.gps_clock import FRESH_S, GpsClock

REAL = 1_796_000_000.0  # the right time (Dec 2026)
STALE = REAL - 2 * 3600 - 46 * 60  # the comma's clock after a reboot, hours behind


class _SM(dict):
  def __init__(self, svc=None, fix=True, ms=int(REAL * 1000)):
    super().__init__(gpsLocation=NS(hasFix=fix, unixTimestampMillis=ms), gpsLocationExternal=NS(hasFix=False, unixTimestampMillis=0))
    self.updated = {'gpsLocation': svc == 'gpsLocation', 'gpsLocationExternal': False}


def test_unknown_until_a_fix_then_the_gps_time_not_the_stale_clock():
  wall = [STALE]
  c = GpsClock(wall=lambda: wall[0], fetch=None)
  assert c.now(UTC) is None and c.now_or_system(UTC).timestamp() == STALE
  c.update(_SM('gpsLocation', fix=False))
  assert c.now(UTC) is None  # no fix yet: still unknown
  c.update(_SM('gpsLocation'))
  assert abs(c.now(UTC).timestamp() - REAL) < 1e-3
  wall[0] += 10
  assert abs(c.now(UTC).timestamp() - (REAL + 10)) < 1e-3  # keeps running from the fix


def test_after_the_fix_goes_stale_the_system_clock_that_timed_set():
  wall = [STALE]
  c = GpsClock(wall=lambda: wall[0], fetch=None)
  c.update(_SM('gpsLocation'))
  wall[0] = REAL + FRESH_S + 5  # timed.py set the clock from the fix; then a tunnel
  assert c.now(UTC).timestamp() == wall[0]


def test_before_a_fix_the_internet_time_then_gps_wins():
  wall = [STALE]
  tried = []

  def fetch(url):
    tried.append(url)
    if url.startswith('http://'):
      raise OSError("plain http blocked")
    return REAL
  c = GpsClock(wall=lambda: wall[0], fetch=fetch)
  assert c.now(UTC) is None
  assert c.net_once() and tried[-1].startswith('https://')  # plain http failed, the https spare answered
  assert abs(c.now(UTC).timestamp() - REAL) < 1e-3
  c.update(_SM('gpsLocation', ms=int((REAL + 2) * 1000)))  # GPS (a little different) takes over
  assert abs(c.now(UTC).timestamp() - (REAL + 2)) < 1e-3


def test_http_date_reads_the_date_header(monkeypatch):
  import requests

  from openpilot.selfdrive.ui import gps_clock
  monkeypatch.setattr(requests, 'head', lambda url, **kw: NS(headers={'Date': 'Fri, 04 Dec 2026 11:22:00 GMT'}))
  assert gps_clock.http_date('https://example.com/') == 1796383320.5


def test_the_time_of_day_is_told_only_once_gps_has_it():
  wall = [STALE]
  c = GpsClock(wall=lambda: wall[0], fetch=lambda url: REAL)
  assert c.net_once()
  assert c.now(UTC) is not None and c.gps_now(UTC) is None  # the internet's time names files; it isn't told
  c.update(_SM('gpsLocation', ms=int(REAL * 1000)))
  assert abs(c.gps_now(UTC).timestamp() - REAL) < 1e-3


def test_a_wrong_gps_or_system_clock_loses_to_the_internet():
  """Seen: "Dec 3, 7:41" on screen on Dec 8 at 3:41, online. The internet time wins when they disagree."""
  days_behind = REAL - (4 * 86400 + 20 * 3600)
  wall = [days_behind]
  c = GpsClock(wall=lambda: wall[0], fetch=lambda url: REAL)
  c.update(_SM('gpsLocation', ms=int(days_behind * 1000)))  # a "fix" with the wrong time; the system clock as wrong
  assert c.net_once()
  assert abs(c.now(UTC).timestamp() - REAL) < 1  # the screen clock
  assert abs(c.gps_now(UTC).timestamp() - REAL) < 1  # what the narrator says
  wall[0] += FRESH_S + 5  # the fix gone stale: the (wrong) system clock, still checked
  assert abs(c.now(UTC).timestamp() - (REAL + FRESH_S + 5)) < 1


def test_gps_within_a_couple_of_minutes_of_the_internet_is_kept():
  wall = [STALE]
  c = GpsClock(wall=lambda: wall[0], fetch=lambda url: REAL)
  assert c.net_once()
  c.update(_SM('gpsLocation', ms=int((REAL + 2) * 1000)))
  assert abs(c.now(UTC).timestamp() - (REAL + 2)) < 1e-3  # GPS is the more exact one
