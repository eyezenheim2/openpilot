import json

from openpilot.selfdrive.voice.cabin import CabinRecorder
from openpilot.selfdrive.voice.intents import Command
from openpilot.selfdrive.voice.voiced import CHIME, LINES, Voice, ratio_list


class FakeParams:
  def __init__(self, **v):
    self.v = dict(v)

  def get_bool(self, k):
    return bool(self.v.get(k, False))

  def put_bool(self, k, x):
    self.v[k] = bool(x)

  def get(self, k, return_default=False):
    return self.v.get(k)

  def put(self, k, x):
    self.v[k] = x

  def remove(self, k):
    self.v.pop(k, None)


def _voice(tmp_path, **params):
  said = []
  s = Voice(FakeParams(**params), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'),
             warned_file=tmp_path / 'warned', reference_cfg=tmp_path / 'reference.json')
  return s, said


def test_nothing_happens_without_her_name(tmp_path):
  s, said = _voice(tmp_path, ExperimentalMode=False)
  assert s.hear("experimental mode on".split(), 0.0) is None and not s.params.get_bool("ExperimentalMode") and said == []


def test_name_then_command_and_name_alone_then_command(tmp_path):
  s, said = _voice(tmp_path, ExperimentalMode=False)
  assert s.hear("hey comma experimental mode on".split(), 0.0).name == "experimental_on"
  assert s.params.get_bool("ExperimentalMode") and said[-1] == ["Experimental mode on."]
  s.hear(["hey", "comma"], 10.0)  # her name alone: chime, listening
  assert said[-1] == [CHIME] and s.state(10.5)["listening"]
  assert s.hear("chill mode".split(), 11.0).name == "experimental_off"
  assert s.hear("experimental mode on".split(), 20.0) is None  # the window is over


def test_not_understood_asks_again(tmp_path):
  s, said = _voice(tmp_path)
  assert s.hear("hey comma the banana bread".split(), 0.0) is None and s.state(0.1)["caption"] == "Sorry, say that again?"


def test_recording_starts_only_by_voice_with_the_one_time_warning(tmp_path):
  s, said = _voice(tmp_path)
  assert not s.state(0.0)["rec"]
  s.hear("hey comma record".split(), 1.0)
  st = s.state(1.1)
  assert st["rec"] and st["rec_since"] == 1.0 and "California" in st["warn"]
  s.cabin.add(10**9, b'\x01\x00' * 800)
  s.hear("hey comma stop recording".split(), 2.0)
  assert not s.state(2.1)["rec"] and len(list((tmp_path / 'cabin').iterdir())) == 1
  s.hear("hey comma record".split(), 30.0)
  assert s.state(30.1)["warn"] == ""  # the warning only once


def test_camera_offset_waits_for_the_wheel_one_step_at_a_time(tmp_path):
  s, said = _voice(tmp_path, CameraOffset=0.02)
  car = {"v_ego": 15.0, "steering_pressed": False, "learned_ratio": 15.3}
  s.hear("hey comma move left".split(), 0.0)
  s.tick(0.5, car)
  st = s.state(0.5)
  assert st["prompt"]["state"] == "wait" and st["prompt"]["text"] == "Hold the wheel to move left" and s.params.get("CameraOffset") == 0.02
  s.hear("hey comma move left".split(), 1.0)  # while one is waiting
  assert s.state(1.0)["caption"] == "One at a time"
  s.tick(2.0, dict(car, steering_pressed=True))  # hands on the wheel: one step
  st = s.state(2.0)  # the driving screen's own camera offset bar, not her caption or a box
  assert s.params.get("CameraOffset") == 0.03 and st["panel"]["kind"] == "offset" and st["prompt"] is None and st["caption"] == ""
  s.hear("hey comma move right".split(), 3.0)  # within 2 s of the change
  assert s.state(3.0)["caption"] == "One at a time"
  s.hear("hey comma move right".split(), 9.0)
  for k in range(60):  # no hands: no change
    s.tick(9.0 + k * 0.1, car)
  assert s.params.get("CameraOffset") == 0.03 and s.state(15.0)["caption"].startswith("No change")


def test_camera_offset_limit(tmp_path):
  s, _ = _voice(tmp_path, CameraOffset=0.35)
  s.hear("hey comma move left".split(), 0.0)
  assert s.prompt is None and s.state(0.0)["caption"] == "That's as far as it goes"


