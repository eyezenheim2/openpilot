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
import time
from pathlib import Path

from openpilot.selfdrive.voice.cabin import CabinRecorder, clean_old
from openpilot.selfdrive.voice.memo import MemoRecorder
from openpilot.selfdrive.voice.memo_upload import MemoUploader
from openpilot.selfdrive.voice.intents import DEFAULT_WAKE, VOCABULARY, WAKE_PARAM, Command, after_wake, parse, wake_words, yes_no

STATE_FILE = Path('/dev/shm/voice.json')
MODEL_ROOT = Path('/data/voice')
OLD_ROOT = Path('/data/stella')  # where it all was before the rename: moved over once (move_old_root)
WARNED_FILE = MODEL_ROOT / 'warned_recording'
SETTING = "VoiceEnabled"

LISTEN_S = 4.0  # s she listens after her name alone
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
CALIB_DELAY_S = 3.0  # s between her answer and the reset (the reset restarts openpilot's driving processes, her too)
CALIB_PARAMS = ("CalibrationParams", "LiveTorqueParameters", "LiveParametersV2", "LiveDelay")  # as Settings -> Device
CHIME = "[chime]"
WARNING = "California and some other states require everyone in the car to agree to be recorded. Tell your passengers."
REFERENCE_CFG = Path('/data/stop_ref/reference.json')

