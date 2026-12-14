#!/usr/bin/env python3
"""The assistant: voice commands for the comma (VOICE_DESIGN.md). "Hey comma, …", and she does it and answers.

The assistant is the external mic: she listens to micd's audio only while it comes from the USB-C mic (micd uses it while the
Hey comma toggle is on and it's plugged in), never the built-in one.
Recognition is offline, on the comma (Vosk, limited to the assistant's words); audio is heard, matched and dropped. Only the
cabin recording the driver asks for ("Hey comma, record") is kept, for the qcamera overlay videos (cabin.py).

The UI reads the assistant's state from /dev/shm/voice.json (the chip, her captions, REC, the hold-the-wheel prompt).

Setup once on the comma (online): pip install vosk, and the small English model in /data/voice/
(see VOICE_DESIGN.md, "Setup").
"""
import json
import random
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from openpilot.selfdrive.voice.cabin import CabinRecorder, clean_old
from openpilot.selfdrive.voice.memo import MemoRecorder
from openpilot.selfdrive.voice.memo_upload import MemoUploader
from openpilot.selfdrive.voice import set_speed
from openpilot.selfdrive.voice.wake_train import TRAIN_PARAM, WakeMatcher, WakeTrainer
from openpilot.selfdrive.ui.narration_text import (GREETINGS, NUMBERS, greeting_caption, greeting_choices, name_clip, resolve_name,
                                                   weather_condition, weather_parts)
from openpilot.selfdrive.ui.narration_weather import CACHE_PARAM, WeatherFetcher, position_from_param
from openpilot.selfdrive.voice.intents import DEFAULT_WAKE, VOCABULARY, WAKE_PARAM, Command, after_wake, parse, wake_words, yes_no

STATE_FILE = Path('/dev/shm/voice.json')
MODEL_ROOT = Path('/data/voice')
OLD_ROOT = Path('/data/stella')  # where it all was before the rename: moved over once (move_old_root)
WARNED_FILE = MODEL_ROOT / 'warned_recording'
SETTING = "VoiceEnabled"

LISTEN_S = 4.0  # s she listens after her name alone
STRAY_S = 3.0  # s after her chime: one word that isn't a command is its echo (or a bump), not a try
CHIME_GAP_S = 2.5  # s: a chime this soon after the last one isn't played (the caption still shows)
WOKE_AGAIN_S = 2.0  # the trigger words heard again this soon (your takes, then the recognizer): one chime
CONFIRM_S = 5.0  # s to answer "Did you say …?"
HOLD_S = 5.0  # s to put force on the wheel for a camera offset change
SETTLE_S = 2.0  # s after a camera offset change before another
CAPTION_S = 3.5
WARN_S = 10.0
STANDSTILL_V = 0.1  # m/s, as the on-screen steer ratio control
OFFSET_STEP = 0.01  # m
OFFSET_MAX = 0.35  # m
TIMER_MAX_S = 160 * 60  # the narrator's numbers go to 160
RATIO_STEP = 0.1
RATIO_MIN_FACTOR, RATIO_MAX_FACTOR, RATIO_ABS_MAX = 0.75, 1.25, 23.33
UNSURE_CONF = 0.6  # a number heard with less confidence than this is asked back
JUNK_CONF = 0.5  # a word heard with less confidence than this (noise, her chime's echo squeezed into a word) is dropped
STRAY_WORDS = 2  # after "hey comma", this many words or fewer that aren't a command are noise: her name alone, no "Sorry"
WAKE_CONF = 0.75
# the high-beam stalk pushed forward calls her too (as "hey comma": the chime, and she listens). Honda STALK_STATUS
# 0x374 byte 5 bit 7 (HIGH_BEAM_HOLD): on the 2025 Accord it flips once per push, so each change is one push.
# (The same push opens the rear camera view: selfdrive/dashcam/blindspotd.py.)
STALK_STATUS, PUSH_BYTE, PUSH_MASK = 884, 5, 0x80  # the trigger words heard with less confidence than this (talk squeezed into her words) don't call her
CALIB_DELAY_S = 3.0  # s between her answer and the reset (the reset restarts openpilot's driving processes, her too)
CALIB_PARAMS = ("CalibrationParams", "LiveTorqueParameters", "LiveParametersV2", "LiveDelay")  # as Settings -> Device
BOOST_PARAM, BOOST_DEFAULT, BOOST_MAX = "VoiceMicBoost", 3, 8  # x: the USB-C mic turned up for the recognizer only
CHIME = "[chime]"
WARNING = "California and some other states require everyone in the car to agree to be recorded. Tell your passengers."
REFERENCE_CFG = Path('/data/stop_ref/reference.json')
LOCAL_TZ = ZoneInfo("America/Los_Angeles")  # as the narrator's greeting and the HUD clock
WEATHER_WAIT_S = 8.0  # s she waits for a fresh forecast before giving up
VOLUME_PARAM, VOLUME_STEP, VOLUME_MIN, VOLUME_MAX = "DriveNarrationVolume", 10, 10, 100  # her voice, %
SPEED_RANGE = {False: (20, 90), True: (30, 145)}  # mph / km/h she can set (openpilot's own cruise)
SPEED_CONFIRM_JUMP = 15  # a set speed this much over the current one is asked back first
SPEED_WAIT_S = 2.0
EXP_WAIT_S = 2.5  # s for openpilot to show the new mode before she says it didn't switch  # s to see the new set speed on the car before saying it didn't take
MPH = 1.609344  # km/h
PAN = {"pan_left": ("left", "Panning left."), "pan_right": ("right", "Panning right."),
       "pan_center": ("center", "Camera centered.")}
# said after "good morning" etc., one at random, after the narrator's own greeting
GREET_EXTRAS = ["Hope you slept well.", "What can I do for you?", "Great day for a drive.", "I'm all ears.",
                "Let's make it a smooth one.", "Coffee first, then the road.", "Good to see you.", "At your service."]

TOGGLES = {  # command -> (param, value, caption)
  "stop_line_on": ("StopLineAssist", True, "Stop line assist on"), "stop_line_off": ("StopLineAssist", False, "Stop line assist off"),
  "rolling_on": ("CaliforniaStop", True, "Rolling stops"), "rolling_off": ("CaliforniaStop", False, "Full stops at signs"),
  "green_alert_on": ("GreenLightAlert", True, "Green light alerts on"),
  "green_alert_off": ("GreenLightAlert", False, "Green light alerts off"),
  "lead_alert_on": ("LeadDepartAlert", True, "Lead car alerts on"), "lead_alert_off": ("LeadDepartAlert", False, "Lead car alerts off"),
  "battery_show": ("ShowBatteryBadge", True, "Battery shown"), "battery_hide": ("ShowBatteryBadge", False, "Battery hidden"),
  "sentry_on": ("BlindspotCamSentry", True, "Sentry mode on"), "sentry_off": ("BlindspotCamSentry", False, "Sentry mode off"),
  "mic_on": ("RecordAudio", True, "Mic's on. I'm recording the cabin for comma connect."),
  "mic_off": ("RecordAudio", False, "Okay, going quiet."),
  "voice_off": ("DriveNarrationVoice", False, "Going quiet"), "voice_on": ("DriveNarrationVoice", True, "I'm back"),
}


def ratio_list(base: float) -> list[float]:
  """The steer ratios the assistant can set: 75%..125% of the base (never over 23.33), every 0.1."""
  lo = round(min(base * RATIO_MIN_FACTOR, RATIO_ABS_MAX), 1)
  hi = round(max(lo, min(base * RATIO_MAX_FACTOR, RATIO_ABS_MAX)), 1)
  n = int(round((hi - lo) / RATIO_STEP))
  return [round(lo + i * RATIO_STEP, 1) for i in range(n + 1)]


def ratio_parts(r: float) -> list[str]:
  """"16.1" -> the narrator's "16", "point", "1"; below zero, "minus" first."""
  whole, dec = f"{abs(r):.1f}".split(".")
  return (["minus"] if r < 0 and f"{abs(r):.1f}" != "0.0" else []) + ([whole, "point", dec] if dec != "0" else [whole])


def offset_text(v: float) -> str:
  """The offset as the screen shows it: "+0.03", "-0.12"."""
  return f"{v:+.2f}"


def _range_parts(values: list[float]) -> list[str]:
  return ["From"] + ratio_parts(values[0]) + ["to"] + ratio_parts(values[-1])


