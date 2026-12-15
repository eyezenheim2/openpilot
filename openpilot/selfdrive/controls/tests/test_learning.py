"""The learning bar's counts: a model's stops collected for a review of its profile (learning.py)."""
import json

from openpilot.selfdrive.controls.lib import learning

CHRONOS = "Chronos (December 02, 2026)"


def test_counts_only_this_models_stops(tmp_path):
  path = tmp_path / 'stops.jsonl'
  rows = [{'model': CHRONOS, 'kind': 'light'}] * 5 + [{'model': CHRONOS, 'kind': 'sign', 'driver': 'brake'}] * 2 + \
         [{'model': 'Sharp Cheddar', 'kind': 'light'}] * 7
  path.write_text('\n'.join(json.dumps(r) for r in rows) + '\n{"cut sh')
  p = learning.progress(learning.read_stops(str(path)), CHRONOS)
  assert p['counts'] == {'light': 5, 'sign': 2} and p['corrections'] == 2 and not p['ready']
  assert abs(p['fill'] - 7 / 30) < 1e-9
  assert learning.label(p) == "lights 5/20 signs 2/10 you 2"
  assert learning.progress(learning.read_stops(str(path)), 'Never Driven')['fill'] == 0.0
  assert learning.read_stops(str(tmp_path / 'none.jsonl')) == []


def test_full_and_past_the_goal():
  stops = [{'model': 'M', 'kind': 'light'}] * 30 + [{'model': 'M', 'kind': 'sign'}] * 10
  p = learning.progress(stops, 'M')
  assert p['fill'] == 1.0 and p['ready'] and learning.label(p) == "ready for review"
  p = learning.progress([{'model': 'M', 'kind': 'light'}] * 30, 'M')  # lights past their goal don't fill the signs' part
  assert abs(p['fill'] - 20 / 30) < 1e-9 and not p['ready']
