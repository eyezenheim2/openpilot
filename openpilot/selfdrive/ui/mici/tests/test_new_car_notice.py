from openpilot.selfdrive.ui.mici import new_car_notice


class P(dict):
  def remove(self, k):
    self.pop(k, None)


def test_text_fits_the_card():
  title, desc = new_car_notice.text("Honda Civic 2022 …A12345")
  assert title == "new car"
  lines = desc.split("\n")
  assert lines[0] == "Honda Civic 2022"
  assert "calibration reset" in desc and "remembered" in desc
  assert all(len(line) <= 21 for line in lines)


def test_shows_once():
  p = P(CarProfileNotice=b"Toyota Camry 2021")
  assert new_car_notice.take(p)[1].startswith("Toyota Camry 2021")
  assert new_car_notice.take(p) is None


def test_no_label():
  assert new_car_notice.text("")[1].startswith("this car")
