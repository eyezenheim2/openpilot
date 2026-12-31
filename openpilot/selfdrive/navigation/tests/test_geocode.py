import pytest

from openpilot.selfdrive.navigation import geocode

PHOTON = {"features": [
  {"geometry": {"coordinates": [-119.78, 36.74]}, "properties": {"housenumber": "123", "street": "Main St", "city": "Fresno", "state": "California"}},
  {"geometry": {"coordinates": [-119.7, 36.8]}, "properties": {"name": "Starbucks", "street": "Blackstone Ave", "city": "Fresno"}},
  {"geometry": {"coordinates": [0, 0]}, "properties": {"name": "Null Island"}},
]}
NOMINATIM = [{"lat": "36.74", "lon": "-119.78", "display_name": "123, Main Street, Downtown, Fresno, Fresno County, California, United States"}]


class Reply:
  def __init__(self, data):
    self.data = data

  def raise_for_status(self):
    pass

  def json(self):
    return self.data


def test_photon_matches_near_the_car():
  sent = []

  def get(url, params, headers, timeout):
    sent.append(params)
    return Reply(PHOTON)
  found = geocode.search(" 123  main st ", (36.7378, -119.7871), get)
  assert [f["name"] for f in found] == ["123 Main St, Fresno, California", "Starbucks, Blackstone Ave, Fresno"]
  assert sent[0]["q"] == "123 main st" and sent[0]["lat"] == "36.738"


def test_nominatim_when_photon_finds_nothing():
  def get(url, params, headers, timeout):
    assert "User-Agent" in headers
    return Reply({"features": []} if "photon" in url else NOMINATIM)
  assert geocode.search("123 main st fresno", None, get) == [{"name": "123, Main Street, Downtown, Fresno", "latitude": 36.74, "longitude": -119.78}]


def test_no_internet_raises_and_nothing_typed_is_nothing():
  def get(*a, **k):
    raise OSError("offline")
  with pytest.raises(OSError):
    geocode.search("anything", None, get)
  assert geocode.search("   ", None, get) == []