def test_steer_ratio_standstill_only_from_the_list(tmp_path):
  s, said = _voice(tmp_path)
  s.tick(0.0, {"v_ego": 12.0, "steering_pressed": False, "learned_ratio": 15.3})
  s.hear("hey comma change steer ratio to sixteen point one".split(), 0.0)
  assert s.params.get("FixedSteerRatio") is None and "while driving" in s.state(0.0)["warn"]
  s.tick(1.0, {"v_ego": 0.0, "steering_pressed": False, "learned_ratio": 15.3})
  s.hear("hey comma change steer ratio to sixteen point one".split(), 1.0)
  assert s.params.get_bool("FixedSteerRatioEnabled") and s.params.get("FixedSteerRatio") == 16.1
  assert s.params.get("FixedSteerRatioBase") == 15.3 and said[-1] == ["Steer ratio", "16", "point", "1"]
  assert s.state(1.1)["panel"]["kind"] == "ratio" and s.state(1.1)["caption"] == ""  # the steer ratio bar
  s.hear("hey comma steer ratio twenty three".split(), 2.0)  # 125% of 15.3 is 19.1
  assert s.params.get("FixedSteerRatio") == 16.1 and "isn't in range" in s.state(2.0)["caption"]
  s.hear("hey comma steering tighter".split(), 3.0)
  assert s.params.get("FixedSteerRatio") == 16.0
  s.hear("hey comma learned steer ratio".split(), 4.0)
  assert not s.params.get_bool("FixedSteerRatioEnabled") and s.params.get("FixedSteerRatioBase") is None


def test_an_unsure_number_is_asked_back(tmp_path):
  s, said = _voice(tmp_path)
  s.tick(0.0, {"v_ego": 0.0, "steering_pressed": False, "learned_ratio": 15.3})
  s.hear("hey comma steer ratio sixteen point one".split(), 0.0, min_conf=0.4)
  assert s.params.get("FixedSteerRatio") is None and s.state(0.0)["caption"].startswith("Did you say 16.1")
  s.hear(["yes"], 2.0)
  assert s.params.get("FixedSteerRatio") == 16.1


def test_toggles_follow_and_match(tmp_path):
  s, _ = _voice(tmp_path, LongitudinalPersonality=1, ShowBatteryBadge=True)
  s.hear("hey comma hide the battery".split(), 0.0)
  s.hear("hey comma give me more room".split(), 1.0)
  s.hear("hey comma give me more room".split(), 2.0)
  assert s.state(2.0)["caption"] == "That's as far as it goes"
  s.hear("hey comma match fairy tale off".split(), 3.0)
  s.hear("hey comma stop line assist off".split(), 4.0)
  p = s.params
  assert not p.get_bool("ShowBatteryBadge") and p.get("LongitudinalPersonality") == 2 and not p.get_bool("StopLineAssist")
  assert json.loads((tmp_path / 'reference.json').read_text())["enabled"] is False


def test_ratio_list():
  v = ratio_list(15.3)
  assert v[0] == 11.5 and v[-1] == 19.1 and 16.1 in v and len(v) == 77
  assert ratio_list(20.0)[-1] == 23.3


def test_cabin_chunks_land_at_their_frames_in_the_video(tmp_path):
  import numpy as np
  from openpilot.selfdrive.voice.cabin import cabin_track, has_cabin
  d = tmp_path / 'cabin'
  rec = CabinRecorder(d, clock=lambda: 1_000_100)
  rec.start()
  t0 = 500 * 10**9  # log time of the minute's first frame
  for k in range(40):  # 2 s of a loud tone, starting 1 s into the minute
    rec.add(t0 + 10**9 + (k + 1) * 50_000_000, (np.full(800, 8000, np.int16)).tobytes())
  rec.stop()
  frames = [t0 + i * 50_000_000 for i in range(1200)]  # a minute at 20 fps
  parts = [(100, frames, 1_000_100 - 501.0)]  # second in the video; the time of day agrees
  assert has_cabin(parts, d)
  out = cabin_track(parts, 70.0, 24000, d)
  loud = np.nonzero(np.abs(out) > 0.1)[0]
  assert abs(loud[0] / 24000 - (100 / 20 + 1.0)) < 0.1 and abs(loud[-1] / 24000 - (100 / 20 + 3.0)) < 0.1
  # the same log times from another boot (time of day far off): left out
  assert cabin_track([(0, frames, 1_000_100 - 501.0 + 86400)], 70.0, 24000, d) is None


