#!/usr/bin/env python3
"""The route map as numbers for the driving model: comma's 0.9.4-0.9.6 navmodeld, on today's map renderer.

Those driving models learned from maps at 2 meters per pixel without an ego arrow, so this draws its own frames
instead of taking mapsd's (1 meter per pixel). Any doubt about the map publishes an invalid message without features.
"""
import time

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.navigation.mapsd import MapsD
from openpilot.selfdrive.navigation.renderer import SIZE
from openpilot.selfdrive.navigation.route import RouteTracker, along_path

FREQ = 2.0  # Hz, as in 0.9.4-0.9.6
SCALE = 2.0  # meters per pixel these models were trained on
FEATURE_LEN = 256
MAX_OFF_ROUTE = 30.0  # meters; the map is drawn on the route, so further off it shows a road the car is not on
MAX_HEADING_ERROR = 60.0  # degrees between the car and the route
MIN_HEADING_SPEED = 3.0  # m/s; the GPS heading means nothing slower than this


def on_route(route: np.ndarray, gps) -> bool:
  """Whether the car is on the route and driving along it."""
  if len(route) < 2 or along_path(route, (gps.longitude, gps.latitude))[1] > MAX_OFF_ROUTE:
    return False
  if gps.speed < MIN_HEADING_SPEED:
    return True
  bearing = RouteTracker(route).snap(gps.longitude, gps.latitude)[2]
  return abs((gps.bearingDeg - bearing + 180) % 360 - 180) <= MAX_HEADING_ERROR


class NavModel:
  def __init__(self):
    from openpilot.selfdrive.modeld.helpers import MODELS_DIR, load_oob
    from tinygrad.tensor import Tensor
    jits = load_oob(MODELS_DIR / 'navmodel_tinygrad.pkl')
    shape, dtype, device = jits['input_specs']['input_img']
    self.image = np.zeros(shape, dtype=dtype)
    self.host = Tensor(self.image, device='NPY')._buffer()
    self.input = Tensor(self.image, device=device).realize()
    self.outputs = {name: Tensor(np.zeros(s, dtype=t), device=d).realize() for name, (s, t, d) in jits['output_specs'].items()}
    self.model_run = jits['run']

  def run(self, image: np.ndarray) -> np.ndarray:
    self.image[:] = image.reshape(self.image.shape) / 255.
    self.input._buffer().copy_from(self.host)
    self.model_run(output_buffers=self.outputs, input_img=self.input)
    return self.outputs['outputs'].numpy().astype(np.float32).reshape(-1)[-FEATURE_LEN:]


class NavModelD:
  def __init__(self, model, maps=None):
    self.model = model
    self.maps = maps if maps is not None else MapsD(SCALE, arrow=False)

  def update(self, sm):
    msg = messaging.new_message('navModel', valid=False)
    image, timestamp = self.maps.update(sm)
    source = latest_gps_source(sm)
    if timestamp == 0 or source is None or not on_route(self.maps.route, sm[source]):
      return msg
    start = time.perf_counter()
    features = self.model.run(image)
    if not np.isfinite(features).all():
      cloudlog.error('navmodeld: features not finite')
      return msg
    msg.navModel.modelExecutionTime = time.perf_counter() - start
    msg.navModel.locationMonoTime = timestamp
    msg.navModel.features = features.tolist()
    msg.valid = True
    return msg


def main():
  assert SIZE == 256
  navmodeld = NavModelD(NavModel())
  pm = messaging.PubMaster(['navModel'])
  sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal', 'navRoute'])
  rk = Ratekeeper(FREQ, print_delay_threshold=None)
  try:
    while True:
      sm.update(0)
      msg = navmodeld.update(sm)
      msg.navModel.frameId = rk.frame
      pm.send('navModel', msg)
      rk.keep_time()
  finally:
    navmodeld.maps.close()


if __name__ == '__main__':
  main()
