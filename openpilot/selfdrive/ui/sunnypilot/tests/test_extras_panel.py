"""The comma 3X's Extras page (selfdrive/ui/sunnypilot/layouts/settings/extras.py) shows settings by key from sunnylink's
settings_ui.json: every key it lists has to be there (else it silently drops off the page) and be a real param."""
import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]  # the openpilot folder
EXTRAS = ROOT / "selfdrive/ui/sunnypilot/layouts/settings/extras.py"


def sections():
  for node in ast.walk(ast.parse(EXTRAS.read_text(encoding="utf-8"))):
    if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "SECTIONS" for t in node.targets):
      return ast.literal_eval(node.value)
  raise AssertionError("no SECTIONS")


def sunnylink_keys():
  keys = set()

  def walk(o):
    if isinstance(o, dict):
      if "key" in o and "widget" in o:
        keys.add(o["key"])
      for v in o.values():
        walk(v)
    elif isinstance(o, list):
      for v in o:
        walk(v)
  walk(json.loads((ROOT / "sunnypilot/sunnylink/settings_ui.json").read_text(encoding="utf-8")))
  return keys


def test_every_key_is_in_sunnylink_and_a_param():
  listed = sunnylink_keys()
  params = set(re.findall(r'\{"(\w+)",', (ROOT / "common/params_keys.h").read_text(encoding="utf-8")))
  keys = [k for _, ks in sections() for k in ks]
  assert keys
  assert [k for k in keys if k not in listed] == []
  assert [k for k in keys if k not in params] == []


def test_no_key_twice():
  keys = [k for _, ks in sections() for k in ks]
  assert len(keys) == len(set(keys))
