"""Saved places to navigate to, kept on the device in the NavSavedPlaces param ([{name, latitude, longitude}, ...]).

They are where you live and work, so the param is neither logged nor backed up. A route's destination is sent to the
route service; the names never leave the device.
"""
import json
import math

PLACES = "NavSavedPlaces"
DESTINATION = "NavDestination"
MAX_PLACES = 20
MAX_NAME = 24
NOT_NAMES = ("end route", "destination")  # what the list and the title say themselves


def coordinates(place) -> tuple[float, float] | None:
  """(latitude, longitude) of a place, a destination or a saved GPS position (a dict or its JSON), None if unusable."""
  try:
    if isinstance(place, (str, bytes)):
      place = json.loads(place)
    lat, lon = float(place["latitude"]), float(place["longitude"])
  except (KeyError, TypeError, ValueError):
    return None
  if not (math.isfinite(lat) and math.isfinite(lon)) or abs(lat) > 90 or abs(lon) > 180 or (lat == 0 and lon == 0):
    return None
  return lat, lon


def load(params) -> list[dict]:
  """The saved places, without any that can't be used."""
  raw = params.get(PLACES)
  try:
    if isinstance(raw, (str, bytes)):
      raw = json.loads(raw)
  except ValueError:
    raw = None
  places = []
  for p in raw if isinstance(raw, list) else []:
    if (at := coordinates(p)) is not None and isinstance(p.get("name"), str) and p["name"].strip():
      places.append({"name": p["name"].strip()[:MAX_NAME], "latitude": at[0], "longitude": at[1]})
  return places[:MAX_PLACES]


def _free_name(name: str, taken: set[str]) -> str:
  """`name`, with a number after it if another place has it."""
  name = " ".join(name.split())[:MAX_NAME] or "Place"
  new, n = name, 2
  while new.lower() in taken or new.lower() in NOT_NAMES:
    end = f" {n}"
    new, n = name[:MAX_NAME - len(end)].rstrip() + end, n + 1
  return new


def add(params, name: str, at) -> str | None:
  """Save a place. The name it got, None if it can't be saved (no position, or the list is full)."""
  where, places = coordinates(at) if at is not None else None, load(params)
  if where is None or len(places) >= MAX_PLACES:
    return None
  name = _free_name(name, {p["name"].lower() for p in places})
  params.put(PLACES, [*places, {"name": name, "latitude": where[0], "longitude": where[1]}], block=True)
  return name


def rename(params, old: str, new: str) -> str | None:
  places = load(params)
  for p in places:
    if p["name"] == old:
      p["name"] = _free_name(new, {q["name"].lower() for q in places if q is not p})
      params.put(PLACES, places, block=True)
      return p["name"]
  return None


def delete(params, name: str) -> None:
  params.put(PLACES, [p for p in load(params) if p["name"] != name], block=True)


def go(params, name: str) -> bool:
  """Start a route to a saved place: navd picks the destination up within a second."""
  for p in load(params):
    if p["name"] == name:
      params.put(DESTINATION, {"latitude": p["latitude"], "longitude": p["longitude"]}, block=True)
      return True
  return False


def go_to(params, at) -> bool:
  """Start a route to a position (a typed address's match): navd picks it up within a second."""
  where = coordinates(at)
  if where is None:
    return False
  params.put(DESTINATION, {"latitude": where[0], "longitude": where[1]}, block=True)
  return True


def stop(params) -> None:
  params.remove(DESTINATION)


def current(params) -> str:
  """The name of the place the route goes to: "" without a route, "Destination" if it isn't a saved one."""
  at = coordinates(params.get(DESTINATION))
  if at is None:
    return ""
  for p in load(params):
    if abs(p["latitude"] - at[0]) < 1e-5 and abs(p["longitude"] - at[1]) < 1e-5:
      return p["name"]
  return "Destination"
