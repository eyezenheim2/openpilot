#!/usr/bin/env python3
import os
import time

import numpy as np
import requests

import openpilot.cereal.messaging as messaging
from openpilot.common.api import API_HOST, Api
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.navigation.route import along_path, bearing_difference, local_meters, path_bearing

REROUTE_DISTANCE = 25
MANEUVER_TRANSITION_THRESHOLD = 10
REROUTE_COUNTER_MIN = 3
# Under an upper deck (the Bay Bridge) the GPS sits up to 52 m beside the road, for a minute at a time, while the car
# still heads the way the route does. That isn't leaving the route, unless it's near a maneuver, where the car may have
# missed a turn or an exit that runs alongside at first.
DRIFT_DISTANCE = 60  # meters beside the route at most
DRIFT_BEARING = 25  # degrees between the car's bearing and the route's at most
DRIFT_MIN_SPEED = 11  # m/s; slower, in town, a parallel street is as likely
DRIFT_MANEUVER_DISTANCE = 300  # meters from the maneuvers behind and ahead at least
DRIFT_MAX = 120  # updates (seconds) in a row at most: longer, the car is on a frontage road after all
# A new route that starts against the direction of travel was planned on the wrong deck or the wrong side of the road.
WRONG_WAY_BEARING = 120  # degrees
WRONG_WAY_MIN_SPEED = 5  # m/s; slower, the bearing says little
WRONG_WAY_START = 100  # meters of the new route to judge
WRONG_WAY_RETRIES = 3  # then it's taken after all: turning around may be the only way
ROUTE_RESEND_PERIOD = 10  # updates (seconds); a restarted mapsd gets the route within this
RECOMPUTE_HOLD = 10  # updates (seconds) between route requests


def set_banner(instruction, banners, distance_to_maneuver):
  """Fill the banner fields from the banner to show now: the last one still ahead of the ego, else the first."""
  if not banners:
    return
  banner = next((b for b in reversed(banners) if distance_to_maneuver < b['distanceAlongGeometry']), banners[0])
  instruction.showFull = distance_to_maneuver < banner['distanceAlongGeometry']
  primary = banner['primary']
  instruction.maneuverPrimaryText = primary.get('text') or ''
  instruction.maneuverType = primary.get('type') or ''
  instruction.maneuverModifier = primary.get('modifier') or ''
  if banner.get('secondary') is not None:
    instruction.maneuverSecondaryText = banner['secondary']['text']