TOGGLES = {  # command -> (param, value, caption)
  "stop_line_on": ("StopLineAssist", True, "Stop line assist on"), "stop_line_off": ("StopLineAssist", False, "Stop line assist off"),
  "rolling_on": ("CaliforniaStop", True, "Rolling stops"), "rolling_off": ("CaliforniaStop", False, "Full stops at signs"),
  "green_alert_on": ("GreenLightAlert", True, "Green light alerts on"),
  "green_alert_off": ("GreenLightAlert", False, "Green light alerts off"),
  "lead_alert_on": ("LeadDepartAlert", True, "Lead car alerts on"), "lead_alert_off": ("LeadDepartAlert", False, "Lead car alerts off"),
  "battery_show": ("ShowBatteryBadge", True, "Battery shown"), "battery_hide": ("ShowBatteryBadge", False, "Battery hidden"),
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
  """"16.1" -> the narrator's "16", "point", "1"."""
  whole, dec = f"{r:.1f}".split(".")
  return [whole, "point", dec] if dec != "0" else [whole]


def offset_text(v: float) -> str:
  cm = int(round(abs(v) * 100))
  if cm == 0:
    return "Zero"
  return f"{cm} centimeter{'s' if cm != 1 else ''} {'left' if v > 0 else 'right'}"


def _range_parts(values: list[float]) -> list[str]:
  return ["From"] + ratio_parts(values[0]) + ["to"] + ratio_parts(values[-1])


def offset_parts(v: float) -> list[str]:
  """The narrator's clips for an offset: "3", "centimeters left." (or "Zero.")."""
  cm = int(round(abs(v) * 100))
  if cm == 0:
    return ["Zero."]
  return [str(cm), f"centimeter{'s' if cm != 1 else ''} {'left' if v > 0 else 'right'}."]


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
  "Battery shown.", "Battery hidden.", "Matching Fairy Tale.", "Own stops.",
  "Sorry, say that again?", "Okay, no change.", "One at a time.", "Hands on the wheel.",
  "No change. Hands on the wheel first.", "Camera offset,", "centimeter left.", "centimeters left.",
  "centimeter right.", "centimeters right.", "Zero.",
  "Steer ratio", "fixed.", "learned.", "Learned steer ratio.", "The steer ratio isn't learned yet.",
  "Can't change the steer ratio while driving. Stop first.", "Did you say", "Say yes or no.",
  "From", "to", "isn't in range.",
  "Timer set for", "second.", "seconds.", "minute.", "minutes.", "Timer cancelled.", "No timer running.",
  "Timer done.", "second left.", "seconds left.", "minute left.", "minutes left.", "That's longer than I can time.",
  "Memo saved.", "Nothing to save.", "No memos yet.", "Memo deleted.", "Already recording a memo.", "Memo cancelled.",
  "Reset calibration? Say yes or no.", "Calibration reset. It relearns as you drive.",
  "Disengage to reset calibration.", "Stop first to reset calibration.",
  "Sending your memo to Google Drive.", "Sending your memos to Google Drive.", "Memo sent to Google Drive.",
  "Memos sent to Google Drive.", "Couldn't send it. Check the internet.", "Google Drive isn't set up.",
  "Already sending.", "All your memos are already sent.",
]
MEMO = "memo:"  # a narrator part "memo:<file>" plays that memo from /data/voice/memos (soundd, audio_routing)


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
               uploader: MemoUploader | None = None):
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
    self.last_offset_t = -1e9
    self.rec_since: float | None = None
    self.timer_end: float | None = None  # the timer, on the monotonic clock
    self.memo = memo or MemoRecorder()
    self.uploader = uploader or MemoUploader()
    self.wake: tuple[str, ...] = DEFAULT_WAKE  # the trigger words (VoiceWakeWords, checked against the model in main)
    self.wake_ok = True  # False: the ones typed in Settings aren't in the model's dictionary, so "hey comma" is used
    self.car = {"v_ego": 0.0, "steering_pressed": False, "learned_ratio": 0.0, "engaged": True}
    self.calib_reset_at: float | None = None  # the reset, a moment after she says so

  # ---------------------------------------------------------------- hearing
  def hear(self, words: list[str], t: float, min_conf: float = 1.0) -> Command | None:
    """A finished utterance. Returns the command done (or asked about), if any."""
    if self.confirm is not None and t <= self.confirm[1]:
      ans = yes_no(words)
      if ans is not None:
        cmd, self.confirm = self.confirm[0], None
        if ans:
          return self.do(Command(cmd.name, cmd.value), t)
        self._reply("Okay, no change", None, t)
        return None
    rest = after_wake(words, self.wake)
    if rest is None:
      if t > self.listen_until:
        return None  # not called: nothing
      rest = words
    if not rest:
      self.listen_until = t + LISTEN_S  # her name alone: listening for a few seconds
      self.say([CHIME])
      return None
    self.listen_until = -1e9
    cmd = parse(rest)
    if cmd is None:
      self._reply("Sorry, say that again?", None, t)
      return None
    if cmd.value is not None and min_conf < UNSURE_CONF:
      self.confirm = (cmd, t + CONFIRM_S)
      self._reply(f"Did you say {cmd.value:.1f}? Say yes or no", ["Did you say"] + ratio_parts(cmd.value) + ["Say yes or no."], t)
      return cmd
    return self.do(cmd, t)

  # ---------------------------------------------------------------- doing
  def do(self, cmd: Command, t: float) -> Command:
    n = cmd.name
    p = self.params
    if n in TOGGLES:
      key, value, text = TOGGLES[n]
      p.put_bool(key, value)
      self._reply(text, None, t)
      if n == "mic_on":
        self._warn_once(t)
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
    elif n == "experimental_on":
      p.put_bool("ExperimentalMode", True)
      self._reply("Experimental mode on", ["Experimental mode on."], t)
    elif n == "experimental_off":
      p.put_bool("ExperimentalMode", False)
      self._reply("Chill mode", ["Chill mode."], t)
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
      self._show(f"Camera offset: {offset_text(v)}", True, t)
    elif n.startswith("ratio_"):
      self._ratio(cmd, t)
    elif n.startswith("timer_"):
      self._timer(cmd, t)
    elif n.startswith("memo_"):
      self._memo(cmd, t)
    elif n.startswith("calib_"):
      self._calibration(cmd, t)
    return cmd

  # ---------------------------------------------------------------- reset calibration (as Settings -> Device)
  def _calib_refusal(self) -> str | None:
    """Why the calibration can't be reset now, or None: disengaged (as the Settings button) and stopped (it restarts
    openpilot's driving processes)."""
    if self.car.get("engaged", True):
      return "Disengage to reset calibration"
    if abs(float(self.car.get("v_ego", 0.0))) > STANDSTILL_V:
      return "Stop first to reset calibration"
    return None

  def _calibration(self, cmd: Command, t: float) -> None:
    why = self._calib_refusal()
    if why is not None:
      self.confirm = None
      self._reply(why, None, t)
      self._show(why, False, t)
      return
    if cmd.name == "calib_reset":  # asked first, always: "yes" resets, "no" or silence doesn't
      self.confirm = (Command("calib_reset_yes"), t + CONFIRM_S)
      self._reply("Reset calibration? Say yes or no", None, t)
      return
    self._reply("Calibration reset. It relearns as you drive", None, t)
    self._show("Calibration reset", True, t)
    self.calib_reset_at = t + CALIB_DELAY_S

  def _do_calib_reset(self) -> None:
    for k in CALIB_PARAMS:
      self.params.remove(k)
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
    side = "left" if direction > 0 else "right"
    self.prompt = {"text": f"Hold the wheel to move {side} 1 cm", "deadline": t + HOLD_S, "state": "wait",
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
        self._show(f"Steer ratio {cur:.1f} ({'fixed' if enabled else 'learned'})", True, t)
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
      self._show(f"Steer ratio {learned:.1f} (learned)" if learned > 0 else "Learned steer ratio", True, t)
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
        self._show(f"Steer ratio {cur or base:.1f}: as far as it goes", False, t)
        return
    if not enabled:
      p.put("FixedSteerRatioBase", float(base))
      p.put_bool("FixedSteerRatioEnabled", True)
    p.put("FixedSteerRatio", float(target))
    self._reply(f"Steer ratio {target:.1f}", ["Steer ratio"] + ratio_parts(target), t)
    self._show(f"Steer ratio {target:.1f}", True, t)

  # ---------------------------------------------------------------- every frame
  def tick(self, t: float, car: dict) -> None:
    self.car = car
    done = self.uploader.poll()
    if done is not None:
      ok, tried = done
      if ok == tried:
        self._reply("Memos sent to Google Drive" if tried > 1 else "Memo sent to Google Drive", None, t)
      else:
        self._reply("Couldn't send it. Check the internet", None, t)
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
        pr.update(state="done", text=f"Moved: {offset_text(v)}", until=t + CAPTION_S)
        self._reply(offset_text(v), offset_parts(v), t)
      elif t > pr["deadline"]:
        pr.update(state="none", text="No change", until=t + CAPTION_S)
        self._reply("No change. Hands on the wheel first", None, t)
    elif t > pr["until"]:
      self.prompt = None

  def state(self, t: float, extra: dict | None = None) -> dict:
    s = {"t": t, "listening": t <= self.listen_until, "caption": self.caption[0] if t <= self.caption[1] else "",
         "warn": self.warn[0] if t <= self.warn[1] else "", "rec": self.rec_since is not None and self.cabin.on,
         "rec_since": self.rec_since, "prompt": None,
         "timer": clock(self.timer_end - t) if self.timer_end is not None else "",
         "memo": clock(self.memo.elapsed(t)) if self.memo.recording else ""}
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


def pick_wake(typed: str | None, known: set[str] | None) -> tuple[tuple[str, ...], bool]:
  """The trigger words to listen for, and whether they're the ones typed in Settings: "hey comma" when nothing usable
  was typed, or when a typed word isn't in the model's dictionary (it could never be heard)."""
  wanted = wake_words(typed)
  if wanted is None:
    return DEFAULT_WAKE, not (typed or "").strip()
  if known is not None and any(w not in known for w in wanted):
    return DEFAULT_WAKE, False
  return wanted, True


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
  sm = messaging.SubMaster(['rawAudioData', 'carState', 'vehicleParameters', 'selfdriveState', 'selfdriveStateSP'],
                           poll='rawAudioData')
  assistant = Voice(params, say=say)
  clean_old()
  rec, model, model_dir, enabled, checked, written, mic = None, None, None, False, -1e9, -1e9, ""
  while True:
    sm.update(100)
    t = time.monotonic()
    if t - checked > 2.0:
      checked = t
      enabled = params.get_bool(SETTING)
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
      if not enabled or mic != 'usb':  # off, or the USB-C mic pulled out: no recording either
        assistant.cabin.stop()
        assistant.rec_since = None
    cs = sm['carState']
    engaged = (not sm.valid['selfdriveState'] or sm['selfdriveState'].enabled or  # unknown counts as engaged
               (sm.valid['selfdriveStateSP'] and sm['selfdriveStateSP'].mads.enabled))
    assistant.tick(t, {"v_ego": cs.vEgo, "steering_pressed": bool(cs.steeringPressed), "engaged": bool(engaged),
                    "learned_ratio": float(sm['vehicleParameters'].steerRatio) if sm.valid['vehicleParameters'] else 0.0})
    try:
      mic = Path('/dev/shm/micd_source').read_text().strip() if t - written > 0.2 else mic
    except OSError:
      mic = ""
    if enabled and mic == 'usb' and sm.updated['rawAudioData']:  # The assistant is the external mic: never the built-in one
      pcm = bytes(sm['rawAudioData'].data)
      assistant.cabin.add(sm.logMonoTime['rawAudioData'], pcm)
      assistant.audio(pcm, t)
      if rec is not None and rec.AcceptWaveform(pcm):
        res = json.loads(rec.Result())
        words = [w.get('word', '') for w in res.get('result', [])] or res.get('text', '').split()
        conf = min([w.get('conf', 1.0) for w in res.get('result', []) if any(c.isalpha() for c in w.get('word', ''))]
                   or [1.0])
        if words and words != ['[unk]']:
          cmd = assistant.hear(words, t, conf)
          cloudlog.event("voice: heard", words=" ".join(words), command=cmd.name if cmd else None)
    if t - written > 0.2:
      written = t
      _write_state(assistant.state(t, {"on": enabled, "ready": rec is not None, "mic": mic,
                                       "wake": " ".join(assistant.wake), "wake_ok": assistant.wake_ok}))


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