def test_every_reply_is_a_narrator_clip(tmp_path):
  """Everything she says is one of LINES (make_clips.py makes those) or a number / "point" clip the narrator has."""
  s, said = _voice(tmp_path, LongitudinalPersonality=1, CameraOffset=0.03)
  car = {"v_ego": 0.0, "steering_pressed": False, "learned_ratio": 15.3}
  s.tick(0.0, car)
  t = 0.0
  for text in ["record", "stop recording", "mic on", "mic off", "is the mic on", "experimental mode on", "chill mode",
               "follow closer", "follow closer", "back off", "back off", "stop line assist on", "rolling stops off",
               "match fairy tale on", "green light alert on", "lead car alert off", "show the battery", "be quiet",
               "talk to me", "what's the offset", "the weather", "steer ratio", "steer ratio range",
               "fixed steer ratio on", "change steer ratio to sixteen point one", "steer ratio twenty three",
               "steering tighter", "learned steer ratio", "timer one minute", "how much time is left",
               "cancel the timer", "cancel the timer", "timer forty five seconds", "reset calibration", "send my memo to google drive", "move left"]:
    t += 10.0
    s.hear(["hey", "comma"] + text.split(), t)
    s.tick(t + 6.0, car)  # the offset prompt times out: "No change"
  s.hear("hey comma move right".split(), t + 20.0)
  s.tick(t + 20.5, dict(car, steering_pressed=True))
  for parts in said:
    for x in parts:
      assert x == CHIME or x.isdigit() or x == "point" or x in LINES, (x, parts)


def test_steer_ratio_and_offset_status_shown_big(tmp_path):
  s, said = _voice(tmp_path, CameraOffset=-0.02)
  s.tick(0.0, {"v_ego": 5.0, "steering_pressed": False, "learned_ratio": 15.3})
  s.hear("hey comma show steer ratio".split(), 0.0)
  assert s.state(0.1)["panel"]["kind"] == "ratio" and s.state(0.1)["prompt"] is None
  s.hear("hey comma show camera offset".split(), 10.0)
  assert s.state(10.1)["panel"]["kind"] == "offset" and s.state(10.1)["caption"] == ""
  assert "panel" not in s.state(19.0)  # gone after a few seconds
  assert said[-1] == ["Camera offset,", "minus", "zero", "point", "zero", "2"]  # read with its sign
  s.hear("hey comma steering looser".split(), 20.0)  # moving: refused, shown grey
  assert s.state(20.1)["prompt"] == {"text": "Steer ratio: stop first", "state": "none", "left": 0.0}


def test_the_timer_counts_down_big_and_says_when_its_done(tmp_path):
  s, said = _voice(tmp_path)
  s.hear("hey comma set a timer for ten minutes".split(), 0.0)
  assert said[-1] == ["Timer set for", "10", "minutes."] and s.state(0.0)["timer"] == "10:00"
  assert s.state(55.5)["timer"] == "9:05"
  s.hear("hey comma how much time is left".split(), 300.0)
  assert said[-1] == ["5", "minutes left."]
  s.tick(599.0, {})
  assert s.state(599.0)["timer"] == "0:01"
  s.tick(600.0, {})
  assert said[-1] == [CHIME, "Timer done."] and s.state(600.0)["timer"] == ""
  assert s.state(600.1)["prompt"]["text"] == "Timer done"
  s.hear("hey comma cancel the timer".split(), 700.0)
  assert s.state(700.0)["caption"] == "No timer running"
  s.hear("hey comma timer forty five seconds".split(), 800.0)
  s.hear("hey comma cancel the timer".split(), 810.0)
  assert s.state(810.0)["caption"] == "Timer cancelled" and s.state(810.0)["timer"] == ""
  s.hear("hey comma timer five hours".split(), 900.0)
  assert s.state(900.0)["caption"] == "That's longer than I can time" and s.state(900.0)["timer"] == ""


def test_voice_memo_take_play_delete(tmp_path):
  from openpilot.selfdrive.voice.memo import MemoRecorder
  from openpilot.selfdrive.voice.tests.test_memo import _block
  said = []
  s = Voice(FakeParams(), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'), warned_file=tmp_path / 'w',
             reference_cfg=tmp_path / 'r.json', memo=MemoRecorder(tmp_path / 'memos'))
  s.hear("hey comma play my memo".split(), 0.0)
  assert said[-1] == ["No memos yet."]
  s.hear("hey comma take a memo".split(), 1.0)
  assert said[-1] == [CHIME] and s.state(1.0)["memo"] == "0:00"
  t = 1.0
  for i in range(200):  # 3 s talking, then quiet
    t += 0.05
    s.audio(_block(2000 if i < 60 else 50), t)
  assert said[-1] == ["Memo saved."] and s.state(t)["memo"] == ""
  s.hear("hey comma play my memo".split(), t + 1)
  assert said[-1][0] == CHIME and said[-1][1].startswith("memo:memo_") and said[-1][1].endswith(".wav")
  s.hear("hey comma record a memo".split(), t + 10)  # a memo, not the cabin recording
  assert s.memo.recording and not s.state(t + 10)["rec"]
  s.hear("hey comma cancel the memo".split(), t + 12)
  assert said[-1] == ["Memo cancelled."] and not s.memo.recording
  s.hear("hey comma delete my memo".split(), t + 20)
  assert said[-1] == ["Memo deleted."] and s.memo.last() is None


