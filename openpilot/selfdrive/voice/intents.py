"""What the assistant was asked: words heard -> one command, by keywords (VOICE_DESIGN.md, "How talking to the assistant works").

Filler words don't matter, word order doesn't matter much, synonyms count. When the words don't add up to exactly one
command (nothing matches, or "on" and "off" both said) there's no command: the assistant asks again.
"""
from dataclasses import dataclass

DEFAULT_WAKE = ("hey", "comma")  # "Hey comma, ..."; people can pick their own (VoiceWakeWords, wake_words())
WAKE_PARAM = "VoiceWakeWords"
WAKE_MAX_WORDS = 3

ON = {"on", "start", "enable", "enabled", "begin"}
OFF = {"off", "stop", "disable", "disabled", "kill", "end"}
MIC = {"mic", "microphone", "mike"}
NUMBER_WORDS = {
  "zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
  "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
  "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
  "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}
TENS = {20, 30, 40, 50, 60, 70, 80, 90}
GREET = {"morning", "afternoon", "evening", "hello"}
TEMPERATURE = {"temperature", "temperatures", "temp", "hot", "heat"}
STORAGE = {"storage", "card", "space"}
VOLUME = {"volume", "louder", "softer", "quieter"}
SPEED = {"speed", "cruise"}
MIC_LEVEL = {"level", "sensitivity", "boost", "gain"}
MORE = {"increase", "up", "raise", "higher", "more", "louder"}
LESS = {"decrease", "down", "lower", "less", "softer", "quieter"}
TIMER_UNITS = {"second": 1, "seconds": 1, "minute": 60, "minutes": 60, "hour": 3600, "hours": 3600}

# every word the assistant listens for (the recognizer's grammar); anything else is heard as unknown
VOCABULARY = sorted({
  *DEFAULT_WAKE, "okay", "please", "the", "a", "can", "you", "to", "is", "what", "whats", "what's", "it", "me", "this",
  "my", "i'm", "im", "turn", "switch", "set", "change", "go", "back", "that's", "thats", "enough", "yes", "no", "yeah",
  "nope", "record", "recording", "mute", "status", "experimental", "mode", "chill", "follow", "closer", "tighter",
  "farther", "further", "more", "room", "give", "line", "assist", "rolling", "stops", "full", "match", "matching",
  "fairy", "tale", "green", "light", "alert", "alerts", "lead", "car", "show", "hide", "battery", "quiet", "be",
  "talk", "move", "scoot", "bit", "left", "right", "offset", "camera", "where", "am", "i", "steer", "steering",
  "ratio", "looser", "up", "down", "range", "fixed", "learned", "point",
  "timer", "for", "an", "half", "cancel", "how", "much", "time", "remaining", "and",
  "memo", "memos", "note", "voice", "take", "new", "play", "delete", "erase", "last", "latest",
  "reset", "calibration", "calibrate", "recalibrate", "restore", "send", "upload", "google", "drive", "all",
  "good", "night", "weather", "today", "forecast", "chestnut", "four", "device", "sd", "free", "pan", "center",
  "straight", "ahead", "speaker", "doing", "how's", "hows", "sentry", "fingerprint", "demo", "quick",
  "live", "stream", "streaming", "youtube", "grid", "selfie", "forward", "view",
} | ON | OFF | MIC | GREET | TEMPERATURE | STORAGE | VOLUME | SPEED | MIC_LEVEL | MORE | LESS | set(NUMBER_WORDS)
  | set(TIMER_UNITS))


@dataclass(frozen=True)
class Command:
  name: str
  value: float | None = None
  sure: bool = True  # False: a number she isn't sure of (ask "Did you say ...?")


def _has(words: set[str], *any_of: set[str] | str) -> bool:
  return all((w in words) if isinstance(w, str) else bool(words & w) for w in any_of)


def _switch(words: set[str]) -> bool | None:
  """True for on, False for off, None if neither or both."""
  on, off = bool(words & ON), bool(words & OFF)
  return on if on != off else None


def parse_number(tokens: list[str]) -> float | None:
  """'sixteen point one' -> 16.1, 'sixteen point one zero' / 'sixteen ten' -> 16.1, 'nineteen point five' -> 19.5,
  '16.10' -> 16.1. None without one."""
  for t in tokens:  # digits, if the recognizer wrote them as such
    try:
      if any(c.isdigit() for c in t):
        return round(float(t), 2)
    except ValueError:
      pass
  nums = [(i, NUMBER_WORDS[t]) for i, t in enumerate(tokens) if t in NUMBER_WORDS]
  if not nums:
    return None
  i0, whole = nums[0]
  rest = [(i, n) for i, n in nums[1:]]
  if whole in TENS and rest and rest[0][1] < 10 and rest[0][0] == i0 + 1:  # "twenty three", "forty five"
    whole += rest[0][1]
    rest = rest[1:]
  if not rest:
    return float(whole)
  decimals = "".join(str(n) for _, n in rest)
  try:
    return round(whole + float("0." + decimals), 2)
  except ValueError:
    return None


def parse_duration(tokens: list[str]) -> float | None:
  """Seconds in "ten minutes", "forty five seconds", "an hour", "one and a half hours", "two hours"; None without one.
  A number without a unit is minutes."""
  unit = next((TIMER_UNITS[x] for x in tokens if x in TIMER_UNITS), 60)
  nums = [x for x in tokens if x in NUMBER_WORDS or any(c.isdigit() for c in x)]
  if nums:
    n = parse_number([x for x in tokens if x in NUMBER_WORDS or x == "point" or any(c.isdigit() for c in x)])
  elif ("an" in tokens or "a" in tokens) and any(x in TIMER_UNITS for x in tokens):  # "an hour", "a minute"
    n = 1.0
  else:
    return None
  if n is None:
    return None
  if "half" in tokens:
    n += 0.5
  return n * unit


def parse(tokens: list[str]) -> Command | None:
  """The command in the words heard after "Hey comma", or None."""
  t = [w.lower().strip(".,?!") for w in tokens if w]
  w = set(t)
  sw = _switch(w)

  # greetings: "good morning", "good evening", "hello"
  if w & GREET or ("good" in w and "night" in w):
    return Command("greet")

  # the weather: "weather today", "what's the weather", "forecast"
  if w & {"weather", "forecast"}:
    return Command("weather")

  # temperatures: "chestnut temperature", "comma four temperature" ("temperature" alone: both)
  if w & TEMPERATURE:
    if "chestnut" in w and not w & {"comma", "four", "device"}:
      return Command("temp_chestnut")
    if w & {"comma", "four", "device"} and "chestnut" not in w:
      return Command("temp_comma")
    return Command("temp_all")

  # the dashcam's storage: "sd card storage", "how much space is left"
  if w & STORAGE and "timer" not in w:
    return Command("storage")

  # the gimbal camera (OBSBOT): "pan to the left", "pan right", "pan center"
  if "pan" in w:
    if w & {"center", "straight", "ahead", "back"} or ("left" in w and "right" in w):
      return Command("pan_center")
    if "left" in w:
      return Command("pan_left")
    if "right" in w:
      return Command("pan_right")
    return None

  # how well she hears: "increase mic level", "decrease mic level", "mic level" (the USB-C mic's boost)
  if w & MIC and w & MIC_LEVEL:
    more, less = bool(w & MORE), bool(w & LESS)
    if more != less:
      return Command("mic_level_up") if more else Command("mic_level_down")
    return Command("mic_level_status")

  # the speaker: "speaker volume up", "louder", "volume down"
  if w & VOLUME:
    if w & {"louder", "up"} and not w & {"softer", "quieter", "down"}:
      return Command("volume_up")
    if w & {"softer", "quieter", "down"} and not w & {"louder", "up"}:
      return Command("volume_down")
    return Command("volume_status")

  # calibration: "restore calibration" (the last finished one from the drive logs), "reset calibration", "recalibrate"
  # (the assistant asks yes or no first)
  if "restore" in w and w & {"calibration", "calibrate"}:
    return Command("calib_restore")
  if "recalibrate" in w or (w & {"calibration", "calibrate"} and w & {"reset", "redo"}):
    return Command("calib_reset")

  # voice memos: "take a memo", "play my memo", "delete my memo" (before "record": "record a memo" is a memo)
  if w & {"memo", "memos", "note"}:
    if w & {"send", "upload"} or "drive" in w:  # "send my memo to google drive", "upload all my memos"
      return Command("memo_upload_all") if "all" in w else Command("memo_upload")
    if "play" in w:
      return Command("memo_play")
    if w & {"delete", "erase"}:
      return Command("memo_delete")
    if w & OFF or "cancel" in w:
      return Command("memo_cancel")
    return Command("memo_start")

  # the timer: "set a timer for ten minutes", "how much time is left", "cancel the timer"
  if "timer" in w or ("time" in w and w & {"left", "remaining"}):
    if w & {"cancel", "stop", "off", "kill"}:
      return Command("timer_cancel")
    if w & {"how", "much", "left", "remaining", "what", "what's", "whats", "status"}:
      return Command("timer_status")
    d = parse_duration(t)
    return Command("timer_set", d) if d else None

  # going live on YouTube (GoLive, go_live.py): "go live", "stop live", "end the stream"; its picture: "grid view",
  # "selfie view", "forward view"
  if w & {"live", "stream", "streaming", "youtube"}:
    return Command("golive_off") if (w & OFF or "end" in w) else Command("golive_on")
  if "view" in w or "grid" in w:
    if "grid" in w:
      return Command("golive_layout", 1)
    if "selfie" in w:
      return Command("golive_layout", 2)
    if "forward" in w:
      return Command("golive_layout", 0)

  # sentry mode (BlindspotCamSentry): "sentry mode", "sentry mode off", "is sentry on" (before "record")
  if "sentry" in w:
    if "is" in w or "status" in w or w & {"what", "what's", "whats"}:
      return Command("sentry_status")
    return Command("sentry_off") if sw is False else Command("sentry_on")

  # the fingerprint update demo (FingerprintUpdateDemo, fingerprint_update.py): "fingerprint demo" (with "asking the car
  # again"), "quick fingerprint demo" (straight through), "fingerprint demo off"; it runs at the next car start
  if "fingerprint" in w:
    if w & OFF or "cancel" in w:
      return Command("fp_demo_off")
    return Command("fp_demo_quick") if "quick" in w else Command("fp_demo")

  # recording the cabin into the overlay videos (only ever started by voice)
  if "record" in w or "recording" in w:
    if w & MIC:
      pass  # "turn the mic on, start recording": the mic command below
    elif w & OFF or "enough" in w:
      return Command("record_stop")
    else:
      return Command("record_start")
  if "enough" in w and ("that's" in w or "thats" in w):
    return Command("record_stop")

  # the mic (comma connect's audio, RecordAudio)
  if w & MIC or "mute" in w:
    if "is" in w or "status" in w or ("what" in w or "what's" in w or "whats" in w):
      return Command("mic_status")
    if "mute" in w:
      return Command("mic_off")
    return Command("mic_on") if sw is True else Command("mic_off") if sw is False else None

  # steer ratio
  if _has(w, {"steer", "steering"}) and ("ratio" in w or w & {"tighter", "looser", "up", "down"}):
    if "range" in w:
      return Command("ratio_range")
    if "fixed" in w:
      return Command("ratio_fixed_on") if sw is True else Command("ratio_fixed_off") if sw is False else None
    if "learned" in w:
      return Command("ratio_fixed_off")
    n = parse_number(t)
    if n is not None:
      return Command("ratio_set", n)
    if "tighter" in w or "down" in w:
      return Command("ratio_down")
    if "looser" in w or "up" in w:
      return Command("ratio_up")
    return Command("ratio_status")  # "show steer ratio", "what's the steer ratio", "steer ratio"

  # camera offset: one 0.01 step a command (no "center"); the offset said without left / right ("show camera offset",
  # "what's the offset", "camera offset") is its status
  if "offset" in w and not (w & {"left", "right"}):
    if "up" in w and "down" not in w:  # "camera offset up": +0.01, as "move left"
      return Command("offset_left")
    if "down" in w and "up" not in w:  # "camera offset down": -0.01, as "move right"
      return Command("offset_right")
    return Command("offset_status")
  if "where" in w and "am" in w:
    return Command("offset_status")
  if w & {"left", "right"} and (w & {"move", "scoot", "bit", "offset", "camera"}):
    if "left" in w and "right" in w:
      return None
    return Command("offset_left") if "left" in w else Command("offset_right")

  # the car: "car status", "how's the car doing"
  if "car" in w and (w & {"status", "doing", "how's", "hows"} or w == {"car"}):
    return Command("car_status")

  # the set speed: "set speed to forty five", "cruise sixty", "what's my set speed" (openpilot's own cruise only)
  if w & SPEED:
    n = parse_number(t)
    if n is not None:
      return Command("speed_set", float(round(n)))
    return Command("speed_status")

  # driving
  if "experimental" in w:
    return Command("experimental_off") if sw is False else Command("experimental_on")
  if "chill" in w:
    return Command("experimental_off")
  if "follow" in w or "room" in w or ("back" in w and "off" in w):
    if w & {"closer", "tighter"}:
      return Command("follow_closer")
    if w & {"farther", "further"} or "room" in w or ("back" in w and "off" in w):
      return Command("follow_farther")
    return None
  if "line" in w and "assist" in w:
    sw = _switch(w - {"stop"})  # "stop" is part of the name here
    return Command("stop_line_on") if sw is True else Command("stop_line_off") if sw is False else None
  if "rolling" in w:
    return Command("rolling_on") if sw is True else Command("rolling_off") if sw is False else None
  if "match" in w or "matching" in w or ("fairy" in w and "tale" in w):
    return Command("match_on") if sw is True else Command("match_off") if sw is False else None
  if "green" in w and "light" in w:
    return Command("green_alert_on") if sw is True else Command("green_alert_off") if sw is False else None
  if "lead" in w and "car" in w:
    return Command("lead_alert_on") if sw is True else Command("lead_alert_off") if sw is False else None

  # screen
  if "battery" in w:
    if "show" in w or sw is True:
      return Command("battery_show")
    if "hide" in w or sw is False:
      return Command("battery_hide")
    return None

  # The assistant itself
  if "quiet" in w:
    return Command("voice_off")
  if "talk" in w or (("i'm" in w or "im" in w) and "back" in w):
    return Command("voice_on")
  return None


def yes_no(tokens: list[str]) -> bool | None:
  w = {x.lower().strip(".,?!") for x in tokens}
  yes, no = bool(w & {"yes", "yeah"}), bool(w & {"no", "nope"})
  return yes if yes != no else None


def wake_words(text: str | None) -> tuple[str, ...] | None:
  """The trigger words someone typed ("Hey Juniper", "computer"), cleaned up, or None if they won't work well:
  letters only, 1-3 words, and enough to say that normal talk won't set it off (two words, or one of 6+ letters)."""
  if not text:
    return None
  words = tuple(w for w in "".join(c if c.isalpha() or c in " '" else " " for c in text.lower()).split() if w)
  if not words or len(words) > WAKE_MAX_WORDS or any(len(w) < 2 for w in words):
    return None
  if len(words) == 1 and len(words[0]) < 6:
    return None
  return words


def after_wake(tokens: list[str], wake: tuple[str, ...] = DEFAULT_WAKE) -> list[str] | None:
  """The words after the trigger words (an empty list if it was only called), or None if it wasn't called. The words
  must come in order, together: "comma" alone doesn't call "Hey comma". For "hey ...", "okay ..." works too."""
  low = [x.lower().strip(".,?!") for x in tokens]
  n = len(wake)
  for i in range(len(low) - n + 1):
    got = tuple(low[i:i + n])
    if got == wake or (wake[0] == "hey" and got == ("okay",) + wake[1:]):
      return tokens[i + n:]
  return None