def offset_parts(v: float) -> list[str]:
  """The narrator's clips for an offset, read just as the screen shows it, sign and all:
  "-0.03" -> "minus", "zero", "point", "zero", "3"; "+0.03" -> "plus", "zero", "point", "zero", "3"."""
  sign, whole, dec = offset_text(v)[0], *offset_text(v)[1:].split(".")

  def digit(d: str) -> str:
    return "zero" if d == "0" else d
  return (["plus"] if sign == "+" else ["minus"]) + [digit(whole), "point"] + [digit(d) for d in dec]


def spoken(text: str) -> str:
  """A caption as its narrator clip's text: ends with a full stop (the narrator pauses after it)."""
  return text if text[-1:] in ".?!" else text + "."


# The assistant's own narrator clips (made on the comma by make_clips.py, in every voice); numbers, "point" and the lines the
# narrator already had come from the existing clips. Every reply below is one of these, or built from them.
LINES = [
  "Recording the cabin.", "Recording stopped.", "Mic's on. I'm recording the cabin for comma connect.",
  "Okay, going quiet.", "The mic is on.", "The mic is off.", "Going quiet.", "I'm back.",
  "Experimental mode on.", "Chill mode.", "Closer follow.", "Farther follow.",
  "That's as close as it goes.", "That's as far as it goes.",
  "Stop line assist on.", "Stop line assist off.", "Rolling stops.", "Full stops at signs.",
  "Green light alerts on.", "Green light alerts off.", "Lead car alerts on.", "Lead car alerts off.",
  "Marked.", "Battery shown.", "Battery hidden.", "Sentry mode on.", "Sentry mode off.", "Sentry mode is on.", "Sentry mode is off.",
  "Going live on YouTube.", "Stream ended.", "Not while driving.", "No YouTube stream key yet.",
  "Forward view.", "Grid view.", "Selfie view.", "Matching Fairy Tale.", "Own stops.",
  "Sorry, say that again?", "Okay, no change.", "One at a time.", "Hands on the wheel.",
  "No change. Hands on the wheel first.", "Camera offset,", "plus", "minus", "zero",
  "Steer ratio", "fixed.", "learned.", "Learned steer ratio.", "The steer ratio isn't learned yet.",
  "Can't change the steer ratio while driving. Stop first.", "Did you say", "Say yes or no.",
  "From", "to", "isn't in range.",
  "Timer set for", "second.", "seconds.", "minute.", "minutes.", "Timer cancelled.", "No timer running.",
  "Timer done.", "second left.", "seconds left.", "minute left.", "minutes left.", "That's longer than I can time.",
  "Memo saved.", "Nothing to save.", "No memos yet.", "Memo deleted.", "Already recording a memo.", "Memo cancelled.",
  "Reset calibration? Say yes or no.", "Calibration reset. It relearns as you drive.",
  "Disengage to reset calibration.", "Stop first to reset calibration.",
  "Restore the last calibration? Say yes or no.", "Restoring calibration.", "Calibration restored.",
  "No calibration to restore.", "Disengage to restore calibration.", "Stop first to restore calibration.",
  "Sending your memo to Google Drive.", "Sending your memos to Google Drive.", "Memo sent to Google Drive.",
  "Memos sent to Google Drive.", "Couldn't send it. Check the internet.", "Google Drive isn't set up.",
  "Already sending.", "All your memos are already sent.",
  # weather, temperatures, storage, the camera, the speaker, the car, the set speed
  "Today, a high of", "and a low of", "Checking the weather.", "No weather yet. It needs the internet.",
  "Couldn't get the weather.", "The comma is", "The chestnut is", "degrees Celsius.", "The chestnut isn't connected.",
  "No temperature yet.", "SD card", "percent full.", "gigabytes free.", "No SD card.", "The comma has",
  "The SD card isn't ready yet.", "Panning left.", "Panning right.", "Camera centered.",
  "The camera can't pan right now.", "Volume", "percent.", "That's as loud as it goes.", "That's as quiet as it goes.",
  "openpilot is engaged.", "openpilot is off.", "Set speed", "Battery", "volts.", "A door is open.",
  "Seatbelt unbuckled.", "Doors closed.", "Engage openpilot first.", "Set speed works with openpilot's own cruise only.",
  "Couldn't change the set speed.", "No set speed yet.",
  "Mic level", "That's as high as it goes.", "That's as low as it goes.",
  "Experimental mode needs openpilot on the gas and brakes.", "Trigger words saved.", "Experimental mode didn't switch.",
] + GREET_EXTRAS
MEMO = "memo:"  # a narrator part "memo:<file>" plays that memo from /data/voice/memos (soundd, audio_routing)


def num_parts(n: int) -> list[str] | None:
  """A whole number as the narrator's clips: 0 -> "zero", 1-160 -> its own clip; None past those."""
  n = int(round(n))
  return ["zero"] if n == 0 else [str(n)] if n in NUMBERS else None


def decimal_parts(v: float) -> list[str] | None:
  """12.4 -> "12", "point", "4" (one decimal); None when the whole part has no clip."""
  whole, dec = f"{v:.1f}".split(".")
  head = num_parts(int(whole))
  return None if head is None else head + ["point", "zero" if dec == "0" else dec]


def today_range(cache, now: float, metric: bool, tz=LOCAL_TZ) -> tuple[int, int] | None:
  """Today's high and low (local day) from the saved forecast, in the unit asked for; None without one."""
  try:
    day = datetime.fromtimestamp(now, tz).date()
    temps = [c for ts, c in zip(cache["time"], cache["temp"], strict=False)
             if c is not None and datetime.fromtimestamp(ts, tz).date() == day]
  except (KeyError, TypeError, ValueError, OSError):
    return None
  if not temps:
    return None
  conv = (lambda c: c) if metric else (lambda c: c * 9 / 5 + 32)
  return round(conv(max(temps))), round(conv(min(temps)))


def local_now(tz=LOCAL_TZ) -> datetime | None:
  """The time of day here, or None while the comma's clock isn't set yet (before GPS or internet time)."""
  t = datetime.now(tz)
  return t if t.year >= 2025 else None


def storage_info() -> dict:
  """The dashcam's card (a USB SD card reader on the hub) and the comma's own space, in bytes."""
  from openpilot.selfdrive.dashcam import storage
  info = {"card": bool(storage.usb_disks()), "mounted": storage.is_mounted(storage.MOUNT_POINT)}
  for key, path in (("card_du", storage.MOUNT_POINT if info["mounted"] else None), ("data_du", Path('/data'))):
    try:
      info[key] = shutil.disk_usage(path) if path is not None else None
    except OSError:
      info[key] = None
  return info


def _ptz(action: str) -> dict:
  from openpilot.selfdrive.dashcam import ptz
  return ptz.send(action)


def duration_parts(sec: float, suffix: str = ".") -> list[str]:
  """The narrator's clips for a duration: "10", "minutes." / "45", "seconds." (whole minutes from a minute up)."""
  sec = int(round(sec))
  if sec >= 60:
    n, unit = int(round(sec / 60)), "minute"
  else:
    n, unit = max(1, sec), "second"
  return [str(n), f"{unit}{'s' if n != 1 else ''}{suffix}"]


def duration_text(sec: float) -> str:
  n, unit = duration_parts(sec, "")
  return f"{n} {unit}"


