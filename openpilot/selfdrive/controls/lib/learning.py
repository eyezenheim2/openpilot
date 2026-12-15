"""The learning bar: how much of a driving model's stopping the comma has collected for tuning its profile
(model_profiles.py). Nothing here changes how the car drives: the stop recorder (stop_recorder.py) saves each stop
openpilot braked for, clean or with the driver stepping in, and once a model has enough the driver asks for a review
and its profile is tuned from them by hand (collect, then review: Dec 15 2026, the driver's choice).

Enough is GOALS stops of each kind for the model. The stops where the driver stepped in (brake or gas) count too and
matter most: they're where the profile is off.
"""
import json

STOPS_PATH = '/data/stop_ref/stops.jsonl'
GOALS = {'light': 20, 'sign': 10}  # stops of each kind for a review


def read_stops(path: str = STOPS_PATH) -> list[dict]:
  out = []
  try:
    with open(path) as f:
      for line in f:
        try:
          s = json.loads(line)
        except ValueError:
          continue  # a line cut short
        out.append({'model': s.get('model', ''), 'kind': s.get('kind'), 'driver': s.get('driver')})
  except OSError:
    pass
  return out


def progress(stops: list[dict], model: str) -> dict:
  """This model's collected stops: each kind's count, the driver's corrections and the bar's fill (0..1)."""
  mine = [s for s in stops if model and s.get('model') == model]
  counts = {k: sum(1 for s in mine if s.get('kind') == k) for k in GOALS}
  fill = sum(min(counts[k], g) for k, g in GOALS.items()) / sum(GOALS.values())
  return {'counts': counts, 'corrections': sum(1 for s in mine if s.get('driver')), 'fill': fill, 'ready': fill >= 1.0}


def label(p: dict) -> str:
  """'lights 12/20 signs 4/10 you 3' for the bar (you: the stops the driver stepped in on); 'ready for review' when full."""
  if p['ready']:
    return "ready for review" + (f" you {p['corrections']}" if p['corrections'] else "")
  c = p['counts']
  text = f"lights {min(c['light'], GOALS['light'])}/{GOALS['light']} signs {min(c['sign'], GOALS['sign'])}/{GOALS['sign']}"
  return text + (f" you {p['corrections']}" if p['corrections'] else "")
