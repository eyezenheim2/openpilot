"""A typed address to places to drive to: OpenStreetMap's address search, nearest to the car first.

Photon (photon.komoot.io), which ranks matches near a given position and handles a partial address ("123 main st");
OpenStreetMap's Nominatim if Photon fails or finds nothing. Both are free, need no key, and are fine for a search now and
then (Nominatim asks for a real User-Agent and at most one search a second). Only the typed text and, for Photon, the
car's rough position are sent; nothing is kept.
"""
import math

PHOTON = "https://photon.komoot.io/api/"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "openpilot-fork-navigation/1.0 (github.com/eyezenheim2/openpilot)"
TIMEOUT_S = 8.0
MAX_RESULTS = 6
MAX_LABEL = 60


def _num(x) -> float | None:
  try:
    v = float(x)
  except (TypeError, ValueError):
    return None
  return v if math.isfinite(v) else None


def _ok(lat, lon) -> bool:
  return lat is not None and lon is not None and abs(lat) <= 90 and abs(lon) <= 180 and not (lat == 0 and lon == 0)


def photon_label(p: dict) -> str:
  """"Starbucks, 123 Main St, Fresno, CA" from a Photon feature's properties."""
  street = " ".join(str(x) for x in (p.get("housenumber"), p.get("street")) if x)
  name = p.get("name")
  parts = [name] if name and name != street else []
  if street:
    parts.append(street)
  town = p.get("city") or p.get("town") or p.get("village") or p.get("district") or p.get("county")
  for x in (town, p.get("state")):
    if x and x not in parts:
      parts.append(x)
  return ", ".join(str(x) for x in parts)[:MAX_LABEL]


def parse_photon(data) -> list[dict]:
  out = []
  for f in (data or {}).get("features", []) if isinstance(data, dict) else []:
    try:
      lon, lat = (_num(v) for v in f["geometry"]["coordinates"][:2])
      label = photon_label(f.get("properties") or {})
    except (KeyError, TypeError, ValueError):
      continue
    if _ok(lat, lon) and label:
      out.append({"name": label, "latitude": lat, "longitude": lon})
  return out


def parse_nominatim(data) -> list[dict]:
  out = []
  for r in data if isinstance(data, list) else []:
    if not isinstance(r, dict):
      continue
    lat, lon = _num(r.get("lat")), _num(r.get("lon"))
    label = str(r.get("display_name") or "")
    # "123, Main Street, Downtown, Fresno, Fresno County, California, 93721, United States": the first few pieces
    label = ", ".join(x.strip() for x in label.split(",")[:4])[:MAX_LABEL]
    if _ok(lat, lon) and label:
      out.append({"name": label, "latitude": lat, "longitude": lon})
  return out


def dedupe(results: list[dict]) -> list[dict]:
  seen, out = set(), []
  for r in results:
    key = (r["name"].lower(), round(r["latitude"], 4), round(r["longitude"], 4))
    if r["name"].lower() in {o["name"].lower() for o in out}:  # the menu picks by label: labels must be unique
      continue
    if key not in seen:
      seen.add(key)
      out.append(r)
  return out[:MAX_RESULTS]


def search(query: str, near: tuple[float, float] | None = None, get=None) -> list[dict]:
  """[{name, latitude, longitude}, ...], best first; [] if nothing found. Raises if neither service answered."""
  query = " ".join(query.split())
  if not query:
    return []
  if get is None:
    import requests
    get = requests.get
  headers = {"User-Agent": USER_AGENT}
  errors = 0
  params = {"q": query, "limit": MAX_RESULTS, "lang": "en"}
  if near is not None:
    params.update(lat=f"{near[0]:.3f}", lon=f"{near[1]:.3f}")  # rough position: enough to rank, not to locate
  try:
    r = get(PHOTON, params=params, headers=headers, timeout=TIMEOUT_S)
    r.raise_for_status()
    found = dedupe(parse_photon(r.json()))
    if found:
      return found
  except Exception:
    errors += 1
  try:
    r = get(NOMINATIM, params={"q": query, "format": "jsonv2", "limit": MAX_RESULTS}, headers=headers, timeout=TIMEOUT_S)
    r.raise_for_status()
    return dedupe(parse_nominatim(r.json()))
  except Exception:
    if errors:
      raise
    return []
