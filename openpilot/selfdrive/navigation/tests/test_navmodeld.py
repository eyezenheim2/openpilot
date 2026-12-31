import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from openpilot.selfdrive.navigation.navd import all_maneuvers
from openpilot.selfdrive.navigation.navmodeld import FEATURE_LEN, NavModelD, on_route
from openpilot.selfdrive.navigation.renderer import EGO, SIZE, MapRenderer, mercator, project
from openpilot.selfdrive.navigation.tests.test_navigation import road_tile

METER = 1 / 111319.49079327358  # degrees of latitude
NORTH = np.array([[0., 0.], [0., 0.01]])


def gps(lon=0., lat=0.005, bearing=0., speed=20.):
  return SimpleNamespace(longitude=lon, latitude=lat, bearingDeg=bearing, speed=speed, hasFix=True)


class FakeSM(dict):
  def __init__(self, fix):
    super().__init__(gpsLocationExternal=fix, gpsLocation=SimpleNamespace(hasFix=False))
    self.valid = dict.fromkeys(self, True)
    self.recv_time = dict.fromkeys(self, time.monotonic())
    self.logMonoTime = {'gpsLocationExternal': 123, 'gpsLocation': 0}


def navmodeld(fix, timestamp=123, features=None):
  model = MagicMock()
  model.run.return_value = np.arange(FEATURE_LEN, dtype=np.float32) if features is None else features
  maps = MagicMock(route=NORTH)
  maps.update.return_value = (np.zeros((SIZE, SIZE), np.uint8), timestamp)
  return NavModelD(model, maps).update(FakeSM(fix)), model


def test_scale():
  point = mercator(np.array([[0., 128 * METER]]))
  one, two = project(point.copy(), 0, 0, 0)[0], project(point.copy(), 0, 0, 0, 2.0)[0]
  np.testing.assert_allclose(EGO - one, [0, 128], atol=0.2)
  np.testing.assert_allclose(EGO - two, [0, 64], atol=0.2)


def test_legacy_frame():
  """At 2 m per pixel: roads narrower, no ego arrow, tiles for twice the distance."""
  archive = MagicMock(min_zoom=15, max_zoom=15)
  archive.get.return_value = road_tile()
  lon, lat = 0.0054931640625, 0.005  # on the tile's vertical road
  route = np.array([[lon, 0.], [lon, 0.01]])
  stock, legacy = MapRenderer(archive), MapRenderer(archive, 2.0, arrow=False)
  (a, ok_a), (b, ok_b) = stock.render(lon, lat, 0, route), legacy.render(lon, lat, 0, route)
  assert ok_a and ok_b
  assert (a[20, 100:156] > 0).sum() > (b[20, 100:156] > 0).sum() > 5
  ego = int(EGO[1])
  assert a[ego, 128] != 128 and b[ego, 128] == 128  # the arrow covers the route only in the stock frame
  assert set(stock.view_tiles(lon, lat)) <= set(legacy.view_tiles(lon, lat))


@pytest.mark.parametrize('fix, expected', [
  (gps(), True), (gps(lon=20 * METER), True), (gps(lon=60 * METER), False), (gps(bearing=180), False),
  (gps(bearing=355), True), (gps(bearing=180, speed=0.5), True), (gps(lat=0.02), False)])
def test_on_route(fix, expected):
  assert on_route(NORTH, fix) is expected


def test_message():
  msg, _ = navmodeld(gps())
  assert msg.valid and msg.navModel.locationMonoTime == 123 and list(msg.navModel.features)[:3] == [0, 1, 2]


@pytest.mark.parametrize('kwargs', [{'fix': gps(), 'timestamp': 0}, {'fix': gps(lon=100 * METER)},
                                    {'fix': gps(), 'features': np.full(FEATURE_LEN, np.nan, np.float32)}])
def test_doubt_is_invalid(kwargs):
  msg, model = navmodeld(**kwargs)
  assert not msg.valid and not len(msg.navModel.features)


def test_maneuvers():
  def step(distance, modifier):
    return {'distance': distance, 'bannerInstructions': [{'distanceAlongGeometry': distance, 'primary': {'type': 'turn', 'modifier': modifier}}]}
  route = [step(100, 'left'), step(200, 'right'), step(50, 'slight right'), {'distance': 0, 'bannerInstructions': []}]
  out = all_maneuvers(route, 1, 30)
  assert [(m['distance'], m['modifier']) for m in out] == [(-30, 'left'), (170, 'right'), (220, 'slight right')]
  assert [m['distance'] for m in all_maneuvers(route, 0, 40)] == [60, 260, 310]