class RouteEngine:
  def __init__(self, sm, pm, params=None):
    self.sm = sm
    self.pm = pm
    self.params = params if params is not None else Params()

    self.last_position = None  # (longitude, latitude)
    self.last_bearing = None
    self.last_speed = 0.0

    self.nav_destination = None
    self.step_idx = None
    self.route = None
    self.route_geometry = None  # an (n, 2) array of (longitude, latitude) per step

    self.recompute_hold = 0
    self.reroute_counter = 0
    self.drift_counter = 0
    self.wrong_way_counter = 0

    self.mapbox_token = os.environ.get("MAPBOX_TOKEN")
    self.api = Api(self.params.get("DongleId")) if self.mapbox_token is None else None
    self.mapbox_host = "https://api.mapbox.com" if self.mapbox_token is not None else API_HOST.rstrip('/') + '/v1/nav'

  def update(self):
    self.sm.update(0)

    source = latest_gps_source(self.sm)
    if source is not None:
      gps = self.sm[source]
      self.last_position, self.last_bearing, self.last_speed = (gps.longitude, gps.latitude), gps.bearingDeg, gps.speed
    route = self.route
    try:
      self.recompute_route(gps_ok=source is not None)
      self.send_instruction()
    except Exception:
      cloudlog.exception("navd.failed_to_compute")
    # mapsd dedupes repeats, so a periodic resend is how a restarted mapsd gets the route
    if self.route is not route or self.sm.frame % ROUTE_RESEND_PERIOD == 0:
      self.send_route()

  def recompute_route(self, gps_ok: bool):
    if self.last_position is None:
      return

    destination = self.params.get("NavDestination")
    if destination is None:
      self.clear_route()
      self.recompute_hold = 0
      return
    new_destination = (destination['longitude'], destination['latitude'])

    # Don't recompute when GPS drifts in tunnels
    if not gps_ok and self.step_idx is not None:
      return

    self.recompute_hold -= 1
    if (self.should_recompute() or new_destination != self.nav_destination) and self.recompute_hold <= 0:
      self.recompute_hold = RECOMPUTE_HOLD
      rerouting = self.step_idx is not None and new_destination == self.nav_destination
      if self.calculate_route(new_destination) and rerouting:
        try:  # off the route: spoken directions say "Rerouting." (nav_speech.py)
          with open('/dev/shm/nav_reroute', 'w') as f:
            f.write(str(time.time()))
        except OSError:
          pass
      self.reroute_counter = 0

  def calculate_route(self, destination) -> bool:
    """Plan a route from here. False when the route shown stays as it was: the new one starts the wrong way."""
    assert self.last_position is not None
    rerouting = self.step_idx is not None and destination == self.nav_destination
    cloudlog.warning(f"Calculating route {self.last_position} -> {destination}")
    self.nav_destination = destination

    lang = self.params.get('LanguageSetting')
    if lang is not None:
      lang = lang.replace('main_', '')

    token = self.mapbox_token
    if self.api is not None:
      token = self.api.get_token()

    params = {
      'access_token': token,
      'geometries': 'geojson',
      'overview': 'full',
      'steps': 'true',
      'banner_instructions': 'true',
      'alternatives': 'false',
      'language': lang,
    }
    if self.last_bearing is not None:
      params['bearings'] = f"{(self.last_bearing + 360) % 360:.0f},90;"

    coords_str = ';'.join(f'{lon},{lat}' for lon, lat in (self.last_position, destination))
    url = self.mapbox_host + '/directions/v5/mapbox/driving-traffic/' + coords_str
    try:
      resp = requests.get(url, params=params, timeout=10)
      if resp.status_code != 200:
        cloudlog.event("API request failed", status_code=resp.status_code, text=resp.text, error=True)
      resp.raise_for_status()

      r = resp.json()
      if len(r['routes']):
        route = r['routes'][0]['legs'][0]['steps']
        geometry = [np.array(step['geometry']['coordinates'], dtype=np.float64).reshape((-1, 2)) for step in route]
        if rerouting and self.starts_wrong_way(geometry) and self.wrong_way_counter < WRONG_WAY_RETRIES:
          self.wrong_way_counter += 1
          cloudlog.warning("New route starts the wrong way, keeping the old one")
          return False
        self.drift_counter = self.wrong_way_counter = 0
        self.route, self.route_geometry = route, geometry
        self.step_idx = 0
      else:
        cloudlog.warning("Got empty route response")
        self.clear_route()

    except requests.exceptions.RequestException:
      cloudlog.exception("failed to get route")
      self.clear_route()
    return True

  def starts_wrong_way(self, geometry) -> bool:
    if self.last_bearing is None or self.last_speed < WRONG_WAY_MIN_SPEED:
      return False
    return bearing_difference(path_bearing(np.concatenate(geometry), WRONG_WAY_START / 2), self.last_bearing) > WRONG_WAY_BEARING

  def send_instruction(self):
    msg = messaging.new_message('navInstruction', valid=True)

    if self.step_idx is None:
      msg.valid = False
      self.pm.send('navInstruction', msg)
      return

    assert self.route is not None and self.route_geometry is not None and self.last_position is not None
    step = self.route[self.step_idx]
    along_geometry, _ = along_path(self.route_geometry[self.step_idx], self.last_position)
    distance_to_maneuver_along_geometry = step['distance'] - along_geometry

    # Banner instructions are for the following maneuver step, don't use empty last step
    banner_step = step
    if not len(banner_step['bannerInstructions']) and self.step_idx == len(self.route) - 1:
      banner_step = self.route[max(self.step_idx - 1, 0)]

    # Current instruction
    msg.navInstruction.maneuverDistance = distance_to_maneuver_along_geometry
    set_banner(msg.navInstruction, banner_step['bannerInstructions'], distance_to_maneuver_along_geometry)

    # Total remaining distance and time: the rest of this step, then every step after it
    remaining = 1.0 - along_geometry / max(step['distance'], 1)
    future = self.route[self.step_idx + 1:]
    msg.navInstruction.distanceRemaining = step['distance'] * remaining + sum(s['distance'] for s in future)
    msg.navInstruction.timeRemaining = step['duration'] * remaining + sum(s['duration'] for s in future)

    self.pm.send('navInstruction', msg)

    # Transition to next route segment
    if distance_to_maneuver_along_geometry < -MANEUVER_TRANSITION_THRESHOLD:
      if self.step_idx + 1 < len(self.route):
        self.step_idx += 1
        self.recompute_hold = 0
      else:
        cloudlog.warning("Destination reached")

        # Clear route if driving away from destination
        if np.linalg.norm(local_meters(self.last_position, self.nav_destination)) > REROUTE_DISTANCE:
          self.params.remove("NavDestination")
          self.clear_route()

  def send_route(self):
    coords = np.concatenate(self.route_geometry) if self.route_geometry is not None else np.empty((0, 2))
    msg = messaging.new_message('navRoute', valid=True)
    msg.navRoute.coordinates = [{'longitude': lon, 'latitude': lat} for lon, lat in coords.tolist()]
    self.pm.send('navRoute', msg)

  def clear_route(self):
    self.route = None
    self.route_geometry = None
    self.step_idx = None
    self.nav_destination = None

  def should_recompute(self):
    if self.step_idx is None:
      return True

    assert self.route is not None and self.route_geometry is not None and self.last_position is not None
    # Don't recompute in last segment, assume destination is reached
    if self.step_idx == len(self.route) - 1:
      return False

    # TODO: Check for going wrong way in segment
    along, lateral = along_path(self.route_geometry[self.step_idx], self.last_position)
    if lateral <= REROUTE_DISTANCE:
      self.reroute_counter = self.drift_counter = self.wrong_way_counter = 0
    elif self.drift_counter < DRIFT_MAX and self.gps_drifting(along, lateral):
      self.drift_counter += 1
    else:
      self.reroute_counter += 1
    return self.reroute_counter > REROUTE_COUNTER_MIN

  def gps_drifting(self, along: float, lateral: float) -> bool:
    """Beside the route, but heading its way at speed and far from any maneuver: the GPS is off, not the car."""
    if lateral > DRIFT_DISTANCE or self.last_speed < DRIFT_MIN_SPEED or self.last_bearing is None:
      return False
    if not DRIFT_MANEUVER_DISTANCE < along < self.route[self.step_idx]['distance'] - DRIFT_MANEUVER_DISTANCE:
      return False
    return bearing_difference(path_bearing(self.route_geometry[self.step_idx], along), self.last_bearing) <= DRIFT_BEARING


def main():
  pm = messaging.PubMaster(['navInstruction', 'navRoute'])
  sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal'])

  rk = Ratekeeper(1.0)
  route_engine = RouteEngine(sm, pm)
  while True:
    route_engine.update()
    rk.keep_time()


if __name__ == "__main__":
  main()
