from openpilot.selfdrive.navigation import nav_speech as ns

MI, FT = ns.MI, ns.FT


def spoken(says):
  return [" ".join(s.parts) for s in says]


def test_street_names_for_the_screen():
  assert ns.street("N Blackstone Ave") == "North Blackstone Avenue"
  assert ns.street("I-5 S") == "I 5 South"
  assert ns.street("CA-99 N") == "California 99 North"
  assert ns.street("US-101") == "U.S. 101"
  assert ns.street("St Marys Rd") == "Saint Marys Road"


def test_distances_google_maps_style():
  assert ns.distance_clip(150, False) == "In 500 feet,"
  assert ns.distance_clip(250 * FT, False) == "In 250 feet,"
  assert ns.distance_clip(0.25 * MI, False) == "In a quarter mile,"
  assert ns.distance_clip(0.5 * MI, False) == "In half a mile,"
  assert ns.distance_clip(1.0 * MI, False) == "In 1 mile,"
  assert ns.distance_clip(2.4 * MI, False) == "In 2.5 miles,"
  assert ns.distance_clip(12.3 * MI, False) == "In 12 miles,"
  assert ns.distance_clip(80 * MI, False) is None
  assert ns.distance_clip(420, True) == "In 400 meters,"
  assert ns.distance_clip(1500, True) == "In 1.5 kilometers,"


def test_every_distance_said_has_a_clip():
  clips = set(ns.NAV_CLIPS)
  for metric in (False, True):
    for m in range(0, 60000, 7):
      c = ns.distance_clip(float(m), metric)
      assert c is None or c in clips, (m, metric, c)


def test_every_action_said_has_a_clip():
  clips = set(ns.NAV_CLIPS)
  kinds = ['turn', 'merge', 'on ramp', 'off ramp', 'fork', 'roundabout', 'rotary', 'roundabout turn', 'exit roundabout',
           'continue', 'new name', 'end of road', 'notification', '']
  mods = ['right', 'left', 'slight right', 'slight left', 'sharp right', 'sharp left', 'uturn', 'straight', '']
  for k in kinds:
    for mod in mods:
      for w in ns.action(k, mod) or []:
        assert (w if w.endswith(',') else w + ".") in clips, (k, mod, w)
  for mod in mods:
    assert ns.arrival(mod) in clips


def test_google_maps_words():
  assert ns.action("turn", "slight right") == ["Slight right"]
  assert ns.action("turn", "uturn") == ["Make a U-turn"]
  assert ns.action("off ramp", "right") == ["Take the exit on the right"]
  assert ns.action("fork", "left") == ["Keep left"]
  assert ns.action("roundabout", "left") == ["At the roundabout,", "Turn left"]
  assert ns.caption("turn", "right", "Blackstone Ave") == "Turn right onto Blackstone Avenue"
  assert ns.caption("turn", "left", "Turn left") == "Turn left"  # an unnamed street
  assert ns.caption("off ramp", "right", "Shaw Ave") == "Take the exit on the right toward Shaw Avenue"
  assert ns.caption("roundabout", "left", "Main St") == "At the roundabout, turn left onto Main Street"


def test_route_loads_far_then_early_then_now():
  d = ns.Directions()
  said = d.update("turn", "right", "Blackstone Ave", 2.1 * MI, 0.0, False)  # parked, route just picked
  assert spoken(said) == ["In 2 miles, Turn right."]
  assert said[0].text == "In 2 miles, turn right onto Blackstone Avenue"
  for dist in range(int(2.1 * MI), -20, -20):
    said += d.update("turn", "right", "Blackstone Ave", float(dist), 13.0, False)
  assert spoken(said) == ["In 2 miles, Turn right.", "In half a mile, Turn right.", "Turn right."]


def test_route_loading_parked_near_the_first_turn():
  d = ns.Directions()
  assert spoken(d.update("turn", "left", "Newhall St", 250 * FT, 0.0, False)) == ["In 250 feet, Turn left."]
  said = []
  for dist in range(70, -10, -5):
    said += d.update("turn", "left", "Newhall St", float(dist), 8.0, False)
  assert spoken(said) == ["Turn left."]


def test_route_loading_at_the_turn():
  d = ns.Directions()
  assert spoken(d.update("turn", "left", "Shaw Ave", 20.0, 0.0, False)) == ["Turn left."]
  assert d.update("turn", "left", "Shaw Ave", 10.0, 3.0, False) == []


def test_highway_calls_a_mile_ahead():
  d = ns.Directions()
  d.update("turn", "right", "Main St", 30.0, 30.0, False)  # the route's first turn, said
  said = []
  for dist in range(2500, -20, -25):
    said += d.update("off ramp", "right", "Shaw Ave", float(dist), 30.0, False)
  assert spoken(said) == ["In 1 mile, Take the exit on the right.", "Take the exit on the right."]


def test_next_turns_wait_for_their_early_point():
  d = ns.Directions()
  d.update("turn", "right", "Blackstone Ave", 30.0, 10.0, False)
  assert d.update("turn", "left", "Shaw Ave", 2 * MI, 10.0, False) == []


def test_arrival_once():
  d = ns.Directions()
  said = []
  for dist in (300, 200, 100, 50, 30, 10, 0, -5):
    said += d.update("arrive", "right", "123 Main St", float(dist), 8.0, False)
  assert spoken(said) == ["Your destination is on the right."]
