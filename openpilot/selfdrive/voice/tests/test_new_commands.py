"""The trigger-word list: camera offset, steer ratio, temperatures, SD card, recording, the OBSBOT, weather, volume,
good morning, car status and set speed."""
import json
import random
from collections import namedtuple

import pytest

from openpilot.selfdrive.ui.narration_text import GREETINGS, NAMES
from openpilot.selfdrive.ui.narration_weather import Weather
from openpilot.selfdrive.voice import set_speed
from openpilot.selfdrive.voice.cabin import CabinRecorder
from openpilot.selfdrive.voice.intents import Command, parse
from openpilot.selfdrive.voice.tests.test_voice import FakeParams
from openpilot.selfdrive.voice.voiced import CHIME, GREET_EXTRAS, LINES, Voice, today_range

DU = namedtuple("DU", "total used free")
GB = 1024 ** 3


def p(text):
  return parse(text.split())


@pytest.mark.parametrize("text,name,value", [
  ("camera offset", "offset_status", None),
  ("camera offset up", "offset_left", None),
  ("camera offset down", "offset_right", None),
  ("steer ratio", "ratio_status", None),
  ("steer ratio up", "ratio_up", None),
  ("steer ratio down", "ratio_down", None),
  ("set steer ratio to fifteen point five", "ratio_set", 15.5),
  ("set steer ratio to 15.5", "ratio_set", 15.5),
  ("chestnut temperature", "temp_chestnut", None),
  ("comma four temperature", "temp_comma", None),
  ("temperature", "temp_all", None),
  ("sd card storage", "storage", None),
  ("start recording", "record_start", None),
  ("pan to the left", "pan_left", None),
  ("pan to the right", "pan_right", None),
  ("pan center", "pan_center", None),
  ("weather today", "weather", None),
  ("speaker volume up", "volume_up", None),
  ("speaker volume down", "volume_down", None),
  ("good morning", "greet", None),
  ("good evening", "greet", None),
  ("car status", "car_status", None),
  ("set speed to forty five", "speed_set", 45.0),
  ("set speed to 45", "speed_set", 45.0),
  ("set speed to seventy five", "speed_set", 75.0),
  ("what's my set speed", "speed_status", None),
])
def test_the_trigger_list(text, name, value):
  assert p(text) == Command(name, value)


def test_older_commands_still_mean_the_same():
  assert p("lead car alert on") == Command("lead_alert_on")
  assert p("move left") == Command("offset_left")
  assert p("set a timer for ten minutes") == Command("timer_set", 600.0)
  assert p("take a memo") == Command("memo_start")
  assert p("be quiet") == Command("voice_off")


class FakeWeather:
  def __init__(self, w=None, cache=None, busy_after_start=False):
    self.w, self._cache, self.busy_after_start, self.busy, self.started = w, cache, busy_after_start, False, False

  def result(self, metric):
    return self.w

  def start(self, pos):
    self.started = True
    self.busy = self.busy_after_start


def _voice(tmp_path, weather=None, storage=None, ptz=None, requests=None, now=None, **params):
  said = []
  reqs = requests if requests is not None else []
  s = Voice(FakeParams(**params), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'),
            warned_file=tmp_path / 'warned', reference_cfg=tmp_path / 'reference.json',
            weather=weather or FakeWeather(), storage=storage or (lambda: {"card": False, "mounted": False}),
            ptz_send=ptz or (lambda a: {"ok": True, "msg": a}), speed_request=reqs.append,
            now=now or (lambda: None), rng=random.Random(1))
  return s, said


CAR = {"v_ego": 20.0, "steering_pressed": False, "learned_ratio": 15.3, "engaged": True, "long_engaged": True,
       "own_cruise": True, "v_cruise": 40 * 1.609344, "voltage": 12.43, "door_open": False, "seatbelt_unlatched": False,
       "comma_temp": 54.4, "chestnut_temp": 61.2, "chestnut_info": "120 W · GPU 80% · fan 2400 rpm"}


def test_good_morning_greets_by_name(tmp_path):
  from datetime import datetime
  s, said = _voice(tmp_path, now=lambda: datetime(2026, 12, 7, 8, 0), DriveNarrationNameId=1,
                   weather=FakeWeather(Weather(temp=58, code=0, is_day=True)))
  s.hear("hey comma good morning".split(), 0.0)
  parts = said[-1]
  assert parts[0] == NAMES[0][1] and parts[1] in GREETINGS["morning"] + GREETINGS["any"] and parts[2] in GREET_EXTRAS
  assert parts[3:] == ["Currently", "58", "degrees and sunny."]
  assert s.state(0.1)["caption"].endswith(", Eyezenheim")


