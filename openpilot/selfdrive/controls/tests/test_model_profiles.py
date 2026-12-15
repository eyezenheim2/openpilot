"""A tuning profile per driving model, Chronos's the base (model_profiles.py)."""
import importlib

import pytest

from openpilot.selfdrive.controls.lib import model_profiles as mp


class FakeParams:
  def __init__(self, **v):
    self.v = dict(v)

  def get(self, k, return_default=False):
    if k not in self.v and return_default:
      return 2
    return self.v.get(k)

  def put(self, k, val):
    self.v[k] = val


def test_model_name():
  assert mp.model_name({"internalName": "CHRONOS", "displayName": "Chronos"}) == "CHRONOS"
  assert mp.model_name('{"internalName": "SHARP_CHEDDAR"}') == "SHARP_CHEDDAR"
  assert mp.model_name(None) == "" and mp.model_name("not json") == ""


def test_chronos_and_new_models_change_nothing():
  g = {"LIGHT_GAP": 1.0}
  assert mp.apply(g, "stop_line_assist", "CHRONOS") == {} and g["LIGHT_GAP"] == 1.0
  assert mp.apply(g, "stop_line_assist", "A_MODEL_NEVER_TUNED") == {} and g["LIGHT_GAP"] == 1.0
  assert mp.apply(g, "stop_line_assist", "") == {}


def test_scarab_has_its_own_profile_starting_from_chronos():
  assert "SCB" in mp.PROFILES  # Scarab's internalName is its short_name (fetcher.py / local_bundles.py)
  g = {"LIGHT_GAP": 1.0}
  assert mp.apply(g, "stop_line_assist", "SCB") == {} and g["LIGHT_GAP"] == 1.0
  # Crumbly Cheddar in the model list is the same model: Scarab's profile, trims and stops
  assert mp.model_name({"internalName": "CCM", "displayName": "Crumbly Cheddar Model (November 24, 2026)"}) == "SCB"
  assert mp.stops_name("CCM", "Crumbly Cheddar Model (November 24, 2026)") == "Scarab (SCB) (December 14, 2026)"
  assert mp.stops_name("CHRONOS", "Chronos (December 02, 2026)") == "Chronos (December 02, 2026)"


def test_a_profile_changes_only_its_own_constants(monkeypatch):
  monkeypatch.setitem(mp.PROFILES, "SHARP_CHEDDAR", {"stop_line_assist": {"LIGHT_GAP": 1.5}})
  g = {"LIGHT_GAP": 1.0, "TAIL_V": 2.5}
  assert mp.apply(g, "stop_line_assist", "SHARP_CHEDDAR") == {"LIGHT_GAP": 1.5}
  assert g == {"LIGHT_GAP": 1.5, "TAIL_V": 2.5}
  assert mp.apply({"LIGHT_GAP": 1.0}, "speed_lock", "SHARP_CHEDDAR") == {}
  monkeypatch.setitem(mp.PROFILES, "TYPO", {"stop_line_assist": {"LIGHT_GPA": 1.5}})
  with pytest.raises(KeyError):
    mp.apply({"LIGHT_GAP": 1.0}, "stop_line_assist", "TYPO")  # a misspelt name never passes silently


@pytest.mark.parametrize("module,part", [("openpilot.selfdrive.controls.lib.stop_line_assist", "stop_line_assist"),
                                         ("openpilot.selfdrive.controls.lib.closing_guard", "closing_guard"),
                                         ("openpilot.selfdrive.controls.lib.accel_boost", "accel_boost"),
                                         ("openpilot.selfdrive.car.speed_lock", "speed_lock")])
def test_every_profile_names_real_constants(module, part):
  g = vars(importlib.import_module(module))
  for model, parts in mp.PROFILES.items():
    for name in parts.get(part, {}):
      assert name.isupper() and name in g, f"{model}/{part}: {name}"


def test_trims_follow_the_model():
  p = FakeParams(PlantedDamping=3, PlantedCentering=1)
  assert mp.swap_trims(p, "CHRONOS") == "CHRONOS"  # first drive: the trims in use are Chronos's
  assert p.v["ModelTrims"]["CHRONOS"] == {"PlantedDamping": 3, "PlantedCentering": 1}
  assert mp.swap_trims(p, "CHRONOS") is None  # same model: nothing to do
  assert mp.swap_trims(p, "SHARP_CHEDDAR") == "SHARP_CHEDDAR"  # never driven: starts from Chronos's
  assert (p.v["PlantedDamping"], p.v["PlantedCentering"]) == (3, 1)
  p.v["PlantedDamping"] = 0  # tuned on Sharp Cheddar
  mp.swap_trims(p, "CHRONOS")
  assert (p.v["PlantedDamping"], p.v["PlantedCentering"]) == (3, 1)  # Chronos's back, untouched
  mp.swap_trims(p, "SHARP_CHEDDAR")
  assert p.v["PlantedDamping"] == 0  # Sharp Cheddar's own
  assert mp.swap_trims(FakeParams(), "") is None
