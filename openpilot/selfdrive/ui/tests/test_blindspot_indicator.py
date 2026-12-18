from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import DONE, NO_VIDEO, OFF, RECORDING, classify


def st(state, age=0.2, last=0.2, frames=10, now=1000.0):
  return {'state': state, 'time': now - age, 'frames': frames, 'last_frame_age': last, 'reconnects': 0}


def test_recording_blinks_only_while_video_flows():
  assert classify(None, 1000.0)[0] == OFF
  assert classify(st('recording'), 1000.0)[0] == RECORDING
  assert classify(st('recording', last=None), 1000.0)[0] == NO_VIDEO  # started, no frame yet
  assert classify(st('recording', last=5.0), 1000.0)[0] == NO_VIDEO  # camera stopped sending
  assert classify(st('reconnecting'), 1000.0)[0] == NO_VIDEO


def test_dead_recorder_and_endings():
  assert classify(st('recording', age=10.0), 1000.0) == (NO_VIDEO, "Blind-spot cam: recorder not running")
  assert classify(st('failed'), 1000.0)[0] == NO_VIDEO
  assert classify(st('done', frames=1200), 1000.0) == (DONE, "Blind-spot cam saved 1200 frames")
  assert classify(st('done', age=30.0), 1000.0)[0] == OFF
  assert classify(st('recording', age=3600.0), 1000.0)[0] == OFF  # an old leftover file doesn't nag forever


def test_done_message_names_the_card():
  st = {'state': 'done', 'time': 100.0, 'frames': 42, 'storage': 'card'}
  assert classify(st, 101.0) == (DONE, "Blind-spot cam saved 42 frames to card")


def test_done_message_video():
  st = {'state': 'done', 'time': 100.0, 'frames': 0, 'storage': 'internal', 'video_s': 330.0}
  assert classify(st, 101.0) == (DONE, "Blind-spot cam saved 6 min of video")


def test_parked_shows_no_icon():
  from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import PARKED
  st = {'state': 'parked', 'time': 100.0, 'frames': 10, 'last_frame_age': 0.1}
  assert classify(st, 100.5) == (PARKED, "")


def test_a_letter_for_each_camera():
  from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import camera_letters
  assert camera_letters(None) == []
  assert camera_letters({'state': 'recording'}) == []  # one camera: just the icon
  status = {'cams': {'rear': 0.1, 'right': None, 'left': 9.0}}
  assert camera_letters(status) == [('L', False), ('R', False), ('B', True)]
  assert camera_letters({'cams': {'left': 0.0, 'right': 0.2}}) == [('L', True), ('R', True)]


def test_fairy_tale_stop_count(tmp_path):
  import json
  from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import FT_GOAL, count_ft_stops, ft_stops_label
  f = tmp_path / 'stops.jsonl'
  assert count_ft_stops(str(f)) == 0  # nothing saved yet
  f.write_text(''.join(json.dumps({'model': m}) + '\n' for m in
               ('Fairy Tale Model v1.1 (November 20, 2026)', 'Chronos (December 02, 2026)', 'Fairy tale model (November 18, 2026)'))
               + '{"cut off')
  assert count_ft_stops(str(f)) == 2  # Fairy Tale only; another model's stop and a cut-off line don't count
  assert ft_stops_label(2) == (f"FT 2/{FT_GOAL}", False) and ft_stops_label(FT_GOAL)[1]


def test_storage_tag():
  from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import storage_tag
  assert storage_tag({'storage': 'internal'}) is None
  assert storage_tag({'storage': 'card'}) == ("SD", False)
  assert storage_tag({'storage': 'card', 'full': True}) == ("SD FULL", True)
  assert storage_tag({'storage': 'internal', 'full': True}) is None  # looping on the comma: no tag


def test_nothing_shows_with_no_camera_plugged_in():
  # what blindspotd writes with no camera: waiting, no frames (Dec 15 2026: "no video" on screen with nothing plugged in)
  nothing = {'state': 'reconnecting', 'time': 999.8, 'frames': 0, 'last_frame_age': None, 'reconnects': 0}
  assert classify(nothing, 1000.0) == (OFF, "")
  assert classify(dict(nothing, plugged=0), 1000.0) == (OFF, "")
  assert classify(dict(nothing, time=980.0, plugged=0), 1000.0) == (OFF, "")  # nor "recorder not running"


def test_a_plugged_in_camera_still_warns():
  waiting = {'state': 'reconnecting', 'time': 999.8, 'frames': 0, 'last_frame_age': None, 'reconnects': 0, 'plugged': 1}
  assert classify(waiting, 1000.0)[0] == NO_VIDEO  # plugged in but no picture
  dropped = {'state': 'reconnecting', 'time': 999.8, 'frames': 500, 'last_frame_age': None, 'reconnects': 1, 'plugged': 0}
  assert classify(dropped, 1000.0)[0] == NO_VIDEO  # it was working this drive and dropped off: still warned


def test_side_picture_is_read_as_nv12(tmp_path):
  from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import PREVIEW_HEADER, BlindspotIndicator
  p = tmp_path / 'prev'
  view = BlindspotIndicator(str(p))
  p.write_bytes(PREVIEW_HEADER.pack(32, 18, 1) + bytes(32 * 18 * 4))  # not NV12: the wrong length is never drawn
  assert not view._update_preview()
  p.unlink()
  p.write_bytes(PREVIEW_HEADER.pack(32, 18, 2) + bytes(32 * 18 * 3 // 2))
  assert view._update_preview() and view._pic_size == (32, 18) and len(view._pic) == 32 * 18 * 3 // 2


def test_side_picture_colors_stay_full_range():
  from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import PREVIEW_CURVE
  for y in (0, 16, 60, 128, 200, 235, 255):  # what rl.cpu.nv12 makes of a grey, then the curve: the same grey back
    assert abs(int(PREVIEW_CURVE[round((y - 16) * 255 / 219) + 512]) - y) <= 1


def test_night_picture_is_brightened_and_day_is_not():
  from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import PREVIEW_CURVE, PREVIEW_CURVES, night_lift
  assert night_lift(2) == 1 and night_lift(100) == 0 and 0 < night_lift(40) < 1
  assert (PREVIEW_CURVES[0] == PREVIEW_CURVE).all()
  dark, night = PREVIEW_CURVES[0].astype(int), PREVIEW_CURVES[-1].astype(int)
  assert (night >= dark).all() and night[512 + 10] > 2 * dark[512 + 10] and night[-1] == 255 and (night[1:] >= night[:-1]).all()