def test_weather_now_and_today(tmp_path):
  import time
  now = time.time()  # noqa: TID251  the forecast's hours are wall clock
  hour = int(now // 3600 * 3600)
  cache = {"time": [hour, hour + 3600], "temp": [10.0, 20.0]}
  s, said = _voice(tmp_path, weather=FakeWeather(Weather(temp=50, code=61, is_day=True), cache))
  s.hear("hey comma weather today".split(), 0.0)
  hl = today_range(cache, now, False)
  assert said[-1][:3] == ["Currently", "50", "degrees and raining."]
  if hl is not None:
    assert said[-1][3:] == ["Today, a high of", str(hl[0]), "and a low of", str(hl[1])]


def test_weather_fetched_when_there_is_none(tmp_path):
  wx = FakeWeather(busy_after_start=True)
  s, said = _voice(tmp_path, weather=wx)
  s.hear("hey comma weather".split(), 0.0)
  assert wx.started and said[-1] == ["Checking the weather."]
  wx.busy, wx.w = False, Weather(temp=70, code=3, is_day=True)
  s.tick(1.0, CAR)
  assert said[-1][:3] == ["Currently", "70", "degrees and cloudy."]
  wx2 = FakeWeather(busy_after_start=True)
  s2, said2 = _voice(tmp_path, weather=wx2)
  s2.hear("hey comma weather".split(), 0.0)
  s2.tick(9.0, CAR)
  assert said2[-1] == ["Couldn't get the weather."]


def test_temperatures(tmp_path):
  s, said = _voice(tmp_path)
  s.tick(0.0, CAR)
  s.hear("hey comma chestnut temperature".split(), 1.0)
  assert said[-1] == ["The chestnut is", "61", "degrees Celsius."] and "120 W" in s.state(1.1)["caption"]
  s.hear("hey comma comma four temperature".split(), 2.0)
  assert said[-1] == ["The comma is", "54", "degrees Celsius."]
  s.tick(3.0, dict(CAR, chestnut_temp=None))
  s.hear("hey comma chestnut temperature".split(), 3.0)
  assert said[-1] == ["The chestnut isn't connected."]


def test_sd_card(tmp_path):
  s, said = _voice(tmp_path, storage=lambda: {"card": True, "mounted": True, "card_du": DU(256 * GB, 64 * GB, 192 * GB)})
  s.hear("hey comma sd card storage".split(), 0.0)
  assert said[-1] == ["SD card", "25", "percent full."]  # 192 GB has no clip: on screen only
  assert "192 GB free of 256 GB" in s.state(0.1)["caption"]
  s, said = _voice(tmp_path, storage=lambda: {"card": True, "mounted": True, "card_du": DU(128 * GB, 32 * GB, 96 * GB)})
  s.hear("hey comma storage".split(), 0.0)
  assert said[-1] == ["SD card", "25", "percent full.", "96", "gigabytes free."]
  s, said = _voice(tmp_path, storage=lambda: {"card": False, "mounted": False, "data_du": DU(89 * GB, 40 * GB, 49 * GB)})
  s.hear("hey comma sd card storage".split(), 0.0)
  assert said[-1] == ["No SD card.", "The comma has", "49", "gigabytes free."]


def test_pan_the_obsbot(tmp_path):
  asked = []
  s, said = _voice(tmp_path, ptz=lambda a: asked.append(a) or {"ok": True, "msg": a})
  s.hear("hey comma pan to the left".split(), 0.0)
  s.pan_thread.join(1)
  s.tick(0.1, CAR)
  assert asked == ["left"] and said[-1] == ["Panning left."]
  s, said = _voice(tmp_path, ptz=lambda a: {"ok": False, "msg": "no camera that can pan or tilt is recording"})
  s.hear("hey comma pan to the right".split(), 0.0)
  s.pan_thread.join(1)
  s.tick(0.1, CAR)
  assert said[-1] == ["The camera can't pan right now."]


def test_volume(tmp_path):
  s, said = _voice(tmp_path, DriveNarrationVolume=80)
  s.hear("hey comma speaker volume up".split(), 0.0)
  assert s.params.get("DriveNarrationVolume") == 90 and said[-1] == ["Volume", "90", "percent."]
  s.hear("hey comma volume up".split(), 1.0)
  s.hear("hey comma volume up".split(), 2.0)
  assert s.params.get("DriveNarrationVolume") == 100 and said[-1] == ["That's as loud as it goes."]
  s.params.put("DriveNarrationVolume", 10)
  s.hear("hey comma speaker volume down".split(), 3.0)
  assert said[-1] == ["That's as quiet as it goes."] and s.params.get("DriveNarrationVolume") == 10


def test_car_status(tmp_path):
  s, said = _voice(tmp_path)
  s.tick(0.0, dict(CAR, door_open=True))
  s.hear("hey comma car status".split(), 1.0)
  assert said[-1] == ["openpilot is engaged.", "Set speed", "40", "Battery", "12", "point", "4", "volts.",
                      "A door is open.", "The comma is", "54", "degrees Celsius."]
  assert s.state(1.1)["caption"].startswith("Engaged · Set 40 · 12.4 V · Door open")


def test_set_speed(tmp_path):
  reqs = []
  s, said = _voice(tmp_path, requests=reqs)
  s.tick(0.0, CAR)
  s.hear("hey comma set speed to forty five".split(), 1.0)
  assert len(reqs) == 1 and abs(reqs[0] - 45 * 1.609344) < 1e-6 and said == []  # said once the car shows it
  s.tick(1.2, dict(CAR, v_cruise=reqs[0]))
  assert said[-1] == ["Set speed", "45"]
  # no change on the car: she says so
  s.hear("hey comma set speed to fifty".split(), 5.0)
  s.tick(5.5, CAR)
  s.tick(7.5, CAR)
  assert said[-1] == ["Couldn't change the set speed."]


def test_set_speed_asks_first_for_a_big_jump(tmp_path):
  reqs = []
  s, said = _voice(tmp_path, requests=reqs)
  s.tick(0.0, CAR)
  s.hear("hey comma set speed to seventy".split(), 1.0)
  assert reqs == [] and said[-1] == ["Did you say", "70", "Say yes or no."]
  s.hear(["yes"], 2.0)
  assert len(reqs) == 1 and abs(reqs[0] - 70 * 1.609344) < 1e-6


def test_set_speed_refusals(tmp_path):
  reqs = []
  s, said = _voice(tmp_path, requests=reqs)
  s.tick(0.0, dict(CAR, long_engaged=False))
  s.hear("hey comma set speed to forty five".split(), 1.0)
  assert said[-1] == ["Engage openpilot first."]
  s.tick(2.0, dict(CAR, own_cruise=False))
  s.hear("hey comma set speed to forty five".split(), 2.0)
  assert said[-1] == ["Set speed works with openpilot's own cruise only."]
  s.tick(3.0, CAR)
  s.hear("hey comma set speed to 95".split(), 3.0)
  assert said[-1] == ["95", "isn't in range.", "From", "20", "to", "90"] and reqs == []


def test_card_takes_a_fresh_request_once(tmp_path):
  path = tmp_path / "req.json"
  clock = [100.0]
  r = set_speed.SpeedRequests(path, clock=lambda: clock[0])
  assert r.take() is None
  set_speed.request(72.4, path, now=100.0)
  clock[0] = 100.2
  assert r.take() == 72.4
  clock[0] = 100.4
  assert r.take() is None  # once
  set_speed.request(80.0, path, now=100.0)
  clock[0] = 102.0
  assert r.take() is None  # too old: dropped, not kept for later
  json.loads(path.read_text())


def test_everything_new_she_says_has_a_clip(tmp_path):
  from datetime import datetime
  from openpilot.selfdrive.ui.narration_text import NUMBERS, WEATHER_CONDITIONS
  narrator = {x for lines in GREETINGS.values() for x in lines} | {c for _, c in NAMES} | {"Currently"} | \
             {d for _, (day, night) in WEATHER_CONDITIONS for d in (day, night)}
  s, said = _voice(tmp_path, now=lambda: datetime(2026, 12, 7, 20, 0), DriveNarrationNameId=1, DriveNarrationVolume=50,
                   weather=FakeWeather(Weather(temp=58, code=45, is_day=False)),
                   storage=lambda: {"card": True, "mounted": True, "card_du": DU(64 * GB, 0, 64 * GB)})
  s.tick(0.0, CAR)
  t = 0.0
  for text in ["camera offset", "camera offset up", "camera offset down", "steer ratio", "chestnut temperature",
               "comma four temperature", "sd card storage", "start recording", "weather today", "speaker volume up",
               "speaker volume down", "good morning", "car status", "set speed to forty five", "set speed",
               "set speed to 95", "pan to the left"]:
    t += 10.0
    s.hear(["hey", "comma"] + text.split(), t)
    if s.pan_thread is not None:
      s.pan_thread.join(1)
    s.tick(t + 6.0, CAR)
  for parts in said:
    for x in parts:
      assert x == CHIME or x in LINES or x in narrator or (x.isdigit() and int(x) in NUMBERS) or x == "point", (x, parts)


def test_the_mic_turned_up_for_the_recognizer():
  import numpy as np
  from openpilot.selfdrive.voice.voiced import boost
  quiet = (np.sin(np.arange(1600) * 0.2) * 1000).astype('<i2')
  loud = (np.sin(np.arange(1600) * 0.2) * 30000).astype('<i2')
  q = np.frombuffer(boost(quiet.tobytes(), 3.0), '<i2')
  assert abs(np.abs(q).max() - 3000) < 50  # quiet speech: about 3x
  l = np.frombuffer(boost(loud.tobytes(), 3.0), '<i2')
  assert np.abs(l).max() <= 32767 and np.abs(l).max() > 32000  # loud: rounded off, not wrapped
  assert boost(quiet.tobytes(), 1.0) == quiet.tobytes()


@pytest.mark.parametrize("text,name", [
  ("increase mic level", "mic_level_up"), ("decrease mic level", "mic_level_down"), ("mic level up", "mic_level_up"),
  ("microphone sensitivity down", "mic_level_down"), ("mic level", "mic_level_status"),
])
def test_mic_level_words(text, name):
  assert p(text) == Command(name)
  assert p("mic on") == Command("mic_on") and p("volume up") == Command("volume_up")  # unchanged


def test_mic_level_up_and_down(tmp_path):
  s, said = _voice(tmp_path, VoiceMicBoost=3)
  s.hear("hey comma increase mic level".split(), 0.0)
  assert s.params.get("VoiceMicBoost") == 4 and s.boost == 4 and said[-1] == ["Mic level", "4"]
  s.hear("hey comma decrease mic level".split(), 1.0)
  assert s.params.get("VoiceMicBoost") == 3
  s.params.put("VoiceMicBoost", 8)
  s.hear("hey comma increase mic level".split(), 2.0)
  assert said[-1] == ["That's as high as it goes."] and s.params.get("VoiceMicBoost") == 8
  s.params.put("VoiceMicBoost", 1)
  s.hear("hey comma decrease mic level".split(), 3.0)
  assert said[-1] == ["That's as low as it goes."]


def test_the_meter_shows_what_she_hears(tmp_path):
  import numpy as np
  from openpilot.selfdrive.voice.voiced import mic_meter
  s, _ = _voice(tmp_path, VoiceMicBoost=3)
  talk = (np.sin(np.arange(800) * 0.2) * 1000).astype('<i2').tobytes()  # ~-33 dBFS, ~-24 after 3x
  s.hearing(talk)
  st = s.state(0.0)
  assert 0.5 < st["mic_level"] < 0.7 and st["boost"] == 3
  assert s.state(0.2)["mic_level"] == 0.0  # the loudest since the last look, then reset
  assert mic_meter(0) == 0.0 and mic_meter(32767) > 0.99


@pytest.mark.parametrize("text,name", [
  ("sentry mode", "sentry_on"), ("turn on sentry mode", "sentry_on"), ("sentry", "sentry_on"),
  ("sentry mode off", "sentry_off"), ("stop sentry", "sentry_off"),
  ("is sentry mode on", "sentry_status"), ("sentry status", "sentry_status"),
])
def test_sentry_words(text, name):
  assert p(text) == Command(name)


def test_sentry_mode(tmp_path):
  s, said = _voice(tmp_path)
  s.hear("hey comma sentry mode".split(), 1.0)
  assert s.params.get_bool("BlindspotCamSentry")
  assert said[-1] == ["Sentry mode on."]
  s.hear("hey comma is sentry on".split(), 3.0)
  assert said[-1] == ["Sentry mode is on."]
  s.hear("hey comma sentry mode off".split(), 5.0)
  assert not s.params.get_bool("BlindspotCamSentry")
  assert said[-1] == ["Sentry mode off."]
  assert {"Sentry mode on.", "Sentry mode off.", "Sentry mode is on.", "Sentry mode is off."} <= set(LINES)


@pytest.mark.parametrize("text,name,value", [
  ("go live", "golive_on", None), ("start streaming", "golive_on", None), ("go live on youtube", "golive_on", None),
  ("stop live", "golive_off", None), ("end the stream", "golive_off", None), ("stop streaming", "golive_off", None),
  ("forward view", "golive_layout", 0), ("grid view", "golive_layout", 1), ("show the grid", "golive_layout", 1),
  ("selfie view", "golive_layout", 2),
])
def test_golive_words(text, name, value):
  assert p(text) == Command(name, value)


def test_go_live(tmp_path):
  s, said = _voice(tmp_path, HomeOnroadActive=True)
  s.hear("hey comma go live".split(), 1.0)
  assert not s.params.get_bool("GoLive") and said[-1] == ["No YouTube stream key yet."]
  s.params.put("YouTubeStreamKey", "abcd-1234")
  s.hear("hey comma go live".split(), 3.0)
  assert s.params.get_bool("GoLive") and said[-1] == ["Going live on YouTube."]
  s.hear("hey comma grid view".split(), 5.0)
  assert s.params.get("GoLiveLayout") == 1 and said[-1] == ["Grid view."]
  s.hear("hey comma stop live".split(), 7.0)
  assert not s.params.get_bool("GoLive") and said[-1] == ["Stream ended."]
  d, said2 = _voice(tmp_path / "drive", YouTubeStreamKey="abcd-1234")  # onroad without a home mode: a drive
  d.hear("hey comma go live".split(), 1.0)
  assert not d.params.get_bool("GoLive") and said2[-1] == ["Not while driving."]
  assert {"Going live on YouTube.", "Stream ended.", "Not while driving.", "Grid view."} <= set(LINES)


@pytest.mark.parametrize("text", ["restore calibration", "restore the calibration", "restore my calibration"])
def test_restore_calibration_words(text):
  assert p(text) == Command("calib_restore")
  assert p("reset calibration") == Command("calib_reset")  # unchanged


def test_restore_calibration(tmp_path, monkeypatch):
  from types import SimpleNamespace
  from openpilot.selfdrive.locationd import restore_calibration as rc
  found = SimpleNamespace(event_bytes=b"cal", summary=lambda: "Dec 7: pitch 4.3°")
  monkeypatch.setattr(rc, "find_last_calibration", lambda *a, **k: found)
  s, said = _voice(tmp_path)
  stopped = {"v_ego": 0.0, "steering_pressed": False, "engaged": False}
  s.tick(0.5, stopped)
  s.hear("hey comma restore calibration".split(), 1.0)
  assert said[-1] == ["Restore the last calibration? Say yes or no."]
  s.hear(["yes"], 2.0)
  assert said[-1] == ["Restoring calibration."]
  import time
  for k in range(100):  # the background search (a thread: give it real time)
    time.sleep(0.02)
    s.tick(2.1 + k * 0.05, stopped)
    if said[-1] != ["Restoring calibration."]:
      break
  assert said[-1] == ["Calibration restored."]
  assert s.params.get("CalibrationParams") in (b"cal", "cal") and s.params.get_bool("OnroadCycleRequested")
  d, said2 = _voice(tmp_path / "drive")
  d.tick(0.5, {"v_ego": 20.0, "steering_pressed": False, "engaged": True})
  d.hear("hey comma restore calibration".split(), 1.0)
  assert said2[-1] == ["Disengage to restore calibration."]


def test_fingerprint_demo_commands():
  from openpilot.selfdrive.voice.intents import VOCABULARY, parse
  assert parse("fingerprint demo".split()).name == "fp_demo"
  assert parse("quick fingerprint demo".split()).name == "fp_demo_quick"
  assert parse("fingerprint demo off".split()).name == "fp_demo_off"
  assert {"fingerprint", "demo", "quick"} <= set(VOCABULARY)
  assert {"Fingerprint demo set. Restart the car within ten minutes.", "Fingerprint demo off."} <= set(LINES)


def test_fingerprint_demo_sets_param(tmp_path):
  s, said = _voice(tmp_path)
  s.hear("hey comma fingerprint demo".split(), 0.0)
  from openpilot.selfdrive.car.fingerprint_update import demo_mode
  assert demo_mode(s.params.get("FingerprintUpdateDemo")) == "retry"
  assert said[-1] == ["Fingerprint demo set. Restart the car within ten minutes."]
  s.hear("hey comma quick fingerprint demo".split(), 10.0)
  assert demo_mode(s.params.get("FingerprintUpdateDemo")) == "1"
  s.hear("hey comma fingerprint demo off".split(), 20.0)
  assert s.params.get("FingerprintUpdateDemo") is None and said[-1] == ["Fingerprint demo off."]
