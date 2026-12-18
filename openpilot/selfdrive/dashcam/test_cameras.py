from openpilot.selfdrive.dashcam import cameras


def test_one_camera_is_unnamed_as_always():
  assert cameras.assign(['3-1.2'], {}) == {None: '3-1.2'}
  assert cameras.assign(['3-1.2'], {'right': '3-1.2'}) == {None: '3-1.2'}
  assert cameras.assign([], {}) == {}


def test_two_cameras_by_saved_ports_else_port_order():
  assert cameras.assign(['3-1.3', '3-1.2'], {}) == {'left': '3-1.2', 'right': '3-1.3'}  # not set up yet: port order
  assert cameras.assign(['3-1.2', '3-1.3'], {'left': '3-1.3', 'right': '3-1.2'}) == {'left': '3-1.3', 'right': '3-1.2'}
  # one saved, the other not: it gets a free role
  assert cameras.assign(['3-1.2', '3-1.4'], {'right': '3-1.2'}) == {'right': '3-1.2', 'left': '3-1.4'}
  # a saved camera that's unplugged doesn't hold its role
  assert cameras.assign(['3-1.2', '3-1.4'], {'left': '3-1.9'}) == {'left': '3-1.2', 'right': '3-1.4'}


def test_three_cameras():
  got = cameras.assign(['3-1.2', '3-1.3', '3-1.4'], {'rear': '3-1.2', 'left': '3-1.4'})
  assert got == {'rear': '3-1.2', 'left': '3-1.4', 'right': '3-1.3'}


def test_the_covered_camera_is_the_clearly_darker_one():
  assert cameras.darkest({'3-1.2': 12.0, '3-1.3': 110.0}) == '3-1.2'
  assert cameras.darkest({'3-1.2': 90.0, '3-1.3': 110.0}) is None  # not clearly darker: cover it properly
  assert cameras.darkest({'3-1.2': 12.0}) is None


def test_saved_roles_round_trip():
  class P:
    def __init__(self):
      self.d = {}

    def get(self, k):
      return self.d.get(k)

    def put(self, k, v):
      self.d[k] = v
  p = P()
  assert cameras.saved_roles(p) == {}
  cameras.save_roles({'left': '3-1.2', 'right': '3-1.3', 'junk': 'x'}, p)
  assert cameras.saved_roles(p) == {'left': '3-1.2', 'right': '3-1.3'}


def test_front_is_kept_when_set():
  saved = {'front': '3-1.1', 'left': '3-1.2', 'right': '3-1.3'}
  assert cameras.assign(['3-1.1', '3-1.2', '3-1.3'], saved) == saved
  assert cameras.assign(['3-1.1', '3-1.2', '3-1.3', '3-1.4'], saved)['rear'] == '3-1.4'  # a fourth: the rear



def test_turns_are_saved_with_the_roles_and_kept():
  class P:
    def __init__(self):
      self.d = {}

    def get(self, k):
      return self.d.get(k)

    def put(self, k, v):
      self.d[k] = v
  p = P()
  cameras.save_roles({'right': '3-1.4.2'}, p)
  cameras.save_turn('right', 90, p)
  assert cameras.saved_turns(p) == {'right': 90}
  assert cameras.saved_roles(p) == {'right': '3-1.4.2'}
  cameras.save_roles({'left': '3-1.2', 'right': '3-1.3'}, p)  # naming the cameras keeps the turn
  assert cameras.saved_turns(p) == {'right': 90}
  cameras.save_turn('right', 0, p)
  assert cameras.saved_turns(p) == {}
  p.put(cameras.PARAM, '{"turn": {"right": 45, "left": "x"}}')  # anything odd is ignored
  assert cameras.saved_turns(p) == {}


def test_flip_is_saved_and_kept():
  class P:
    def __init__(self):
      self.d = {}

    def get(self, k):
      return self.d.get(k)

    def put(self, k, v):
      self.d[k] = v
  p = P()
  cameras.save_flip('right', True, p)
  assert cameras.saved_flips(p) == {'right'}
  cameras.save_roles({'right': '3-1.4.2'}, p)
  cameras.save_turn('right', 90, p)
  assert cameras.saved_flips(p) == {'right'} and cameras.saved_turns(p) == {'right': 90}
  assert cameras.saved_roles(p) == {'right': '3-1.4.2'}
  cameras.save_flip('right', False, p)
  assert cameras.saved_flips(p) == set() and cameras.saved_turns(p) == {'right': 90}
