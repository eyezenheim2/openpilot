#!/usr/bin/env python3
import time

import numpy as np

import openpilot.cereal.messaging as messaging
from msgq.visionipc import VisionIpcServer
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.common.hardware import HARDWARE
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.renderer import DISPLAY_EGO, DISPLAY_SCALE, DISPLAY_SIZE, SIZE, MapRenderer
from openpilot.selfdrive.navigation.route import RouteTracker, along_path
from openpilot.selfdrive.navigation.tiles import RemoteTiles

RETRY_SECONDS = 10
DISPLAY_FREQ = 5.0  # Hz; that frame is five times the size of the others, drawn on the CPU
MAX_OFF_ROUTE = 40.0  # meters; further off, the display map would show the car on a road it isn't on
DISPLAY_SHARE = 0.25  # of one core at most: a dense city takes 170 ms to draw on the comma 3X, so it is drawn less often
DISPLAY_STEP = 0.5  # meters the car moves before it is drawn again: nothing to draw while stopped
MAX_AHEAD_SECONDS = 2.0  # between two GPS fixes the display map moves on at the last speed for up to this long


class MapsD:
  def __init__(self, scale: float = 1.0, arrow: bool = True, display: bool = False):
    """`display`: the comma 3X's frame for people (renderer.DISPLAY_SIZE), moving smoothly between GPS fixes."""
    self.display = display
    self.size = DISPLAY_SIZE if display else (SIZE, SIZE)
    self.scale, self.arrow = scale, arrow
    self.renderer = None
    self.tracker = None
    self.route = np.empty((0, 2))
    self.prefetched = False
    self.retry_at = 0.0
    self.draw_after = 0.0  # not drawn again before this
    self.shown: tuple[float, np.ndarray] | None = None  # the last display frame, and how far along the route it was

  def update(self, sm) -> tuple[np.ndarray, int]:
    """The map frame for the latest messages: black with a zero timestamp without a usable map, never stale."""
    if sm.updated['navRoute']:
      route = np.array([(c.longitude, c.latitude) for c in sm['navRoute'].coordinates], dtype=np.float64).reshape((-1, 2))
      if not np.array_equal(route, self.route):
        self.route = route
        self.tracker = RouteTracker(route) if len(route) >= 2 else None  # progress along the route starts over
        self.prefetched = False
        self.shown = None
    now = time.monotonic()
    source = latest_gps_source(sm)
    try:
      if self.tracker is not None and now >= self.retry_at:
        if self.renderer is None:
          archive = PMTiles(RemoteTiles())
          self.renderer = MapRenderer(archive, DISPLAY_SCALE, False, DISPLAY_SIZE, DISPLAY_EGO) if self.display else \
                          MapRenderer(archive, self.scale, self.arrow)
        if not self.prefetched:
          # TODO: fetch the tiles more intelligently on demand
          # Every tile the route can show is fetched up front, so each render below is a cache hit.
          self.renderer.prefetch(self.route)
          self.prefetched = True
        if source is not None:
          gps = sm[source]
          # As in training, the map is centered on the route and headed along it, not at the GPS fix.
          if self.display and along_path(self.route, (gps.longitude, gps.latitude))[1] > MAX_OFF_ROUTE:
            self.shown = None
          elif self.display:
            progress = self.tracker.project(gps.longitude, gps.latitude)
            progress += max(0.0, gps.speed) * min(max(0.0, now - sm.recv_time[source]), MAX_AHEAD_SECONDS)
            if self.shown is not None and (now < self.draw_after or abs(progress - self.shown[0]) < DISPLAY_STEP):
              return self.shown[1], sm.logMonoTime[source]
            start = time.monotonic()
            image, valid = self.renderer.render_display(*self.tracker.pose(progress), self.route)
            self.shown = (progress, image) if valid else None
            done = time.monotonic()
            self.draw_after = done + (done - start) * (1 / DISPLAY_SHARE - 1)
            if valid:
              return image, sm.logMonoTime[source]
          else:
            image, valid = self.renderer.render(*self.tracker.snap(gps.longitude, gps.latitude), self.route)
            if valid:
              return image, sm.logMonoTime[source]
    except Exception:  # a failed fetch, or a corrupt cached tile
      cloudlog.exception('mapsd.render_failed')
      self.close()  # a changed archive needs a fresh reader
      self.retry_at = now + RETRY_SECONDS
    return np.zeros(self.size[::-1], dtype=np.uint8), 0

  def close(self):
    if self.renderer is not None:
      self.renderer.archive.close()
    self.renderer = None
    self.prefetched = False


def main():
  display = HARDWARE.get_device_type() in ('tici', 'tizi')
  rk = Ratekeeper(DISPLAY_FREQ if display else 20.0)
  sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal', 'navRoute'])
  mapsd = MapsD(display=display)
  width, height = mapsd.size
  server = VisionIpcServer('mapsd')
  server.create_buffers_with_sizes(VisionStreamType.VISION_STREAM_MAP, 4, width, height, width * height, width, width * height)
  server.start_listener()
  try:
    while True:
      sm.update(0)
      image, timestamp = mapsd.update(sm)
      server.send(VisionStreamType.VISION_STREAM_MAP, image.tobytes(), rk.frame, timestamp, time.monotonic_ns())
      rk.keep_time()
  finally:
    mapsd.close()


if __name__ == '__main__':
  main()
