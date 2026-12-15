"""A tuning profile for each driving model. The comma knows which model it runs (ModelManager_ActiveBundle's
internalName, e.g. CHRONOS), and each model gets its own copy of the hand-tuned settings:

- stopping for red lights and stop signs (stop_line_assist.py), the closing guard (closing_guard.py),
  Speed Lock (speed_lock.py) and the gas boost (accel_boost.py): the constants written in those files are Chronos's
  profile, tuned on Chronos drives (Dec 2026). Another model's profile lists only what it changes from Chronos's, by the
  constant's name. A model with no profile drives with Chronos's (the driver's choice, Dec 15 2026: "every new profile,
  use Chronos profile as a base").
- planted steering's damping and centering trims (PlantedDamping / PlantedCentering, set on the screen or in
  sunnylink): remembered per model (ModelTrims). Switching models saves the old model's trims and brings back the new
  one's; a model never driven yet starts from Chronos's.

Each file applies its profile once when its process starts (each drive), so a model switched between drives is
picked up on the next drive. Only constants are replaced: a value computed from one when the file loads keeps
Chronos's number, so a profile changes the constants that are used directly.

To tune a model: add (or edit) its entry in PROFILES, e.g.
  "SHARP_CHEDDAR": {"stop_line_assist": {"LIGHT_COMFORT_DECEL": 1.2}},
"""
import json

BASE = "CHRONOS"
BUNDLE_PARAM = "ModelManager_ActiveBundle"
TRIMS_PARAM = "ModelTrims"  # {"CHRONOS": {"PlantedDamping": 2, "PlantedCentering": 2}, ...}
TRIMS_MODEL_PARAM = "ModelTrimsModel"  # the model the trims on the screen belong to
TRIM_KEYS = ("PlantedDamping", "PlantedCentering")

# model internalName -> file -> {constant: value}. Chronos's is the files themselves.
PROFILES: dict[str, dict[str, dict[str, object]]] = {
  BASE: {},
  # Scarab (comma's openpilot 1.0 model, the same weights as Crumbly Cheddar), opened Dec 15 2026: Chronos's settings
  # to start; its own stops and planted trims are kept apart from Chronos's, and it's tuned here after a review
  "SCB": {},
}

# a model listed under another name that is the same model: internalName -> (the profile's internalName, its name in
# the stops). Crumbly Cheddar in sunnypilot's list (CCM) is Scarab's weights, so it shares Scarab's profile, trims and stops.
SAME_AS = {"CCM": ("SCB", "Scarab (SCB) (December 14, 2026)")}


def stops_name(internal_name: str, display_name: str) -> str:
  """The name a model's stops are saved under: the profile's model's, for a model that is the same as another."""
  return SAME_AS[internal_name][1] if internal_name in SAME_AS else display_name


def model_name(bundle) -> str:
  """The internalName out of the active bundle (a dict, or its JSON), '' when there's none."""
  if isinstance(bundle, (bytes, str)):
    try:
      bundle = json.loads(bundle)
    except ValueError:
      return ""
  if isinstance(bundle, dict):
    name = str(bundle.get("internalName") or "")
    return SAME_AS[name][0] if name in SAME_AS else name
  return ""


def active_model(params=None) -> str:
  try:
    if params is None:
      from openpilot.common.params import Params
      params = Params()
    return model_name(params.get(BUNDLE_PARAM))
  except Exception:
    return ""  # no params (a PC, a test): Chronos's


def profile_for(model: str, part: str) -> dict[str, object]:
  """What `part` (a file's name) changes from Chronos's for this model: nothing for Chronos or a model with no profile."""
  return dict(PROFILES.get(model, {}).get(part, {}))


def apply(g: dict, part: str, model: str | None = None) -> dict[str, object]:
  """Replace the file's constants (its globals()) with the model's profile. Returns what changed."""
  if model is None:
    model = active_model()
  changes = profile_for(model, part)
  for name, value in changes.items():
    if not name.isupper() or name not in g:
      raise KeyError(f"model profile {model}/{part}: no constant {name}")
    g[name] = value
  if changes:
    try:
      from openpilot.common.swaglog import cloudlog
      cloudlog.info(f"model profile {model}: {part} {changes}")
    except Exception:
      pass
  return changes


def swap_trims(params, model: str | None = None) -> str | None:
  """At the start of a drive: if the model changed since the last drive, keep the old model's trims and bring back
  the new one's (Chronos's for a model never driven). Returns the model switched to, or None when nothing changed."""
  if model is None:
    model = active_model(params)
  if not model:
    return None
  last = params.get(TRIMS_MODEL_PARAM)
  last = last.decode() if isinstance(last, bytes) else (last or "")
  if last == model:
    return None
  saved = params.get(TRIMS_PARAM)
  if isinstance(saved, (bytes, str)):
    try:
      saved = json.loads(saved)
    except ValueError:
      saved = None
  saved = dict(saved) if isinstance(saved, dict) else {}
  current = {k: params.get(k, return_default=True) for k in TRIM_KEYS}
  if last:
    saved[last] = current
  elif BASE not in saved:
    saved[BASE] = current  # the first time: the trims in use are Chronos's
  new = saved.get(model) or saved.get(BASE) or current
  for k in TRIM_KEYS:
    if k in new and new[k] is not None:
      params.put(k, int(new[k]))
  saved[model] = {k: new.get(k) for k in TRIM_KEYS}
  params.put(TRIMS_PARAM, saved)
  params.put(TRIMS_MODEL_PARAM, model)
  return model
