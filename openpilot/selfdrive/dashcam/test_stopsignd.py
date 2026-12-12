import json
import numpy as np

from openpilot.selfdrive.dashcam import stopsignd as s


def _out(box_px: float, cells=(100, 101), cls=s.STOP_CLASS, conf=0.9):
  out = np.zeros((3549, 85), np.float32)
  out[:, 2:4] = np.log(4.0)
  for i in cells:
    out[i, 2:4] = np.log(box_px / 8.0)  # stride-8 cells: box_px at the model's scale
    out[i, 4], out[i, 5 + cls] = conf, conf
  return out


def test_finds_a_close_stop_sign_once():
  found = s.find_stop_signs(_out(32), ratio=416 / 640, img_h=360)
  assert len(found) == 1
  score, (x0, y0, x1, y1) = found[0]
  assert round(score, 2) == 0.81 and abs((y1 - y0) - 32 / (416 / 640)) <= 2


def test_ignores_far_signs_other_classes_and_unsure_ones():
  assert s.find_stop_signs(_out(4), ratio=416 / 640, img_h=360) == []  # ~6 px tall: too far away
  assert s.find_stop_signs(_out(32, cls=0), ratio=416 / 640, img_h=360) == []  # a person
  assert s.find_stop_signs(_out(32, conf=0.6), ratio=416 / 640, img_h=360) == []  # 0.36 < MIN_SCORE


def test_payload_round_trip():
  assert not s.parse(s.payload([]))
  raw = s.payload([(0.876, (10, 20, 50, 80))])
  assert s.parse(raw) and raw[:4] == bytes((s.YOLO_VERSION, 1, 88, 15))  # the first four as before
  assert not s.parse(bytes((2, 1)))  # another version


def test_confirm_needs_two_hits_close_together():
  c = s.Confirm()
  assert not c.update(True, 0.0)
  assert c.update(True, 0.25)
  assert not c.update(False, 0.5)
  assert not c.update(True, 5.0)  # the old hits expired


def test_yuv_to_rgb_greys_and_red():
  y = np.full((4, 4), 126, np.uint8)
  grey = s.yuv_to_rgb(y, np.full((2, 2), 128, np.uint8), np.full((2, 2), 128, np.uint8))
  assert grey.shape == (4, 4, 3) and np.all(np.abs(grey.astype(int) - 128) <= 1)
  red = s.yuv_to_rgb(np.full((4, 4), 81, np.uint8), np.full((2, 2), 90, np.uint8), np.full((2, 2), 240, np.uint8))
  r, g, b = (int(v) for v in red[0, 0])
  assert r > 230 and g < 20 and b < 20