def test_reset_calibration_asks_first_disengaged_and_stopped_only(tmp_path):
  calib = {"CalibrationParams": b"c", "LiveTorqueParameters": b"t", "LiveParametersV2": b"p", "LiveDelay": b"d"}
  s, said = _voice(tmp_path, **calib)
  # engaged: refused, nothing asked
  s.tick(0.0, {"v_ego": 0.0, "steering_pressed": False, "learned_ratio": 15.3, "engaged": True})
  assert s.hear("hey comma reset calibration".split(), 0.0).name == "calib_reset"
  assert said[-1] == ["Disengage to reset calibration."] and s.confirm is None
  # disengaged but moving: refused
  s.tick(1.0, {"v_ego": 8.0, "steering_pressed": False, "learned_ratio": 15.3, "engaged": False})
  s.hear("hey comma recalibrate".split(), 1.0)
  assert said[-1] == ["Stop first to reset calibration."]
  # disengaged and stopped: she asks; "no" changes nothing
  car = {"v_ego": 0.0, "steering_pressed": False, "learned_ratio": 15.3, "engaged": False}
  s.tick(2.0, car)
  s.hear("hey comma reset calibration".split(), 2.0)
  assert said[-1] == ["Reset calibration? Say yes or no."]
  s.hear(["no"], 3.0)
  assert said[-1] == ["Okay, no change."] and s.params.get("CalibrationParams") == b"c"
  # asked again, "yes": she answers, then the reset a moment later
  s.hear("hey comma reset calibration".split(), 10.0)
  s.hear(["yes"], 11.0)
  assert said[-1] == ["Calibration reset. It relearns as you drive."]
  assert s.params.get("CalibrationParams") == b"c"  # not yet: she's still talking
  s.tick(14.5, car)
  assert all(s.params.get(k) is None for k in calib) and s.params.get_bool("OnroadCycleRequested")


def test_reset_calibration_not_done_if_engaged_meanwhile(tmp_path):
  s, said = _voice(tmp_path, CalibrationParams=b"c")
  car = {"v_ego": 0.0, "steering_pressed": False, "learned_ratio": 15.3, "engaged": False}
  s.tick(0.0, car)
  s.hear("hey comma reset calibration".split(), 0.0)
  s.hear(["yes"], 1.0)
  s.tick(2.0, dict(car, engaged=True))
  s.tick(5.0, dict(car, engaged=True))
  assert s.params.get("CalibrationParams") == b"c" and not s.params.get_bool("OnroadCycleRequested")


def test_a_late_yes_does_nothing(tmp_path):
  s, said = _voice(tmp_path, CalibrationParams=b"c")
  car = {"v_ego": 0.0, "steering_pressed": False, "learned_ratio": 15.3, "engaged": False}
  s.tick(0.0, car)
  s.hear("hey comma reset calibration".split(), 0.0)
  s.hear(["yes"], 9.0)  # after the 5 s to answer
  s.tick(15.0, car)
  assert s.params.get("CalibrationParams") == b"c"


def test_custom_trigger_words(tmp_path):
  s, said = _voice(tmp_path, ExperimentalMode=False)
  s.wake = ("hey", "juniper")
  assert s.hear("hey comma experimental mode on".split(), 0.0) is None
  assert s.hear("hey juniper experimental mode on".split(), 1.0).name == "experimental_on"


def test_pick_trigger_words():
  from openpilot.selfdrive.voice.voiced import pick_wake
  known = {"hey", "comma", "juniper", "computer"}
  assert pick_wake("", known) == (("hey", "comma"), True)  # nothing typed: the default, nothing wrong
  assert pick_wake("hey juniper", known) == (("hey", "juniper"), True)
  assert pick_wake("hey zorblax", known) == (("hey", "comma"), False)  # not in the model: the default, flagged
  assert pick_wake("car", known) == (("hey", "comma"), False)  # too short
  assert pick_wake("computer", None) == (("computer",), True)  # the model's list unknown yet: as typed


def test_old_folder_moves_over_once(tmp_path):
  from openpilot.selfdrive.voice.voiced import move_old_root
  old, new = tmp_path / 'stella', tmp_path / 'voice'
  (old / 'memos').mkdir(parents=True)
  (old / 'memos' / 'memo_1.wav').write_bytes(b"x")
  assert move_old_root(old, new) and (new / 'memos' / 'memo_1.wav').exists() and not old.exists()
  old.mkdir()
  assert not move_old_root(old, new)  # the new one is there: nothing is moved over it


def test_minus_is_said():
  from openpilot.selfdrive.voice.voiced import offset_parts, ratio_parts
  assert offset_parts(-0.03) == ["minus", "zero", "point", "zero", "3"]
  assert offset_parts(0.03) == ["plus", "zero", "point", "zero", "3"]
  assert ratio_parts(-1.5) == ["minus", "1", "point", "5"]
  assert ratio_parts(16.1) == ["16", "point", "1"]
