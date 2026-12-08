"""The time of day from GPS (or the internet), for the narrator and the on-screen clock.

After a reboot the comma's clock can be hours off until it gets a GPS fix or internet time (it said "It's 12:36"
at 3:22). timed.py sets the system clock from GPS, but only once there's a fix, and the greeting comes as soon as
openpilot has loaded. So the time comes from the GPS fix itself while there is a recent one, else from the system
clock once a fix this boot has set it, and before any fix, from the internet: the phone hotspot is up within
seconds, long before a GPS fix, and any web server's reply carries the time (its Date header). Until one of those,
it's unknown (None): the narrator leaves the time out rather than say a wrong one, and says it once it's known.

Online, the driving screen shows the system clock, as the park screen does, once the internet time confirms it (within
TRUST_S); a system clock that's off shows the internet time instead. A GPS fix's own time is used only offline (seen:
"Dec 3, 7:41" on the driving screen on Dec 8 at 3:41, online, while the park screen was right). The internet time is
fetched again every NET_REFRESH_S while online, so a wrong clock never sticks for the whole boot.
"""
import threading
import time
from datetime import datetime, tzinfo
from email.utils import parsedate_to_datetime

SERVICES = ('gpsLocation', 'gpsLocationExternal')  # the comma's own GPS, or a u-blox
FRESH_S = 30.0  # a fix this recent gives the time directly
MIN_MS = 1_600_000_000_000  # a fix's time before 2020 is not a real time yet
# Plain http first: after a reboot the clock can be months behind (it starts at Oct 12), and then https fails because
# the servers' certificates aren't valid yet by that clock, so the time never came even while online. Only the Date
# header is read, so certificates aren't checked on the https spare either.
NET_URLS = ('http://www.google.com/', 'http://api.open-meteo.com/', 'https://www.google.com/')
NET_EVERY_S = 10.0  # between tries while offline
NET_REFRESH_S = 600.0  # between fetches once it has it (the check on GPS and the system clock stays current)
TRUST_S = 120.0  # GPS or the system clock this far from the internet time: wrong, the internet's is used


def http_date(url: str, timeout: float = 4.0) -> float | None:
  """The server's time from its reply's Date header (to the second), or None."""
  import warnings
  import requests
  with warnings.catch_warnings():
    warnings.simplefilter('ignore')  # unverified https: only the time is read
    r = requests.head(url, timeout=timeout, allow_redirects=False, verify=False)
  date = r.headers.get('Date')
  return parsedate_to_datetime(date).timestamp() + 0.5 if date else None  # +0.5: the header drops the fraction


class GpsClock:
  def __init__(self, wall=time.time, fetch=http_date, mono=time.monotonic):  # noqa: TID251  (wall clock, by design)
    self._wall = wall
    self._mono = mono
    self._fetch = fetch  # None: no internet time (tests)
    # internet time minus the monotonic clock: kept against the monotonic clock, not the system clock, because the system
    # clock jumps when NTP or a GPS fix corrects it, and an offset from it would then be off by that jump
    self._net_offset: float | None = None
    self._net_thread: threading.Thread | None = None
    self._offset: float | None = None  # GPS time minus the system clock, at the last fix
    self._fix_at: float | None = None  # system clock then
    self.set = False  # a fix seen this boot: timed.py has set the system clock from it
    self._warned_at = -1e9

  def update(self, sm) -> None:
    if self._fetch is not None and self._net_thread is None:  # once per boot, in the background
      self._net_thread = threading.Thread(target=self._net_run, daemon=True, name="gps_clock_net")
      self._net_thread.start()
    for svc in SERVICES:
      try:
        if not sm.updated[svc]:
          continue
        gps = sm[svc]
        ms = int(gps.unixTimestampMillis)
        if not gps.hasFix or ms < MIN_MS:
          continue
      except (KeyError, AttributeError):
        continue
      now = self._wall()
      self._offset, self._fix_at, self.set = ms / 1000.0 - now, now, True

  def _net(self) -> float | None:
    return None if self._net_offset is None else self._mono() + self._net_offset

  def _checked(self, ts: float, now: float) -> float:
    """ts, unless the internet time is known and disagrees with it by more than TRUST_S: then the internet's."""
    net = self._net()
    if net is not None and abs(ts - net) > TRUST_S:
      if now - self._warned_at > 60.0:  # in the drive's log, once a minute: which source was off, and by how much
        self._warned_at = now
        try:
          from openpilot.common.swaglog import cloudlog
          cloudlog.warning(f"gps_clock: system time {ts - net:+.0f} s off the internet's, using it")
        except Exception:
          pass
      return net
    return ts

  def timestamp(self) -> float | None:
    """The system clock (what the park screen shows) whenever the internet time confirms it; else the internet time.
    Offline: a recent GPS fix, else the system clock once a fix has set it, else unknown."""
    now = self._wall()
    if self._net_offset is not None:
      return self._checked(now, now)
    if self._fix_at is not None and 0 <= now - self._fix_at < FRESH_S:
      return now + self._offset
    return now if self.set else None

  def net_once(self) -> bool:
    """One try at the internet time: True once it has it."""
    for url in NET_URLS:
      try:
        t0 = self._mono()
        ts = self._fetch(url)
        t1 = self._mono()
      except Exception:
        continue
      if ts is not None and ts * 1000 >= MIN_MS:
        self._net_offset = ts - (t0 + t1) / 2
        return True
    return False

  def _net_run(self) -> None:
    while True:  # every NET_EVERY_S until it has it, then every NET_REFRESH_S (cheap: one HEAD request)
      ok = False
      try:
        ok = self.net_once()
      except Exception:
        pass
      time.sleep(NET_REFRESH_S if ok else NET_EVERY_S)

  def gps_timestamp(self) -> float | None:
    """The time only once GPS has it (a fix this boot): what's said or shown as the time of day. The internet's time
    is only for naming files."""
    now = self._wall()
    if self._net_offset is not None and (self.set or self._fix_at is not None):
      return self._checked(now, now)
    if self._fix_at is not None and 0 <= now - self._fix_at < FRESH_S:
      return now + self._offset
    return now if self.set else None

  def gps_now(self, tz: tzinfo) -> datetime | None:
    ts = self.gps_timestamp()
    return None if ts is None else datetime.fromtimestamp(ts, tz)

  def now(self, tz: tzinfo) -> datetime | None:
    ts = self.timestamp()
    return None if ts is None else datetime.fromtimestamp(ts, tz)

  def now_or_system(self, tz: tzinfo) -> datetime:
    """For the on-screen clock, which always shows something: the system clock until GPS knows better."""
    return self.now(tz) or datetime.fromtimestamp(self._wall(), tz)


gps_clock = GpsClock()

