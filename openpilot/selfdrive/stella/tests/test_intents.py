import pytest

from openpilot.selfdrive.stella.intents import Command, after_wake, parse, parse_number, yes_no


def p(text):
  return parse(text.split())


@pytest.mark.parametrize("text,name", [
  ("record", "record_start"), ("start recording", "record_start"), ("record this please", "record_start"),
  ("stop recording", "record_stop"), ("that's enough", "record_stop"),
  ("turn on the mic", "mic_on"), ("can you switch on the microphone please", "mic_on"), ("mic off", "mic_off"),
  ("kill the mic", "mic_off"), ("mute", "mic_off"), ("is the mic on", "mic_status"), ("mic status", "mic_status"),
  ("experimental mode on", "experimental_on"), ("go experimental", "experimental_on"),
  ("experimental off", "experimental_off"), ("chill mode", "experimental_off"),
  ("follow closer", "follow_closer"), ("tighter follow", "follow_closer"), ("give me more room", "follow_farther"),
  ("back off", "follow_farther"), ("farther follow", "follow_farther"),
  ("stop line assist on", "stop_line_on"), ("stop line assist off", "stop_line_off"),
  ("rolling stops on", "rolling_on"), ("rolling stops off", "rolling_off"),
  ("match fairy tale on", "match_on"), ("matching off", "match_off"),
  ("green light alert on", "green_alert_on"), ("lead car alert off", "lead_alert_off"),
  ("show the battery", "battery_show"), ("hide the battery", "battery_hide"),
  ("be quiet", "voice_off"), ("talk to me", "voice_on"), ("i'm back", "voice_on"),
  ("move left", "offset_left"), ("a bit right", "offset_right"), ("scoot left", "offset_left"),
  ("reset calibration", "calib_reset"), ("reset the calibration please", "calib_reset"), ("recalibrate", "calib_reset"),
  ("can you redo the calibration", "calib_reset"),
  ("send my memo to google drive", "memo_upload"), ("upload my memo", "memo_upload"),
  ("send the last memo to drive", "memo_upload"), ("upload all my memos", "memo_upload_all"),
  ("send all my memos to google drive", "memo_upload_all"),
  ("what's the offset", "offset_status"), ("where am i", "offset_status"),
  ("show camera offset", "offset_status"), ("camera offset", "offset_status"), ("offset status", "offset_status"),
  ("show steer ratio", "ratio_status"), ("steer ratio", "ratio_status"),
  ("steering tighter", "ratio_down"), ("steering looser", "ratio_up"), ("what's the steer ratio", "ratio_status"),
  ("what's the steer ratio range", "ratio_range"), ("fixed steer ratio on", "ratio_fixed_on"),
  ("fixed steer ratio off", "ratio_fixed_off"), ("learned steer ratio", "ratio_fixed_off"),
])
def test_natural_phrases(text, name):
  c = p(text)
  assert c is not None and c.name == name, (text, c)


@pytest.mark.parametrize("text,value", [
  ("change steer ratio to sixteen point one", 16.1), ("steer ratio sixteen ten", 16.1),
  ("set steer ratio sixteen point one zero", 16.1), ("steer ratio nineteen point five", 19.5),
  ("steer ratio twenty three", 23.0), ("change steer ratio to 16.10", 16.1),
])
def test_steer_ratio_numbers(text, value):
  assert p(text) == Command("ratio_set", value)


def test_nonsense_or_conflicts_give_nothing():
  assert p("the weather is nice") is None
  assert p("mic on off") is None  # both: ask again
  assert p("move left right") is None
  assert p("") is None


def test_wake_and_yes_no():
  assert after_wake("hey Stella mic on".split()) == ["mic", "on"]
  assert after_wake("Stella".split()) == []
  assert after_wake("mic on".split()) is None  # no wake word: nothing
  assert yes_no(["yes"]) is True and yes_no(["no"]) is False and yes_no(["yes", "no"]) is None
  assert parse_number(["nothing"]) is None


@pytest.mark.parametrize("text,cmd", [
  ("set a timer for ten minutes", Command("timer_set", 600)), ("timer five minutes", Command("timer_set", 300)),
  ("timer forty five seconds", Command("timer_set", 45)), ("set a timer for an hour", Command("timer_set", 3600)),
  ("timer one and a half hours", Command("timer_set", 5400)), ("timer twenty five", Command("timer_set", 1500)),
  ("how much time is left", Command("timer_status")), ("what's the timer", Command("timer_status")),
  ("cancel the timer", Command("timer_cancel")), ("stop the timer", Command("timer_cancel")),
])
def test_timer(text, cmd):
  assert p(text) == cmd


def test_timer_without_a_time_asks_again():
  assert p("set a timer") is None


@pytest.mark.parametrize("text,name", [
  ("take a memo", "memo_start"), ("voice memo", "memo_start"), ("record a memo", "memo_start"), ("new note", "memo_start"),
  ("play my memo", "memo_play"), ("play the last memo", "memo_play"), ("delete my memo", "memo_delete"),
  ("cancel the memo", "memo_cancel"),
])
def test_memo(text, name):
  assert p(text).name == name