def clock(sec: float) -> str:
  """The countdown: 1:05:00, 9:59, 0:07."""
  sec = max(0, int(-(-sec // 1)))  # round up: it reads 0:00 only when it's done
  h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
  return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Voice:
  """What the assistant does with what she hears; no audio or messaging here (testable)."""
  def __init__(self, params, say=lambda parts: None, cabin: CabinRecorder | None = None, warned_file: Path = WARNED_FILE,
               reference_cfg: Path = REFERENCE_CFG, memo: MemoRecorder | None = None,
               uploader: MemoUploader | None = None, weather=None, storage=storage_info, ptz_send=_ptz,
               speed_request=set_speed.request, now=local_now, rng: random.Random | None = None):
    self.params = params
    self.say = say  # narrator line: a list of clip texts ([CHIME] first); unavailable clips fall back to the chime
    self.cabin = cabin or CabinRecorder()
    self.warned_file = warned_file
    self.reference_cfg = reference_cfg
    self.listen_until = -1e9
    self.confirm: tuple[Command, float] | None = None
    self.caption: tuple[str, float] = ("", -1e9)
    self.warn: tuple[str, float] = ("", -1e9)
    self.prompt: dict | None = None  # the hold-the-wheel prompt: {"text", "deadline", "state", "until", "step"}
    self.panel: dict | None = None  # the control bar to open on the driving screen (_panel)
    self.last_offset_t = -1e9
    self.rec_since: float | None = None
    self.timer_end: float | None = None  # the timer, on the monotonic clock
    self.memo = memo or MemoRecorder()
    self.uploader = uploader or MemoUploader()
    self.wake: tuple[str, ...] = DEFAULT_WAKE  # the trigger words (VoiceWakeWords, checked against the model in main)
    self.wake_ok = True  # False: the ones typed in Settings aren't in the model's dictionary, so "hey comma" is used
    self.car = {"v_ego": 0.0, "steering_pressed": False, "learned_ratio": 0.0, "engaged": True}
    self.calib_reset_at: float | None = None  # the reset, a moment after she says so
    self.calib_restore: dict | None = None  # the restore looking through the drive logs, in the background
    self.weather = weather or WeatherFetcher(load=lambda: params.get(CACHE_PARAM), save=lambda c: params.put(CACHE_PARAM, c))
    self.weather_wait: float | None = None  # a fresh forecast on its way: she answers when it's here
    self.storage = storage
    self.ptz_send = ptz_send
    self.pan_thread: threading.Thread | None = None
    self.pan_result: tuple[str, dict] | None = None
    self.speed_request = speed_request
    self.speed_wait: tuple[float, int, float] | None = None  # (km/h asked, as said, give up at)
    self.exp_wait: tuple[bool, float] | None = None  # (experimental asked, give up at): answered once openpilot shows it
    self.now = now
    self.rng = rng or random.Random()
    self.boost = self._boost_param()  # the USB-C mic turned up this many times for the recognizer
    self.level = 0.0  # what she hears (after the boost), 0-1, the loudest since the screen last looked
    self.woke_at = -1e9  # the trigger words alone last heard (the chime)

  # ---------------------------------------------------------------- hearing
  def hear(self, words: list[str], t: float, min_conf: float = 1.0, wake_conf: float = 1.0) -> Command | None:
    """A finished utterance. Returns the command done (or asked about), if any. `wake_conf`: how sure the recognizer was
    of the trigger words in it (the lowest of theirs); unsure, they don't count."""
    if self.confirm is not None and t <= self.confirm[1]:
      ans = yes_no(words)
      if ans is not None:
        cmd, self.confirm = self.confirm[0], None
        if ans:  # a set speed said yes to isn't asked about again
          return self.do(Command("speed_set_ok" if cmd.name == "speed_set" else cmd.name, cmd.value), t)
        self._reply("Okay, no change", None, t)
        return None
    rest = after_wake(words, self.wake)
    if rest is not None and wake_conf < WAKE_CONF and t > self.listen_until:
      rest = None  # "hey comma" squeezed out of other talk: not her name
    called = rest is not None
    if rest is None:
      if t > self.listen_until:
        return None  # not called: nothing
      rest = words
    if not rest:
      self.wake_heard(t)  # her name alone: listening for a few seconds
      return None
    cmd = parse(rest)
    if cmd is None and len(rest) <= STRAY_WORDS:
      # a stray word or two ("hey comma, uh", her chime's echo, road noise): not a try. After her name it's her name
      # alone (the chime, once, and she listens); while she listens, she keeps listening. Never a "Sorry".
      if called:
        self.wake_heard(t)
      return None
    self.listen_until = -1e9
    if cmd is None:
      self._reply("Sorry, say that again?", None, t)
      return None
    if cmd.value is not None and min_conf < UNSURE_CONF:
      self.confirm = (cmd, t + CONFIRM_S)
      shown = f"{cmd.value:.0f}" if cmd.name == "speed_set" else f"{cmd.value:.1f}"
      self._reply(f"Did you say {shown}? Say yes or no", ["Did you say"] + ratio_parts(cmd.value) + ["Say yes or no."], t)
      return cmd
    return self.do(cmd, t)

  def wake_heard(self, t: float) -> None:
    """The trigger words alone (the recognizer, a partial result, or your own recorded takes): the chime, and she
    listens for a few seconds. Heard again right after (the same words, another way): she keeps listening, no second chime."""
    again = t - self.woke_at < WOKE_AGAIN_S
    self.woke_at = t
    self.listen_until = t + LISTEN_S
    if not again:
      self.say([CHIME])

  # ---------------------------------------------------------------- doing
  def do(self, cmd: Command, t: float) -> Command:
    n = cmd.name
    p = self.params
    if n in TOGGLES:
      key, value, text = TOGGLES[n]
      p.put_bool(key, value)
      self._reply(text, None, t)
      if n in ("mic_on", "sentry_on"):  # sentry records the cabin's sound too
        self._warn_once(t)
    elif n == "golive_on":
      if not p.get_bool("HomeOnroadActive"):  # she only runs onroad: without a home mode, that's a drive
        self._reply("Not while driving", None, t)
      elif not (p.get("YouTubeStreamKey") or "").strip():
        self._reply("No YouTube stream key yet", None, t)
      else:
        p.put_bool("GoLive", True)
        self._reply("Going live on YouTube", None, t)
        self._warn_once(t)
    elif n == "golive_off":
      p.put_bool("GoLive", False)
      self._reply("Stream ended", None, t)
    elif n == "golive_layout":
      layout = int(cmd.value or 0)
      p.put("GoLiveLayout", layout)
      self._reply(("Forward view", "Grid view", "Selfie view")[layout], None, t)
    elif n == "mark":  # the black box saves a clip around now (selfdrive/blackbox)
      from openpilot.selfdrive.blackbox.blackbox import mark
      mark()
      self._reply("Marked", None, t)
    elif n == "sentry_status":
      self._reply("Sentry mode is on" if p.get_bool("BlindspotCamSentry") else "Sentry mode is off", None, t)
    elif n == "mic_status":
      self._reply("The mic is on" if p.get_bool("RecordAudio") else "The mic is off", None, t)
    elif n == "record_start":
      if not self.cabin.on:
        self.cabin.start()
        self.rec_since = t
      self._reply("Recording the cabin", None, t)
      self._warn_once(t)
    elif n == "record_stop":
      self.cabin.stop()
      self.rec_since = None
      self._reply("Recording stopped", None, t)
    elif n in ("experimental_on", "experimental_off") and self.car.get("own_cruise") is False:
      # the car's own cruise (openpilot not on the gas and brakes): openpilot ignores the mode and the screen clears it
      self._reply("Experimental mode needs openpilot on the gas and brakes", None, t)
    elif n in ("experimental_on", "experimental_off"):
      on = n == "experimental_on"
      p.put_bool("ExperimentalMode", on)
      if self.car.get("experimental") is None:  # openpilot's own state unknown (not driving): as before, right away
        self._exp_said(on, t)
      else:  # answered once openpilot shows it (tick), or "didn't switch"
        self.exp_wait = (on, t + EXP_WAIT_S)
    elif n in ("follow_closer", "follow_farther"):
      cur = int(p.get("LongitudinalPersonality", return_default=True) or 1)
      new = max(0, cur - 1) if n == "follow_closer" else min(2, cur + 1)
      if new == cur:
        self._reply("That's as close as it goes" if n == "follow_closer" else "That's as far as it goes", None, t)
      else:
        p.put("LongitudinalPersonality", new)
        self._reply("Closer follow" if n == "follow_closer" else "Farther follow",
                    ["Closer follow."] if n == "follow_closer" else ["Farther follow."], t)
    elif n in ("match_on", "match_off"):
      self._set_match(n == "match_on")
      self._reply("Matching Fairy Tale" if n == "match_on" else "Own stops", None, t)
    elif n in ("offset_left", "offset_right"):
      self._offset_request(+1 if n == "offset_left" else -1, t)
    elif n == "offset_status":
      v = float(p.get("CameraOffset", return_default=True) or 0.0)
      self._reply(f"Camera offset: {offset_text(v)}", ["Camera offset,"] + offset_parts(v), t)
      self._panel("offset", t)
    elif n.startswith("ratio_"):
      self._ratio(cmd, t)
    elif n.startswith("timer_"):
      self._timer(cmd, t)
    elif n.startswith("memo_"):
      self._memo(cmd, t)
    elif n.startswith("calib_"):
      self._calibration(cmd, t)
    elif n == "greet":
      self._greet(t)
    elif n == "weather":
      self._weather(t)
    elif n.startswith("temp_"):
      self._temps(n, t)
    elif n == "storage":
      self._storage(t)
    elif n in PAN:
      self._pan(n, t)
    elif n.startswith("volume_"):
      self._volume(n, t)
    elif n.startswith("mic_level_"):
      self._mic_level(n, t)
    elif n == "car_status":
      self._car_status(t)
    elif n.startswith("speed_"):
      self._speed(cmd, t)
    return cmd

  # ---------------------------------------------------------------- good morning
  def _greet(self, t: float) -> None:
    """The narrator's greeting for the time of day, with the name she knows, a line of her own, and the weather."""
    p = self.params
    name = resolve_name(int(p.get("DriveNarrationNameId", return_default=True) or 0), p.get("DriveNarrationName") or "")
    now = self.now()
    greeting = self.rng.choice(greeting_choices(now.hour) if now is not None else GREETINGS["any"])
    extra = self.rng.choice(GREET_EXTRAS)
    spoken_name = name_clip(name) if name else None
    parts = ([spoken_name] if spoken_name else []) + [greeting, extra]
    w = self.weather.result(p.get_bool("IsMetric"))
    if w is not None:
      parts += weather_parts(w.temp, w.code, w.is_day, w.rain_chance)
    first, who = greeting_caption(greeting, name)
    self._reply(f"{first}, {who}" if who else first, parts, t)

  # ---------------------------------------------------------------- the weather
  def _weather(self, t: float) -> None:
    metric = self.params.get_bool("IsMetric")
    if self._say_weather(metric, t):
      return
    self.weather.start(position_from_param(self.params.get("LastGPSPositionFused")))  # none saved for now: fetch one
    if self.weather.busy:
      self.weather_wait = t + WEATHER_WAIT_S
      self._reply("Checking the weather", None, t)
    else:
      self._reply("No weather yet. It needs the internet", None, t)

  def _say_weather(self, metric: bool, t: float) -> bool:
    w = self.weather.result(metric)
    if w is None:
      return False
    unit = "C" if metric else "F"
    parts = weather_parts(w.temp, w.code, w.is_day, w.rain_chance)
    cond = (weather_condition(w.code, w.is_day) or "").replace("degrees and ", "").replace("degrees with ", "").rstrip(".")
    text = f"{round(w.temp)}°{unit}" + (f" and {cond}" if cond else "")
    cache = getattr(self.weather, "_cache", None)
    hl = today_range(cache, time.time(), metric) if cache else None  # noqa: TID251  forecast hours are wall clock
    if hl is not None:
      text += f" · High {hl[0]}° · Low {hl[1]}°"
      hi, lo = num_parts(hl[0]), num_parts(hl[1])
      if hi and lo:
        parts += ["Today, a high of"] + hi + ["and a low of"] + lo
    self._reply(text, parts or [CHIME], t)
    self._show(text, True, t)
    return True

  # ---------------------------------------------------------------- temperatures (comma four, chestnut)
  def _temps(self, n: str, t: float) -> None:
    comma, chestnut = self.car.get("comma_temp"), self.car.get("chestnut_temp")
    parts, text = [], []
    if n in ("temp_comma", "temp_all"):
      if comma is None:
        parts += ["No temperature yet."]
      else:
        parts += ["The comma is"] + (num_parts(comma) or []) + ["degrees Celsius."]
        text.append(f"comma four {round(comma)}°C")
    if n in ("temp_chestnut", "temp_all"):
      if chestnut is None:
        parts += ["The chestnut isn't connected."]
        text.append("Chestnut not connected")
      else:
        parts += ["The chestnut is"] + (num_parts(chestnut) or []) + ["degrees Celsius."]
        extra = self.car.get("chestnut_info") or ""
        text.append(f"Chestnut {round(chestnut)}°C" + (f" · {extra}" if extra else ""))
    caption = " · ".join(text) or "No temperature yet"
    self._reply(caption, parts, t)
    self._show(caption, bool(text), t)

  # ---------------------------------------------------------------- the dashcam's SD card
  def _storage(self, t: float) -> None:
    try:
      info = self.storage()
    except Exception:
      info = {"card": False, "mounted": False, "card_du": None, "data_du": None}
    def gb(b: int) -> int:
      return int(b // 1024 ** 3)
    du = info.get("card_du")
    if info.get("mounted") and du is not None:
      pct = int(round(100 * du.used / du.total)) if du.total else 0
      parts = ["SD card"] + (num_parts(pct) or []) + ["percent full."]
      if (free := num_parts(gb(du.free))) is not None:
        parts += free + ["gigabytes free."]
      text = f"SD card: {pct}% full · {gb(du.free)} GB free of {gb(du.total)} GB"
    elif info.get("card"):
      parts, text = ["The SD card isn't ready yet."], "SD card: not mounted yet"
    else:
      parts, text = ["No SD card."], "No SD card"
      data = info.get("data_du")
      if data is not None:
        text += f" · comma: {gb(data.free)} GB free"
        if (free := num_parts(gb(data.free))) is not None:
          parts += ["The comma has"] + free + ["gigabytes free."]
    self._reply(text, parts, t)
    self._show(text, bool(info.get("mounted")), t)

  # ---------------------------------------------------------------- the gimbal camera (OBSBOT)
  def _pan(self, n: str, t: float) -> None:
    if self.pan_thread is not None and self.pan_thread.is_alive():
      self._reply("One at a time", None, t)
      return
    action = PAN[n][0]
    def run():
      try:
        res = self.ptz_send(action)
      except Exception as e:
        res = {"ok": False, "msg": str(e)}
      self.pan_result = (n, res)
    self.pan_thread = threading.Thread(target=run, daemon=True, name="voice_pan")
    self.pan_thread.start()

  def _pan_done(self, t: float) -> None:
    if self.pan_result is None:
      return
    (n, res), self.pan_result = self.pan_result, None
    if res.get("ok"):
      self._reply(PAN[n][1].rstrip("."), None, t)
    else:
      self._reply("The camera can't pan right now", None, t)
      self._show("Camera: " + str(res.get("msg", "no camera"))[:60], False, t)

  # ---------------------------------------------------------------- her volume
  def _volume(self, n: str, t: float) -> None:
    p = self.params
    cur = int(p.get(VOLUME_PARAM, return_default=True) or 80)
    if n == "volume_status":
      new = cur
    else:
      step = VOLUME_STEP if n == "volume_up" else -VOLUME_STEP
      new = max(VOLUME_MIN, min(VOLUME_MAX, int(round(cur / VOLUME_STEP)) * VOLUME_STEP + step))
      if new == cur:
        self._reply("That's as loud as it goes" if n == "volume_up" else "That's as quiet as it goes", None, t)
        self._show(f"Volume {cur}%", False, t)
        return
      p.put(VOLUME_PARAM, new)  # before she answers: the answer is at the new level
    self._reply(f"Volume {new}%", ["Volume"] + (num_parts(new) or []) + ["percent."], t)
    self._show(f"Volume {new}%", True, t)

  # ---------------------------------------------------------------- how well she hears (the mic boost)
  def _boost_param(self) -> int:
    try:
      return max(1, min(BOOST_MAX, int(self.params.get(BOOST_PARAM, return_default=True) or BOOST_DEFAULT)))
    except (TypeError, ValueError):
      return BOOST_DEFAULT

  def _mic_level(self, n: str, t: float) -> None:
    cur = self._boost_param()
    new = cur if n == "mic_level_status" else max(1, min(BOOST_MAX, cur + (1 if n == "mic_level_up" else -1)))
    if n != "mic_level_status" and new == cur:
      self._reply("That's as high as it goes" if n == "mic_level_up" else "That's as low as it goes", None, t)
      self._show(f"Mic level {cur}x", False, t)
      return
    if new != cur:
      self.params.put(BOOST_PARAM, new)
    self.boost = new
    self._reply(f"Mic level {new}", ["Mic level"] + (num_parts(new) or []), t)
    self._show(f"Mic level {new}x", True, t)

  def hearing(self, pcm: bytes) -> bytes:
    """One block of the USB-C mic, turned up for the recognizer; its level kept for the screen's meter."""
    import numpy as np
    out = boost(pcm, float(self.boost))
    x = np.frombuffer(out, '<i2').astype(np.float64)
    if len(x):
      self.level = max(self.level, mic_meter(float(np.sqrt(np.mean(x * x)))))
    return out

  # ---------------------------------------------------------------- car status
  def _car_status(self, t: float) -> None:
    c, metric = self.car, self.params.get_bool("IsMetric")
    engaged = bool(c.get("engaged"))
    parts = ["openpilot is engaged." if engaged else "openpilot is off."]
    text = ["Engaged" if engaged else "openpilot off"]
    kph = float(c.get("v_cruise") or 0)
    if c.get("long_engaged") and 0 < kph < 250:
      n = int(round(kph if metric else kph / MPH))
      parts += ["Set speed"] + (num_parts(n) or [])
      text.append(f"Set {n}")
    volts = float(c.get("voltage") or 0)
    if volts > 1:
      parts += ["Battery"] + (decimal_parts(volts) or []) + ["volts."]
      text.append(f"{volts:.1f} V")
    if c.get("door_open"):
      parts.append("A door is open.")
      text.append("Door open")
    else:
      parts.append("Doors closed.")
      text.append("Doors closed")
    if c.get("seatbelt_unlatched"):
      parts.append("Seatbelt unbuckled.")
      text.append("Seatbelt off")
    if c.get("comma_temp") is not None:
      parts += ["The comma is"] + (num_parts(c["comma_temp"]) or []) + ["degrees Celsius."]
      text.append(f"comma {round(c['comma_temp'])}°C")
    caption = " · ".join(text)
    self._reply(caption, parts, t)
    self._show(caption, True, t)

  # ---------------------------------------------------------------- the set speed (openpilot's own cruise, engaged)
  def _speed(self, cmd: Command, t: float) -> None:
    c, metric = self.car, self.params.get_bool("IsMetric")
    unit = 1.0 if metric else MPH
    kph = float(c.get("v_cruise") or 0)
    cur = int(round(kph / unit)) if 0 < kph < 250 else None
    if cmd.name == "speed_status":
      if cur is None:
        self._reply("No set speed yet", None, t)
      else:
        self._reply(f"Set speed {cur}", ["Set speed"] + (num_parts(cur) or []), t)
        self._show(f"Set speed {cur}", True, t)
      return
    if c.get("own_cruise") is False:
      self._reply("Set speed works with openpilot's own cruise only", None, t)
      return
    if not c.get("long_engaged"):
      self._reply("Engage openpilot first", None, t)
      self._show("Set speed: engage first", False, t)
      return
    n = int(round(float(cmd.value or 0)))
    lo, hi = SPEED_RANGE[metric]
    if not lo <= n <= hi:
      self._reply(f"{n} isn't in range. From {lo} to {hi}",
                  (num_parts(n) or []) + ["isn't in range.", "From", str(lo), "to", str(hi)], t)
      self._show(f"{n} out of range ({lo} to {hi})", False, t)
      return
    if cmd.name == "speed_set" and cur is not None and n - cur > SPEED_CONFIRM_JUMP:  # a big jump up: asked first
      self.confirm = (Command("speed_set_ok", float(n)), t + CONFIRM_S)
      self._reply(f"Did you say {n}? Say yes or no", ["Did you say", str(n), "Say yes or no."], t)
      return
    try:
      self.speed_request(n * unit)
    except OSError:
      self._reply("Couldn't change the set speed", None, t)
      return
    self.speed_wait = (n * unit, n, t + SPEED_WAIT_S)

  # ---------------------------------------------------------------- reset calibration (as Settings -> Device)
  def _calib_refusal(self, what: str = "reset") -> str | None:
    """Why the calibration can't be reset (or restored) now, or None: disengaged (as the Settings button) and stopped
    (it restarts openpilot's driving processes)."""
    if self.car.get("engaged", True):
      return f"Disengage to {what} calibration"
    if abs(float(self.car.get("v_ego", 0.0))) > STANDSTILL_V:
      return f"Stop first to {what} calibration"
    return None

  def _calibration(self, cmd: Command, t: float) -> None:
    restoring = cmd.name.startswith("calib_restore")
    why = self._calib_refusal("restore" if restoring else "reset")
    if why is not None:
      self.confirm = None
      self._reply(why, None, t)
      self._show(why, False, t)
      return
    if cmd.name == "calib_restore":  # asked first too
      self.confirm = (Command("calib_restore_yes"), t + CONFIRM_S)
      self._reply("Restore the last calibration? Say yes or no", None, t)
      return
    if cmd.name == "calib_restore_yes":
      if self.calib_restore is None:
        self._start_calib_restore()
      self._reply("Restoring calibration", None, t)
      return
    if cmd.name == "calib_reset":  # asked first, always: "yes" resets, "no" or silence doesn't
      self.confirm = (Command("calib_reset_yes"), t + CONFIRM_S)
      self._reply("Reset calibration? Say yes or no", None, t)
      return
    self._reply("Calibration reset. It relearns as you drive", None, t)
    self._show("Calibration reset", True, t)
    self.calib_reset_at = t + CALIB_DELAY_S

  def _start_calib_restore(self) -> None:
    """Looks through the drive logs in the background (seconds); tick() saves it when found."""
    job: dict = {"done": False, "found": None}

    def run():
      try:
        from openpilot.selfdrive.locationd.car_profiles import Profiles
        pr = Profiles(self.params)
        job["profiles"], job["found"] = pr, pr.pick_restore(pr.active())  # the car you're in: saved, else its logs
      except Exception:
        job["found"] = None
      job["done"] = True
    self.calib_restore = job
    threading.Thread(target=run, name="calib_restore", daemon=True).start()

  def _finish_calib_restore(self, t: float) -> None:
    job = self.calib_restore
    if job is None or not job["done"]:
      return
    self.calib_restore = None
    found = job["found"]
    if found is None:
      self._reply("No calibration to restore", None, t)
      self._show("No calibration in the drive logs", False, t)
      return
    if (why := self._calib_refusal("restore")) is not None:  # started driving meanwhile
      self._reply(why, None, t)
      return
    desc = job["profiles"].apply_restore(found)
    self.params.put_bool("OnroadCycleRequested", True)
    self._reply("Calibration restored", None, t)
    self._show(f"Calibration restored ({desc})", True, t)

  def _do_calib_reset(self) -> None:
    for k in CALIB_PARAMS:
      self.params.remove(k)
    self.params.put_bool("CalibrationRelearn", True)  # auto restore calibration: relearn, don't put the old one back
    self.params.put_bool("OnroadCycleRequested", True)

  # ---------------------------------------------------------------- voice memos
  def _memo(self, cmd: Command, t: float) -> None:
    n = cmd.name
    if n == "memo_start":
      if self.memo.recording:
        self._reply("Already recording a memo", None, t)
        return
      self.memo.start(t)
      self.caption = ("Recording a memo: go ahead", t + CAPTION_S)
      self.say([CHIME])
    elif n == "memo_cancel":
      if self.memo.recording:
        self.memo.cancel()
        self._reply("Memo cancelled", None, t)
      else:
        self._reply("Nothing to save", None, t)
    elif n == "memo_play":
      last = self.memo.last()
      if last is None:
        self._reply("No memos yet", None, t)
      else:
        self.caption = ("Playing your last memo", t + CAPTION_S)
        self.say([CHIME, MEMO + last.name])
    elif n == "memo_delete":
      self._reply("Memo deleted" if self.memo.delete_last() else "No memos yet", None, t)
    elif n in ("memo_upload", "memo_upload_all"):
      self._memo_upload(n == "memo_upload_all", t)

  def _memo_upload(self, every: bool, t: float) -> None:
    """The newest memo (or every one not sent yet) to the Voice Memos folder in Google Drive, in the background."""
    if self.uploader.busy:
      self._reply("Already sending", None, t)
      return
    if not self.uploader.configured():
      self._reply("Google Drive isn't set up", None, t)
      return
    memos = self.memo.all()
    if not memos:
      self._reply("No memos yet", None, t)
      return
    paths = self.uploader.unsent(memos) if every else memos[-1:]
    if not paths:
      self._reply("All your memos are already sent", None, t)
      return
    self._reply("Sending your memos to Google Drive" if len(paths) > 1 else "Sending your memo to Google Drive", None, t)
    self.uploader.start(paths)

  def audio(self, pcm: bytes, t: float) -> None:
    """One block of the USB-C mic: for the voice memo (and the background level it measures)."""
    ev = self.memo.feed(pcm, t)
    if ev == "saved":
      self._reply("Memo saved", None, t)
    elif ev == "empty":
      self._reply("Nothing to save", None, t)

  # ---------------------------------------------------------------- the timer
  def _timer(self, cmd: Command, t: float) -> None:
    n = cmd.name
    if n == "timer_set":
      sec = float(cmd.value or 0)
      sec = int(round(sec / 60)) * 60 if sec >= 60 else int(round(sec))  # whole minutes, as she says it
      if sec > TIMER_MAX_S:
        self._reply("That's longer than I can time", None, t)
        return
      if sec < 1:
        self._reply("Sorry, say that again?", None, t)
        return
      self.timer_end = t + sec
      self._reply(f"Timer set for {duration_text(sec)}", ["Timer set for"] + duration_parts(sec), t)
    elif self.timer_end is None:
      self._reply("No timer running", None, t)
    elif n == "timer_cancel":
      self.timer_end = None
      self._reply("Timer cancelled", None, t)
    else:  # status
      left = self.timer_end - t
      self._reply(f"{duration_text(left)} left", duration_parts(left, " left."), t)

  def _show(self, text: str, ok: bool, t: float) -> None:
    """The big box on the driving screen, as the camera offset's result: green for a value or a change, grey when
    refused. Never over a hold-the-wheel prompt that's still waiting."""
    if self.prompt is not None and self.prompt["state"] == "wait":
      return
    self.prompt = {"text": text, "deadline": t, "state": "done" if ok else "none", "until": t + CAPTION_S, "step": 0}

  def _panel(self, kind: str, t: float) -> None:
    """Show the value on the driving screen's own control bar (the one a tap or a hold opens: "offset" or "ratio")
    instead of her small caption and the box: she still says it. Never over a hold-the-wheel prompt that's waiting."""
    self.caption = ("", 0.0)
    if self.prompt is not None and self.prompt["state"] != "wait":
      self.prompt = None
    self.panel = {"kind": kind, "id": f"{kind}-{t:.3f}", "until": t + CAPTION_S}

  def _reply(self, text: str, parts: list[str] | None, t: float) -> None:
    """Caption `text`; the narrator says `parts` (default: the caption itself, one of LINES)."""
    self.caption = (text, t + CAPTION_S)
    self.say(parts if parts is not None else [spoken(text)])

  def _warn_once(self, t: float) -> None:
    if self.warned_file.exists():
      return
    self.warn = (WARNING, t + WARN_S)
    try:
      self.warned_file.parent.mkdir(parents=True, exist_ok=True)
      self.warned_file.write_text("1")
    except OSError:
      pass

  def _set_match(self, on: bool) -> None:
    try:
      cfg = json.loads(self.reference_cfg.read_text())
    except (OSError, ValueError):
      cfg = {}
    cfg["enabled"] = on
    try:
      self.reference_cfg.parent.mkdir(parents=True, exist_ok=True)
      self.reference_cfg.write_text(json.dumps(cfg))
    except OSError:
      pass

  # ---------------------------------------------------------------- camera offset: one step, hands on the wheel first
  def _offset_request(self, direction: int, t: float) -> None:
    if (self.prompt is not None and self.prompt["state"] == "wait") or t - self.last_offset_t < SETTLE_S:
      self._reply("One at a time", None, t)
      return
    v = float(self.params.get("CameraOffset", return_default=True) or 0.0)
    if abs(v + direction * OFFSET_STEP) > OFFSET_MAX + 1e-9:
      self._reply("That's as far as it goes", None, t)
      return
    self.prompt = {"text": f"Hold the wheel to move {'left' if direction > 0 else 'right'}", "deadline": t + HOLD_S, "state": "wait",
                   "until": t + HOLD_S, "step": direction}
    self._reply("Hands on the wheel", None, t)

  # ---------------------------------------------------------------- steer ratio: standstill only, one value at a time
  def _ratio(self, cmd: Command, t: float) -> None:
    p, n = self.params, cmd.name
    enabled = bool(p.get_bool("FixedSteerRatioEnabled"))
    learned = float(self.car.get("learned_ratio") or 0.0)
    base = p.get("FixedSteerRatioBase") if enabled else None
    base = float(base) if base else (round(learned, 1) if learned > 0 else None)
    cur = p.get("FixedSteerRatio") if enabled else None
    cur = float(cur) if cur else (learned if learned > 0 else base)
    if n == "ratio_status":
      if cur:
        self._reply(f"Steer ratio {cur:.1f}, {'fixed' if enabled else 'learned'}",
                    ["Steer ratio"] + ratio_parts(cur) + ["fixed." if enabled else "learned."], t)
        self._panel("ratio", t)
      return
    if base is None:
      self._reply("The steer ratio isn't learned yet", None, t)
      self._show("Steer ratio not learned yet", False, t)
      return
    values = ratio_list(base)
    if n == "ratio_range":
      self._reply(f"From {values[0]:.1f} to {values[-1]:.1f}", _range_parts(values), t)
      self._show(f"Steer ratio range {values[0]:.1f} to {values[-1]:.1f}", True, t)
      return
    if abs(float(self.car.get("v_ego", 0.0))) > STANDSTILL_V:
      self.warn = ("Steer ratio can't be changed while driving", t + CAPTION_S)
      self._reply("Can't change the steer ratio while driving. Stop first", None, t)
      self._show("Steer ratio: stop first", False, t)
      return
    if n == "ratio_fixed_off":
      p.put_bool("FixedSteerRatioEnabled", False)
      p.remove("FixedSteerRatioBase")
      self._reply("Learned steer ratio", None, t)
      self._panel("ratio", t)
      return
    if n == "ratio_fixed_on":
      target = base
    elif n == "ratio_set":
      target = round(float(cmd.value), 1)
      if not any(abs(target - x) < 1e-6 for x in values):
        self._reply(f"{target:.1f} isn't in range. From {values[0]:.1f} to {values[-1]:.1f}",
                    ratio_parts(target) + ["isn't in range."] + _range_parts(values), t)
        self._show(f"{target:.1f} out of range ({values[0]:.1f} to {values[-1]:.1f})", False, t)
        return
    else:
      step = -RATIO_STEP if n == "ratio_down" else RATIO_STEP
      target = round((cur or base) + step, 1)
      if target < values[0] - 1e-6 or target > values[-1] + 1e-6:
        self._reply("That's as far as it goes", None, t)
        self._panel("ratio", t)
        return
    if not enabled:
      p.put("FixedSteerRatioBase", float(base))
      p.put_bool("FixedSteerRatioEnabled", True)
    p.put("FixedSteerRatio", float(target))
    self._reply(f"Steer ratio {target:.1f}", ["Steer ratio"] + ratio_parts(target), t)
    self._panel("ratio", t)

  def _exp_said(self, on: bool, t: float) -> None:
    if on:
      self._reply("Experimental mode on", ["Experimental mode on."], t)
    else:
      self._reply("Chill mode", ["Chill mode."], t)

  # ---------------------------------------------------------------- every frame
  def tick(self, t: float, car: dict) -> None:
    self.car = car
    if self.exp_wait is not None:
      on, until = self.exp_wait
      if car.get("experimental") is None or bool(car.get("experimental")) == on:
        self.exp_wait = None
        self._exp_said(on, t)
      elif t > until:
        self.exp_wait = None
        self._reply("Experimental mode didn't switch", None, t)
    self._pan_done(t)
    if self.weather_wait is not None and (not self.weather.busy or t > self.weather_wait):
      self.weather_wait = None
      if not self._say_weather(self.params.get_bool("IsMetric"), t):
        self._reply("Couldn't get the weather", None, t)
    if self.speed_wait is not None:
      kph, n, until = self.speed_wait
      if abs(float(car.get("v_cruise") or 0) - kph) < 1.0:  # the car shows it: done
        self.speed_wait = None
        self._reply(f"Set speed {n}", ["Set speed"] + (num_parts(n) or []), t)
        self._show(f"Set speed {n}", True, t)
      elif t > until:
        self.speed_wait = None
        self._reply("Couldn't change the set speed", None, t)
        self._show("Set speed: no change", False, t)
    done = self.uploader.poll()
    if done is not None:
      ok, tried = done
      if ok == tried:
        self._reply("Memos sent to Google Drive" if tried > 1 else "Memo sent to Google Drive", None, t)
      else:
        self._reply("Couldn't send it. Check the internet", None, t)
    self._finish_calib_restore(t)
    if self.calib_reset_at is not None and t >= self.calib_reset_at:
      self.calib_reset_at = None
      if self._calib_refusal() is None:  # still disengaged and stopped
        self._do_calib_reset()
    if self.timer_end is not None and t >= self.timer_end:
      self.timer_end = None
      self._reply("Timer done", [CHIME, "Timer done."], t)
      if self.prompt is None or self.prompt["state"] != "wait":
        self.prompt = {"text": "Timer done", "deadline": t, "state": "done", "until": t + 6.0, "step": 0}
    pr = self.prompt
    if pr is None:
      return
    if pr["state"] == "wait":
      if car.get("steering_pressed"):
        v = float(self.params.get("CameraOffset", return_default=True) or 0.0)
        v = round(max(-OFFSET_MAX, min(OFFSET_MAX, v + pr["step"] * OFFSET_STEP)), 2)
        self.params.put("CameraOffset", v)
        self.last_offset_t = t
        self.prompt = None
        self._reply(f"Camera offset: {offset_text(v)}", ["Camera offset,"] + offset_parts(v), t)
        self._panel("offset", t)
      elif t > pr["deadline"]:
        pr.update(state="none", text="No change", until=t + CAPTION_S)
        self._reply("No change. Hands on the wheel first", None, t)
    elif t > pr["until"]:
      self.prompt = None

  def state(self, t: float, extra: dict | None = None) -> dict:
    level, self.level = self.level, 0.0  # the loudest since the last look
    s = {"mic_level": round(level, 3), "boost": self.boost,
         "t": t, "listening": t <= self.listen_until, "caption": self.caption[0] if t <= self.caption[1] else "",
         "warn": self.warn[0] if t <= self.warn[1] else "", "rec": self.rec_since is not None and self.cabin.on,
         "rec_since": self.rec_since, "prompt": None,
         "timer": clock(self.timer_end - t) if self.timer_end is not None else "",
         "memo": clock(self.memo.elapsed(t)) if self.memo.recording else ""}
    if self.panel is not None and t <= self.panel["until"]:
      s["panel"] = {"kind": self.panel["kind"], "id": self.panel["id"]}
    if self.prompt is not None:
      s["prompt"] = {"text": self.prompt["text"], "state": self.prompt["state"],
                     "left": max(0.0, self.prompt["deadline"] - t) if self.prompt["state"] == "wait" else 0.0}
    s.update(extra or {})
    return s


# ---------------------------------------------------------------- the process

def _find_model() -> Path | None:
  try:
    for d in sorted(MODEL_ROOT.iterdir()):
      if d.is_dir() and d.name.startswith("vosk-model"):
        return d
  except OSError:
    pass
  return None


def missing_words(model_dir: Path) -> list[str]:
  """The assistant's words the model's vocabulary lacks (the recognizer ignores them); [] if the list can't be read."""
  known = known_words(model_dir)
  return [] if known is None else [w for w in VOCABULARY if w not in known]


def known_words(model_dir: Path) -> set[str] | None:
  """Every word the speech model knows, or None if its list can't be read."""
  for p in (model_dir / 'graph' / 'words.txt', model_dir / 'words.txt'):
    try:
      return {line.split()[0] for line in p.read_text(errors='ignore').splitlines() if line.strip()}
    except OSError:
      continue
  return None


def stalk_bit(frames) -> bool | None:
  """HIGH_BEAM_HOLD from the car's stalk message in one `can` packet (it flips with each push forward), or None if the
  message isn't in this packet."""
  for f in frames:
    if f.address == STALK_STATUS and f.src < 128 and len(f.dat) > PUSH_BYTE:
      return bool(f.dat[PUSH_BYTE] & PUSH_MASK)
  return None


def wake_conf(scored: list[tuple[str, float]], wake: tuple[str, ...]) -> float:
  """How sure the recognizer was of the trigger words: the lowest confidence among them where they first come
  together (1.0 if they aren't there, or nothing was scored)."""
  low = [w.lower() for w, _ in scored]
  n = len(wake)
  for i in range(len(low) - n + 1):
    got = tuple(low[i:i + n])
    if got == wake or (wake[0] == "hey" and got == ("okay",) + wake[1:]):
      return min(c for _, c in scored[i:i + n])
  return 1.0


def pick_wake(typed: str | None, known: set[str] | None) -> tuple[tuple[str, ...], bool]:
  """The trigger words to listen for, and whether they're the ones typed in Settings: "hey comma" when nothing usable
  was typed, or when a typed word isn't in the model's dictionary (it could never be heard)."""
  wanted = wake_words(typed)
  if wanted is None:
    return DEFAULT_WAKE, not (typed or "").strip()
  if known is not None and any(w not in known for w in wanted):
    return DEFAULT_WAKE, False
  return wanted, True


METER_DB = 60.0  # the meter's range: -60 dBFS (empty) to 0 dBFS (full)


def mic_meter(rms: float) -> float:
  """int16 RMS -> 0-1 on the screen's meter (dBFS, -60..0). Normal talking after the boost lands around half."""
  import math
  if rms <= 0:
    return 0.0
  return max(0.0, min(1.0, (20 * math.log10(rms / 32768.0) + METER_DB) / METER_DB))


def boost(pcm: bytes, gain: float) -> bytes:
  """The mic's audio (int16) turned up `gain` times for the recognizer, so "Hey comma" is heard at a normal voice.
  Quiet sound is raised as is; loud sound is rounded off near full scale (tanh) instead of clipping harshly."""
  import numpy as np
  if gain <= 1.0 or not pcm:
    return pcm
  x = np.frombuffer(pcm, '<i2').astype(np.float64) / 32768.0
  return (np.tanh(x * gain) * 32767.0).astype('<i2').tobytes()


def _own_cruise(params) -> bool | None:
  """openpilot's own cruise (pcmCruise off), from the car's params; None until they're there."""
  try:
    from opendbc.car.structs import car
    import openpilot.cereal.messaging as messaging
    raw = params.get("CarParamsPersistent")
    return None if raw is None else not messaging.log_from_bytes(raw, car.CarParams).pcmCruise
  except Exception:
    return None


def _write_state(s: dict) -> None:
  try:
    tmp = STATE_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(s))
    tmp.replace(STATE_FILE)
  except OSError:
    pass


def move_old_root(old: Path = OLD_ROOT, new: Path = MODEL_ROOT) -> bool:
  """Once, after the rename: the speech model, the voice clips and the memos move from /data/stella to /data/voice, so
  nothing has to be set up again. True if it moved them."""
  try:
    if old.is_dir() and not new.exists():
      old.rename(new)
      return True
  except OSError:
    pass
  return False


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.ui.narration_text import VOICES, clip_name

  move_old_root()  # first, before anything opens a folder there
  params = Params()
  narration = Path(__file__).resolve().parents[1] / 'assets' / 'sounds' / 'narration'

  last_chime = [-1e9]

  def say(parts: list[str]) -> None:
    if not params.get_bool("DriveNarrationVoice"):
      return
    vid = int(params.get("DriveNarrationVoiceId", return_default=True) or 0)
    voice = VOICES[vid][0] if 0 <= vid < len(VOICES) else VOICES[1][0]
    def there(x: str) -> bool:
      if x == CHIME:
        return True
      if x.startswith(MEMO):
        return (assistant.memo.dir / x[len(MEMO):]).exists()
      return (narration / voice / f"{clip_name(x)}.wav").exists()
    if not all(there(x) for x in parts):
      # a line without its clips yet (make_clips.py not run): the chime and any numbers (the caption says the rest)
      parts = [CHIME] + [x for x in parts if (x.isdigit() or x == "point") and (narration / voice / f"{clip_name(x)}.wav").exists()]
    now = time.monotonic()
    if parts and parts[0] == CHIME:  # never two chimes back to back, whoever asks: one "hey comma", one chime
      if now - last_chime[0] < CHIME_GAP_S:
        parts = parts[1:]
      else:
        last_chime[0] = now
    if not parts:
      return
    cloudlog.event("voice: say", parts=parts)
    params.put("DriveNarrationSay", {"id": f"voice-{time.monotonic_ns()}", "time": time.monotonic(), "voice": voice,
                                     "volume": int(params.get("DriveNarrationVolume", return_default=True) or 80),
                                     "parts": parts})
    try:
      msg = messaging.new_message(None, valid=True)
      msg.customReservedRawData0 = json.dumps({'v': 1, 'say': {'voice': voice, 'parts': list(parts)}}).encode()
      pm.send('customReservedRawData0', msg)
    except Exception:
      pass

  pm = messaging.PubMaster(['customReservedRawData0'])
  sm = messaging.SubMaster(['rawAudioData', 'carState', 'vehicleParameters', 'selfdriveState', 'selfdriveStateSP',
                            'deviceState', 'chestnutState', 'peripheralState', 'can'], poll='rawAudioData')
  stalk = None  # HIGH_BEAM_HOLD last seen: a change is a push of the stalk forward
  own_cruise = None  # openpilot's own cruise (not the car's stock one): the set speed works only with it
  assistant = Voice(params, say=say)
  trainer, matcher = WakeTrainer(), WakeMatcher()  # your own trigger words: recording them, then hearing them
  clean_old()
  rec, model, model_dir, enabled, checked, written, mic = None, None, None, False, -1e9, -1e9, ""
  while True:
    sm.update(100)
    t = time.monotonic()
    if sm.updated['can'] and (bit := stalk_bit(sm['can'])) is not None:
      if stalk is not None and bit != stalk and enabled and rec is not None and not trainer.active:
        assistant.wake_heard(t)  # pushed the stalk: like "hey comma", the chime and she listens for the command
        cloudlog.event("voice: called by the stalk")
      stalk = bit
    if t - checked > 2.0:
      checked = t
      enabled = params.get_bool(SETTING)
      assistant.boost = assistant._boost_param()  # changed in Settings or over SSH: picked up here
      wake, wake_ok = pick_wake(params.get(WAKE_PARAM), known_words(model_dir) if model_dir is not None else None)
      if wake != assistant.wake:  # new trigger words from Settings: the recognizer is remade with them
        assistant.wake, rec = wake, None
        cloudlog.event("voice: trigger words", words=" ".join(wake))
      assistant.wake_ok = wake_ok
      if enabled and rec is None:
        try:
          from vosk import KaldiRecognizer, Model, SetLogLevel
          SetLogLevel(-1)
          model_dir = model_dir or _find_model()
          if model_dir is not None:
            missing = missing_words(model_dir)
            if missing:
              cloudlog.warning(f"voice: words the model doesn't know (ignored): {' '.join(missing)}")
            model = model or Model(str(model_dir))  # loaded once; only the recognizer is remade for new trigger words
            rec = KaldiRecognizer(model, 16000, json.dumps(sorted(set(VOCABULARY) | set(assistant.wake)) + ["[unk]"]))
            rec.SetWords(True)
            cloudlog.event("voice: listening", model=model_dir.name, wake=" ".join(assistant.wake))
        except Exception as e:
          if model_dir is None or rec is None:
            cloudlog.warning(f"voice: not set up: {e}")
          rec = None
      training = enabled and params.get_bool(TRAIN_PARAM)
      if training and not trainer.active and trainer.phase != "done":
        trainer.start(assistant.wake, t)
        assistant.say([CHIME])
        cloudlog.event("voice: recording trigger words", words=" ".join(assistant.wake))
      elif not training and trainer.active:  # turned off part way: the set from before stays
        trainer.stop()
      elif not training and trainer.phase == "done" and t > trainer.until:
        trainer.phase = "idle"
      matcher.load()
      if not enabled or mic != 'usb':  # off, or the USB-C mic pulled out: no recording either
        assistant.cabin.stop()
        assistant.rec_since = None
    if own_cruise is None and t - checked < 0.2:  # once, when the car's known
      own_cruise = _own_cruise(params)
    cs = sm['carState']
    engaged = (not sm.valid['selfdriveState'] or sm['selfdriveState'].enabled or  # unknown counts as engaged
               (sm.valid['selfdriveStateSP'] and sm['selfdriveStateSP'].mads.enabled))
    chestnut = sm['chestnutState'] if sm.alive['chestnutState'] and sm.valid['chestnutState'] else None
    ds = sm['deviceState'] if sm.alive['deviceState'] else None
    assistant.tick(t, {"v_ego": cs.vEgo, "steering_pressed": bool(cs.steeringPressed), "engaged": bool(engaged),
                    "learned_ratio": float(sm['vehicleParameters'].steerRatio) if sm.valid['vehicleParameters'] else 0.0,
                    "long_engaged": bool(sm.valid['selfdriveState'] and sm['selfdriveState'].enabled),
                    "experimental": (bool(sm['selfdriveState'].experimentalMode)
                                     if sm.alive['selfdriveState'] and sm.valid['selfdriveState'] else None),
                    "own_cruise": own_cruise, "v_cruise": float(getattr(cs, 'vCruiseCluster', 0.0) or 0.0),
                    "door_open": bool(getattr(cs, 'doorOpen', False)),
                    "seatbelt_unlatched": bool(getattr(cs, 'seatbeltUnlatched', False)),
                    "voltage": sm['peripheralState'].voltage / 1000.0 if sm.alive['peripheralState'] else 0.0,
                    "comma_temp": float(ds.maxTempC) if ds is not None and ds.maxTempC > 0 else None,
                    "chestnut_temp": float(chestnut.tempC) if chestnut is not None and chestnut.tempC > 0 else None,
                    "chestnut_info": (f"{chestnut.powerDrawW:.0f} W · GPU {chestnut.gpuUsagePercent}% · fan {chestnut.fanSpeedRpm} rpm"
                                      if chestnut is not None else "")})
    try:
      mic = Path('/dev/shm/micd_source').read_text().strip() if t - written > 0.2 else mic
    except OSError:
      mic = ""
    if enabled and mic == 'usb' and sm.updated['rawAudioData']:  # The assistant is the external mic: never the built-in one
      pcm = bytes(sm['rawAudioData'].data)
      assistant.cabin.add(sm.logMonoTime['rawAudioData'], pcm)
      assistant.audio(pcm, t)
      heard = assistant.hearing(pcm)  # turned up for the recognizer only (the meter on screen shows this)
      if trainer.active:  # recording your trigger words: nothing you say is a command meanwhile
        ev = trainer.feed(heard, t)
        if ev in ("take", "redo", "again"):
          assistant.say([CHIME])
        elif ev == "done":
          params.put_bool(TRAIN_PARAM, False)
          assistant._reply("Trigger words saved", None, t)
          cloudlog.event("voice: trigger words recorded", takes=len(list(matcher.dir.glob('take_*.wav'))))
        if rec is not None:
          rec.Reset()
        heard = b""
      elif matcher.usable(assistant.wake) and not assistant.memo.recording and t > assistant.listen_until:
        if matcher.feed(heard):  # your own takes: the chime as soon as you pause, before the recognizer's done
          assistant.wake_heard(t)  # the recognizer goes on hearing: "hey comma, <pause> experimental mode on" is one try
          cloudlog.event("voice: heard (own takes)")
      else:
        matcher.seg.reset()  # not comparing now: nothing half-heard is kept for later
      if heard and rec is not None and rec.AcceptWaveform(heard):
        res = json.loads(rec.Result())
        scored = res.get('result') or []
        wc = wake_conf([(w.get('word', '') or '', w.get('conf', 1.0)) for w in scored], assistant.wake)
        if scored:  # the words it's sure enough of (noise squeezed into her words dropped); the trigger words kept
          res['result'] = [w for w in scored if w.get('word') != '[unk]' and
                           (w.get('conf', 1.0) >= JUNK_CONF or (w.get('word') or '').lower() in assistant.wake)]
          words = [w.get('word', '') for w in res['result']]
        else:  # no per-word scores: the text as it is
          words = res.get('text', '').split()
        conf = min([w.get('conf', 1.0) for w in res.get('result', []) if any(c.isalpha() for c in w.get('word', ''))]
                   or [1.0])
        if words and words != ['[unk]']:
          cmd = assistant.hear(words, t, conf, wc)
          cloudlog.event("voice: heard", words=" ".join(words), command=cmd.name if cmd else None)
    if t - written > 0.2:
      written = t
      _write_state(assistant.state(t, {"on": enabled, "ready": rec is not None, "mic": mic,
                                       "wake": " ".join(assistant.wake), "wake_ok": assistant.wake_ok,
                                       "train": trainer.state(t), "own_wake": matcher.usable(assistant.wake)}))


if __name__ == "__main__":
  import sys
  if len(sys.argv) > 1 and sys.argv[1] == "check":  # after setup: is the model there, does it know the assistant's words?
    m = _find_model()
    print(f"model: {m}" if m else f"no model in {MODEL_ROOT}")
    if m:
      miss = missing_words(m)
      print("all of the assistant's words are known" if not miss else f"not in the model's vocabulary: {' '.join(miss)}")
    try:
      import vosk  # noqa: F401
      print("vosk: installed")
    except ImportError:
      print("vosk: not installed (pip install vosk)")
  else:
    main()