def test_frame_shrinker_reads_nv12():
  class Buf:
    width, height, stride = 1928, 1208, 2048
    uv_offset = stride * height
    data = np.concatenate((np.full(stride * height, 126, np.uint8), np.full(stride * height // 2, 128, np.uint8))).tobytes()
  rgb = s.FrameShrinker()(Buf())
  assert rgb.shape[1] <= 640 and rgb.shape[0] <= 400 and max(rgb.shape[:2]) >= 398
  assert np.all(np.abs(rgb.astype(int) - 128) <= 1)


class _Params:
  def __init__(self, **v):
    self.v = v

  def get_bool(self, k):
    return self.v.get(k, False)


def test_only_with_the_small_model():
  assert s.small_model(_Params())
  assert not s.small_model(_Params(ChestnutActive=True))
  assert not s.small_model(_Params(ChestnutLoading=True))


def test_stop_line_assist_takes_the_front_camera_stop_sign():
  from openpilot.selfdrive.controls.lib import stop_line_assist as sla

  class SM(dict):
    def __init__(self):
      super().__init__()
      self.logMonoTime = {sla.TSR_SERVICE: 0, sla.YOLO_SERVICE: 0}

  a = sla.StopLineAssist.__new__(sla.StopLineAssist)
  a.t, a.sign_seen_t, a.tsr_mono, a.yolo_mono = 10.0, -1e9, 0, 0
  sm = SM()
  sm[sla.YOLO_SERVICE] = s.payload([])
  sm.logMonoTime[sla.YOLO_SERVICE] = 1
  a._update_sign(sm)
  assert not a._sign_confirmed()
  sm[sla.YOLO_SERVICE] = s.payload([(0.9, (0, 0, 40, 40))])
  sm.logMonoTime[sla.YOLO_SERVICE] = 2
  a._update_sign(sm)
  assert a._sign_confirmed()
  assert sla.YOLO_VERSION == s.YOLO_VERSION and sla.YOLO_SERVICE == s.SERVICE


def test_with_yolo_on_the_cars_own_stop_signs_are_ignored():
  from openpilot.selfdrive.controls.lib import stop_line_assist as sla

  class SM(dict):
    def __init__(self):
      super().__init__()
      self.logMonoTime = {sla.TSR_SERVICE: 1, sla.YOLO_SERVICE: 0}

  a = sla.StopLineAssist.__new__(sla.StopLineAssist)
  a.t, a.sign_seen_t, a.tsr_mono, a.yolo_mono, a.yolo_only = 10.0, -1e9, 0, 0, True
  sm = SM()
  sm[sla.TSR_SERVICE] = bytes((sla.TSR_VERSION, sla.TSR_STOP))
  a._update_sign(sm)
  assert not a._sign_confirmed()
  a.yolo_only, a.tsr_mono = False, 0
  a._update_sign(sm)
  assert a._sign_confirmed()


def test_yolo_sign_is_remembered_longer():
  from openpilot.selfdrive.controls.lib import stop_line_assist as sla

  class SM(dict):
    def __init__(self):
      super().__init__()
      self.logMonoTime = {sla.TSR_SERVICE: 0, sla.YOLO_SERVICE: 1}

  a = sla.StopLineAssist.__new__(sla.StopLineAssist)
  a.t, a.sign_seen_t, a.tsr_mono, a.yolo_mono, a.yolo_seen_t = 10.0, -1e9, 0, 0, -1e9
  sm = SM()
  sm[sla.YOLO_SERVICE] = s.payload([(0.9, (0, 0, 40, 40))])
  a._update_sign(sm)
  a.t += sla.SIGN_MEMORY + 1.0  # past the car's own memory: YOLO's still counts
  assert a._sign_confirmed()
  a.t += sla.YOLO_SIGN_MEMORY
  assert not a._sign_confirmed()


def test_two_sightings_half_a_second_apart_with_one_missed_between():
  c = s.Confirm()
  assert not c.update(True, 0.0)
  assert not c.update(False, 0.45)
  assert c.update(True, 0.9 + 0.45)  # ~2 checks a second, one missed: still a stop sign


def test_cameras_take_turns_until_one_sees_a_sign():
  t = s.Turns()
  assert [t.pick(0.0) for _ in range(4)] == ['narrow', 'wide', 'narrow', 'wide']
  cam = t.pick(1.0)  # narrow
  t.result(cam, found=True, confirmed=False, now=1.0)
  assert [t.pick(1.5), t.pick(2.0)] == ['narrow', 'narrow']  # it found it first: it keeps looking
  t.result('narrow', found=True, confirmed=True, now=2.0)
  assert [t.pick(2.5), t.pick(3.0)] == ['wide', 'narrow']  # confirmed: turns again


def test_turns_give_up_the_hold_after_the_window():
  t = s.Turns(hold=2.5)
  t.pick(0.0)
  t.result('wide', found=True, confirmed=False, now=0.0)
  assert t.pick(1.0) == 'wide'
  assert t.pick(3.0) != 'wide' or t.pick(3.5) != 'wide'


def test_turns_without_a_wide_camera():
  t = s.Turns()
  assert [t.pick(0.0, ['narrow']) for _ in range(3)] == ['narrow'] * 3
  assert t.pick(0.0, []) is None


def test_usb_front_camera_is_live_while_its_frames_keep_coming(tmp_path):
  import os
  f = tmp_path / 'front.jpg'
  jpeg, mtime, live = s.read_frame(f, 0, 1000.0)
  assert jpeg is None and not live  # nothing plugged in: the road cameras
  f.write_bytes(b'jpeg')
  os.utime(f, ns=(1000 * 10**9, 1000 * 10**9))
  jpeg, mtime, live = s.read_frame(f, 0, 1000.2)
  assert jpeg == b'jpeg' and live
  jpeg, mtime, live = s.read_frame(f, mtime, 1000.5)
  assert jpeg is None and live  # no new frame yet, but still plugged in: the road cameras stay skipped
  jpeg, _, live = s.read_frame(f, mtime, 1000.0 + s.FRAME_MAX_AGE + 0.5)
  assert jpeg is None and not live  # unplugged / recorder off: back to the road cameras


def test_message_builds_with_the_real_schema():
  # a drive log had every check fail: new_message('customReservedRawData2') can't init a Data field
  from openpilot.cereal import log

  class _Messaging:
    @staticmethod
    def new_message(service, **kw):
      assert service is None  # init(service) on a Data field throws
      return log.Event.new_message(**kw)

  raw = s.payload([(0.876, (10, 20, 50, 80))])
  msg = s.build_message(_Messaging, raw)
  assert msg.which() == s.SERVICE and bytes(getattr(msg, s.SERVICE)) == raw and msg.valid
  with log.Event.from_bytes(msg.to_bytes()) as back:
    assert s.parse(bytes(getattr(back, s.SERVICE)))


# ---- red lights (wide camera)

def _light(colour: str, night: bool = False) -> np.ndarray:
  """A 400x640 dark picture with a traffic light in the middle: three lamps, one lit."""
  rgb = np.full((400, 640, 3), 20, np.uint8)
  rgb[100:160, 310:330] = 35  # the housing
  lamp = {'red': (0, (255, 40, 30)), 'yellow': (1, (255, 190, 20)), 'green': (2, (40, 255, 170))}[colour]
  y = 102 + 19 * lamp[0]
  rgb[y:y + 16, 312:328] = lamp[1]
  if night:  # blown out to white in the middle, the colour only in the ring
    rgb[y + 4:y + 12, 316:324] = 255
  return rgb


BOX = (310, 100, 330, 160)


def test_light_colours():
  for c in ('red', 'yellow', 'green'):
    assert s.red_yellow_green(_light(c), BOX) == c
    assert s.red_yellow_green(_light(c, night=True), BOX) == c
  dark = np.full((400, 640, 3), 20, np.uint8)
  assert s.red_yellow_green(dark, BOX) is None  # nothing lit: not sure


def test_red_light_only_ours_and_green_cancels():
  rgb = _light('red')
  assert s.find_red_light([(0.6, BOX)], rgb) == 0.6
  assert s.find_red_light([(0.6, (10, 100, 30, 160))], rgb) is None  # off to the side: a cross street's
  both = rgb.copy()
  both[:, 60:] = np.maximum(rgb[:, 60:], _light('green')[:, :-60])  # a green light 60 px to its right (a red arrow beside our green)
  green_box = (370, 100, 390, 160)
  assert s.find_red_light([(0.6, BOX), (0.5, green_box)], both) is None


def test_payload_red_light():
  raw = s.payload([], 0.71)
  assert not s.parse(raw) and s.parse_red(raw) and raw[5] == 71
  assert not s.parse_red(s.payload([]))
  assert not s.parse_red(bytes((s.YOLO_VERSION, 0, 0, 0)))  # an old 4-byte message


def test_red_lights_use_the_wide_camera():
  t = s.Turns()
  assert s.pick_cam(False, True, False, ['narrow', 'wide'], t, 0.0, 1) == 'wide'
  assert s.pick_cam(False, True, True, ['narrow', 'wide'], t, 0.0, 1) == 'wide'  # the USB camera isn't needed
  assert s.pick_cam(False, True, False, ['narrow'], t, 0.0, 1) is None  # no wide camera: no red lights
  assert {s.pick_cam(True, True, True, ['narrow', 'wide'], t, 0.0, n) for n in (1, 2)} == {'usb', 'wide'}
  assert s.pick_cam(True, False, True, ['narrow', 'wide'], t, 0.0, 1) == 'usb'  # stop signs only: as before


def test_red_light_needs_checks_in_a_row():
  c = s.InARow(2)
  assert not c.update(True)
  assert not c.update(False)  # a gap: start over
  assert not c.update(True)
  assert c.update(True) and c.update(True)


def test_lights_log_describes_every_light(tmp_path):
  rgb = _light('red')
  side = (10, 100, 30, 160)
  out = s.describe_lights([(0.6, BOX), (0.4, side)], rgb)
  assert out[0]['colour'] == 'red' and out[0]['ours'] and out[0]['lit']['red'] > 0 and out[0]['px'] == 20 * 60
  assert not out[1]['ours'] and out[1]['colour'] is None and out[1]['lit'] == {'red': 0, 'yellow': 0, 'green': 0}
  s.log_lights({'lights': out}, tmp_path)
  s.log_lights({'lights': []}, tmp_path)
  (f,) = tmp_path.iterdir()
  lines = f.read_text().splitlines()
  assert len(lines) == 2 and json.loads(lines[0])['lights'][0]['colour'] == 'red'


def test_colour_from_counts_matches_red_yellow_green():
  for c in ('red', 'yellow', 'green'):
    assert s.colour_from_counts(*s.colour_counts(_light(c), BOX)) == c
  assert s.colour_from_counts({'red': 0, 'yellow': 0, 'green': 0}, 0) is None


def test_red_light_only_in_the_top_half():
  rgb = np.full((400, 640, 3), 20, np.uint8)
  rgb[262:278, 312:328] = (255, 40, 30)  # a red lamp low in the picture: a brake light, not a traffic light
  low = (310, 260, 330, 280)
  assert s.red_yellow_green(rgb, low) == 'red'
  assert s.find_red_light([(0.6, low)], rgb) is None
  assert not s.describe_lights([(0.6, low)], rgb)[0]['ours']
  assert s.find_red_light([(0.6, BOX)], _light('red')) == 0.6  # the same lamp up top counts


def test_light_box_wider_to_the_right_but_not_the_edge_thing():
  w, h = 640, 360
  assert s.in_our_box((518, 71, 532, 105), w, h)  # a light on a far-right pole (0.82 across)
  assert not s.in_our_box((567, 57, 639, 245), w, h)  # the tall thing at the right edge, there all drive
  assert not s.in_our_box((300, 40, 330, 200), w, h)  # too tall to be a traffic light, even in the middle


def test_light_state_green_wins_then_red_then_yellow():
  rgb = np.full((400, 640, 3), 20, np.uint8)
  for x, col in ((200, (255, 40, 30)), (300, (255, 190, 20)), (400, (40, 255, 170))):
    rgb[102:118, x + 2:x + 18] = col
  red, yellow, green = (200, 100, 220, 160), (300, 100, 320, 160), (400, 100, 420, 160)
  assert s.light_state([(0.5, red), (0.6, yellow), (0.7, green)], rgb) == ('green', 0.7)
  assert s.light_state([(0.5, red), (0.6, yellow)], rgb) == ('red', 0.5)
  assert s.light_state([(0.6, yellow)], rgb) == ('yellow', 0.6)
  assert s.light_state([], rgb) == (None, None)


def test_red_tracker_long_yellow_is_red():
  t = s.RedTracker(needed=2, hold=4.0, gap=1.6)
  assert not t.update('yellow', 0.0)
  assert not t.update('yellow', 0.7)
  assert not t.update(None, 1.4)  # missed once: a short gap keeps the count
  assert not t.update('yellow', 2.1)
  assert not t.update('yellow', 3.5)
  assert t.update('yellow', 4.2)  # 4 s of red-or-yellow: a red that reads orange
  assert not t.update('green', 4.9)  # green starts over
  assert not t.update('yellow', 5.6)


def test_red_tracker_gap_starts_over_and_red_in_a_row_is_quick():
  t = s.RedTracker(needed=2, hold=4.0, gap=1.6)
  t.update('yellow', 0.0)
  t.update('yellow', 1.0)
  t.update(None, 3.0)  # lost it for 2 s
  assert not t.update('yellow', 3.7)
  assert not t.update('yellow', 6.0)  # 2.3 s gap again
  assert not t.update('red', 6.7)
  assert t.update('red', 7.4)  # red twice in a row: right away
  assert not t.update(None, 8.1)


def _scene(lamps, h=360, w=640, bg=(140, 150, 160)):
  """A daytime picture: grey-blue sky, a black housing round each lamp ((cx, cy, r, colour))."""
  rgb = np.zeros((h, w, 3), np.uint8)
  rgb[:] = bg
  yy, xx = np.mgrid[0:h, 0:w]
  for cx, cy, r, col in lamps:
    rgb[cy - 3 * r:cy + 3 * r, cx - 2 * r:cx + 2 * r] = (15, 15, 15)  # the housing
    rgb[(yy - cy) ** 2 + (xx - cx) ** 2 <= r * r] = col
  return rgb


def test_lamp_finder_reads_a_red_light_without_yolo():
  rgb = _scene([(320, 80, 4, (255, 90, 40))])  # a red LED that the camera sees orange-red
  lamps = s.find_lamps(rgb)
  assert len(lamps) == 1
  state, score = s.light_state(lamps, rgb)
  assert state in ('red', 'yellow') and score > 0.5  # red, or orange: the tracker's 4 s rule covers that


def test_lamp_finder_green_and_what_it_ignores():
  rgb = _scene([(300, 80, 4, (40, 255, 170))])
  assert s.light_state(s.find_lamps(rgb), rgb)[0] == 'green'
  rgb = _scene([(100, 80, 4, (255, 40, 30)), (320, 300, 4, (255, 40, 30))])  # off to the side; low (a brake light)
  assert s.find_lamps(rgb) == []
  rgb = np.full((360, 640, 3), (140, 150, 160), np.uint8)
  rgb[70:90, 300:340] = (255, 40, 30)  # a red sign on a light background: no dark housing round it
  assert s.find_lamps(rgb) == []


def test_lamp_finder_night_blown_out_middle():
  rgb = _scene([(320, 80, 5, (255, 60, 40))], bg=(10, 10, 12))
  yy, xx = np.mgrid[0:360, 0:640]
  rgb[(yy - 80) ** 2 + (xx - 320) ** 2 <= 6] = (255, 250, 245)  # white middle, red halo
  lamps = s.find_lamps(rgb)
  assert len(lamps) == 1 and s.light_state(lamps, rgb)[0] in ('red', 'yellow')


def test_stop_snaps_at_a_red_light_and_as_it_goes():
  sn = s.StopSnaps()
  assert sn.update(10.0, False, 0.0) is None
  assert sn.update(0.0, False, 10.0) is None  # just stopped
  assert sn.update(0.0, False, 12.0) == 'stop'  # 2 s in
  assert sn.update(0.0, False, 15.0) is None
  assert sn.update(0.0, False, 20.0) == 'stop'  # 8 s later
  assert sn.update(0.5, False, 21.0) is None  # creeping
  assert sn.update(3.0, False, 22.0) == 'go'  # moving off: the light's green
  assert sn.update(3.0, False, 23.0) is None


def test_stop_snaps_not_behind_a_car_or_more_than_the_limit(tmp_path):
  sn = s.StopSnaps()
  sn.update(0.0, True, 0.0)
  assert sn.update(0.0, True, 5.0) is None  # a car close ahead: not at the light's line
  assert sn.update(4.0, True, 6.0) is None  # nothing taken, so no 'go' either
  sn = s.StopSnaps()
  got = [sn.update(0.0, False, t) for t in range(0, 100)]
  assert got.count('stop') == s.SNAP_PER_STOP
  rgb = np.zeros((800, 1280, 3), np.uint8)
  p = s.save_snap(rgb, 'stop', {'t': 1.0}, tmp_path)
  assert p is not None and p.exists() and (tmp_path / 'snaps.jsonl').read_text().count('"stop"') == 1
  from PIL import Image
  assert Image.open(p).size == (1280, 440)


def test_taillight_pairs_and_the_horizon_are_ignored():
  night = (8, 8, 10)
  rgb = _scene([(480, 110, 4, (255, 40, 30)), (520, 110, 4, (255, 40, 30))], bg=night)  # a level pair: taillights
  assert s.find_lamps(rgb) == []
  rgb = _scene([(500, 165, 4, (255, 40, 30))], bg=night)  # just above the horizon (0.46): a taillight's height
  assert s.find_lamps(rgb) == []
  rgb = _scene([(500, 110, 4, (255, 40, 30))], bg=night)  # one red lamp up high: a traffic light
  assert s.light_state(s.find_lamps(rgb), rgb)[0] == 'red'


# ---- which colour wins: the strongest lamp (Dec 11 night stop snapshots, SF)

def _lamp_scene(*lamps):
  """A dark 1280x722 wide-camera picture with lit lamps: (colour, centre x share, centre y share, width px, height px).
  Returns the picture and the lamps as (score, box)."""
  rgb = np.full((722, 1280, 3), 15, np.uint8)
  col = {'red': (255, 40, 30), 'green': (40, 255, 170)}
  out = []
  for colour, cx, cy, bw, bh in lamps:
    x0, y0 = int(cx * 1280 - bw / 2), int(cy * 722 - bh / 2)
    rgb[y0:y0 + bh, x0:x0 + bw] = col[colour]
    out.append((0.5, (x0, y0, x0 + bw, y0 + bh)))
  return rgb, out


def test_a_cross_streets_green_seen_from_the_side_doesnt_hide_our_red():
  # 21:04:41: our red in the middle, the cross street's green from the side (0.78 across): it was called green
  rgb, lamps = _lamp_scene(('red', 0.55, 0.41, 11, 12), ('green', 0.78, 0.35, 7, 10))
  assert s.light_state(lamps, rgb)[0] == 'red'
  assert s.find_red_light(lamps, rgb) == 0.5


def test_our_red_on_a_right_pole_beats_a_small_green_further_down_the_road():
  # 21:08:49-21:09:26: our red up on the right pole, the next intersection's green small in the middle: 36 checks green
  rgb, lamps = _lamp_scene(('red', 0.84, 0.22, 7, 15), ('green', 0.52, 0.41, 6, 6))
  assert s.light_state(lamps, rgb)[0] == 'red'


def test_our_green_beats_a_cross_streets_red_at_the_side():
  # 21:10:32 / 21:05:50: our green in the middle, the cross street's red from the side
  rgb, lamps = _lamp_scene(('green', 0.52, 0.41, 9, 9), ('red', 0.80, 0.39, 8, 9))
  assert s.light_state(lamps, rgb)[0] == 'green'
  assert s.find_red_light(lamps, rgb) is None


def test_a_tiny_far_red_dot_isnt_a_red_light():
  # the Dec 11 freeway false reds: single far taillights, ~5x4 px
  rgb, lamps = _lamp_scene(('red', 0.56, 0.40, 4, 3))
  assert s.light_state(lamps, rgb)[0] is None
  rgb, lamps = _lamp_scene(('red', 0.56, 0.40, 6, 5))  # 30 lit px: counts
  assert s.light_state(lamps, rgb)[0] == 'red'
