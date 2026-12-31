from openpilot.selfdrive.navigation import places

SPOT = {"latitude": 38.0, "longitude": -122.0}


class FakeParams(dict):
  def put(self, key, value, block=False):
    self[key] = value

  def remove(self, key):
    self.pop(key, None)


def names(params):
  return [p["name"] for p in places.load(params)]


def test_add_rename_delete():
  params = FakeParams()
  assert [places.add(params, n, SPOT) for n in ("Home", " home ", "End route")] == ["Home", "home 2", "End route 2"]
  assert places.rename(params, "home 2", "Work") == "Work"
  assert places.rename(params, "nowhere", "x") is None
  places.delete(params, "Home")
  assert names(params) == ["Work", "End route 2"]


def test_go_and_stop():
  params = FakeParams()
  places.add(params, "Work", SPOT)
  assert places.current(params) == ""
  assert places.go(params, "Work") and params[places.DESTINATION] == SPOT
  assert places.current(params) == "Work"
  params.put(places.DESTINATION, {"latitude": 1.0, "longitude": 2.0})  # sent from comma connect
  assert places.current(params) == "Destination"
  places.stop(params)
  assert places.DESTINATION not in params and not places.go(params, "nowhere")


def test_unusable_data():
  for raw in ("x{", 5, [1, {}], [{"name": "A", "latitude": "q", "longitude": 1}], [{"name": " ", **SPOT}],
              [{"name": "A", "latitude": float("nan"), "longitude": 1}], [{"name": "A", "latitude": 91, "longitude": 1}]):
    assert places.load(FakeParams({places.PLACES: raw})) == []
  params = FakeParams()
  assert places.add(params, "A", None) is None
  assert places.add(params, "A", {"latitude": 0, "longitude": 0}) is None


def test_limits():
  params = FakeParams()
  for _ in range(places.MAX_PLACES + 5):
    places.add(params, "A very long name for a place to go", SPOT)
  assert len(names(params)) == len(set(names(params))) == places.MAX_PLACES
  assert all(len(n) <= places.MAX_NAME for n in names(params))


def test_go_to_an_address_match():
  params = FakeParams()
  assert places.go_to(params, {"name": "123 Main St, Fresno", "latitude": 36.74, "longitude": -119.78})
  assert params[places.DESTINATION] == {"latitude": 36.74, "longitude": -119.78}
  assert places.current(params) == "Destination"
  assert not places.go_to(FakeParams(), {"latitude": 0, "longitude": 0})
