from openpilot.selfdrive.navigation import nav_speech as ns

MI = ns.MI


def test_street_names_as_spoken():
  assert ns.street("N Blackstone Ave") == "North Blackstone Avenue"
  assert ns.street("I-5 S") == "I 5 South"
  assert ns.street("CA-99 N") == "California 99 North"
  assert ns.street("US-101") == "U.S. 101"
  assert ns.street("St Marys Rd") == "Saint Marys Road"
  assert ns.street("Shaw Ave") == "Shaw Avenue"


def test_distances():
  assert ns.distance_words(150, False) == "500 feet"
  assert ns.distance_words(250 * ns.FT, False) == "250 feet"
  assert ns.distance_words(0.25 * MI, False) == "a quarter mile"
  assert ns.distance_words(0.5 * MI, False) == "half a mile"
  assert ns.distance_words(1.0 * MI, False) == "1 mile"
  assert ns.distance_words(2.4 * MI, False) == "2.5 miles"
  assert ns.distance_words(420, True) == "400 meters"
  assert ns.distance_words(1500, True) == "1.5 kilometers"


def test_instructions():
  assert ns.instruction("turn", "right", "Blackstone Ave") == "turn right onto Blackstone Avenue"
  assert ns.instruction("off ramp", "slight right", "Shaw Ave") == "take the exit on the right toward Shaw Avenue"
  assert ns.instruction("fork", "left", "I-5 N") == "keep left toward I 5 North"
  assert ns.instruction("turn", "uturn", "") == "make a U-turn"
  assert ns.instruction("depart", "", "Main St") is None
  assert ns.arrival("right") == "Your destination is on the right."
  assert ns.arrival("") == "You have arrived."


def test_one_early_line_then_one_at_the_turn():
  d = ns.Directions()
  said = []
  for dist in range(1200, -20, -20):  # town speed, 13 m/s
    said += d.update("turn", "right", "Blackstone Ave", float(dist), 13.0, False)
  assert said == ["In three quarters of a mile, turn right onto Blackstone Avenue.",  # the route loading
                  "In half a mile, turn right onto Blackstone Avenue.", "Turn right onto Blackstone Avenue."]


def test_highway_calls_a_mile_ahead():
  d = ns.Directions()
  said = []
  for dist in range(2500, -20, -25):
    said += d.update("off ramp", "right", "Shaw Ave", float(dist), 30.0, False)
  assert said[0] == "In 1.5 miles, take the exit on the right toward Shaw Avenue."  # the route loading
  assert said[1] == "In 1 mile, take the exit on the right toward Shaw Avenue."
  assert said[2] == "Take the exit on the right toward Shaw Avenue." and len(said) == 3


def test_route_loading_parked_near_the_first_turn():
  d = ns.Directions()
  assert d.update("turn", "left", "Newhall St", 250 * ns.FT, 0.0, False) == ["In 250 feet, turn left onto Newhall Street."]
  said = []
  for dist in range(70, -10, -5):
    said += d.update("turn", "left", "Newhall St", float(dist), 8.0, False)
  assert said == ["Turn left onto Newhall Street."]


def test_route_loading_at_the_turn():
  d = ns.Directions()
  assert d.update("turn", "left", "Shaw Ave", 20.0, 0.0, False) == ["Turn left onto Shaw Avenue."]
  assert d.update("turn", "left", "Shaw Ave", 10.0, 3.0, False) == []


def test_arrival_once():
  d = ns.Directions()
  said = []
  for dist in (300, 200, 100, 50, 30, 10, 0, -5):
    said += d.update("arrive", "right", "123 Main St", float(dist), 8.0, False)
  assert said == ["Your destination is on the right."]


def test_write_line(tmp_path):
  import numpy as np
  name = ns.write_line("Turn right.", np.zeros(100, dtype=np.int16), 7, tmp_path / 'speech', tmp_path / 'say.json')
  assert (tmp_path / 'speech' / name).exists()
  import json
  d = json.loads((tmp_path / 'say.json').read_text())
  assert d['id'] == 7 and d['file'] == name and d['text'] == "Turn right."


def test_first_direction_as_soon_as_the_route_loads():
  d = ns.Directions()
  said = d.update("turn", "right", "Blackstone Ave", 2.1 * MI, 0.0, False)  # parked, route just picked
  assert said == ["In 2 miles, turn right onto Blackstone Avenue."]
  for dist in range(int(2.1 * MI), -20, -20):
    said += d.update("turn", "right", "Blackstone Ave", float(dist), 13.0, False)
  assert said == ["In 2 miles, turn right onto Blackstone Avenue.", "In half a mile, turn right onto Blackstone Avenue.",
                  "Turn right onto Blackstone Avenue."]


def test_first_direction_already_close_is_not_said_twice():
  d = ns.Directions()
  said = []
  for dist in range(700, -20, -20):
    said += d.update("turn", "left", "Shaw Ave", float(dist), 13.0, False)
  assert said == ["In half a mile, turn left onto Shaw Avenue.", "Turn left onto Shaw Avenue."]


def test_next_turns_wait_for_their_early_point():
  d = ns.Directions()
  d.update("turn", "right", "Blackstone Ave", 30.0, 10.0, False)
  assert d.update("turn", "left", "Shaw Ave", 2 * MI, 10.0, False) == []
