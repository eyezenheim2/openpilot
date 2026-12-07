#!/usr/bin/env python3
"""The mic: sound level for openpilot, and the raw audio (16 kHz) for the logs and the assistant.

The assistant is the external mic: with the Hey comma toggle on and the USB-C mic plugged in, micd uses it; otherwise the comma's
built-in mic only if its own setting (BuiltinMic) is on, which it isn't by default; otherwise no mic at all. Toggles
and plugging in or out switch over within a few seconds. Which one is in use: /dev/shm/micd_source ("usb" / "int" /
"off", or "usb-wait": wanted but busy, so the dashcam's arecord lets go of it). A USB mic runs at its own rate (44.1 / 48 kHz) and is brought to 16 kHz here.
"""
import os
import re
import subprocess
import time
import numpy as np
from functools import cache
from pathlib import Path
import threading

from openpilot.cereal import messaging
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog

RATE = 10
FFT_SAMPLES = 1600 # 100ms
REFERENCE_SPL = 2e-5  # newtons/m^2
SAMPLE_RATE = 16000
SAMPLE_BUFFER = 800  # 50ms
USB_MIC_RE = re.compile(r'type-c|usb', re.I)  # the USB-C mic's name ("Type-C Microphone: USB Audio (hw:1,0)")
SOURCE_FILE = Path('/dev/shm/micd_source')
CARDS = Path('/proc/asound/cards')
CHECK_S = 3.0  # s between looks for the USB mic coming or going
USB_RETRY_S = 10.0  # s before trying a busy USB mic again
VOICE_PARAM = "VoiceEnabled"  # The assistant on: the USB-C (external) mic, when it's plugged in
BUILTIN_PARAM = "BuiltinMic"  # the comma's built-in mic: off by default


CARD_RE = re.compile(r'^\s*(\d+)\s+\[[^\]]*\]:\s*(.*)$', re.M)


def usb_card_present(cards: str, has_capture=None) -> bool:
  """A USB audio card in /proc/asound/cards that can record (no need to restart the audio library to look).
  A USB speaker is a USB card too, with playback only: it doesn't count, or micd waits forever for a mic that
  isn't there ("comma: mic busy")."""
  has_capture = has_capture or _card_has_capture
  return any(USB_MIC_RE.search(name) and has_capture(int(n)) for n, name in CARD_RE.findall(cards))


DEV_SND = Path('/dev/snd')


def fix_usb_mic_access(cards: str, dev_snd: Path = DEV_SND, has_capture=None, run=subprocess.run) -> list[str]:
  """Give the audio group read/write on the USB mics' device files when this user can't open them.
  On AGNOS 20.6 a USB card's /dev/snd files aren't open to the audio group, so PortAudio doesn't list the mic at all
  ("no USB mic", "comma: mic busy"). soundd does the same for the USB speaker's playback files only.
  Returns the files it changed."""
  has_capture = has_capture or _card_has_capture
  stuck = []
  for n, name in CARD_RE.findall(cards):
    if USB_MIC_RE.search(name) and has_capture(int(n)):
      for f in sorted(dev_snd.glob(f"controlC{n}")) + sorted(dev_snd.glob(f"pcmC{n}D*c")):
        if not os.access(f, os.R_OK | os.W_OK):
          stuck.append(str(f))
  if stuck:
    run(["sudo", "-n", "chgrp", "audio", *stuck], check=False, timeout=5)
    run(["sudo", "-n", "chmod", "g+rw", *stuck], check=False, timeout=5)
  return stuck


MIXER_CTL_RE = re.compile(r"Simple mixer control '([^']+)',(\d+)")
SKIP_CTL_RE = re.compile(r'auto gain|agc|playback|speaker|headphone|pcm', re.I)


def usb_mic_cards(cards: str, has_capture=None) -> list[int]:
  """Card numbers of the USB mics (USB cards that can record)."""
  has_capture = has_capture or _card_has_capture
  return [int(n) for n, name in CARD_RE.findall(cards) if USB_MIC_RE.search(name) and has_capture(int(n))]


def max_usb_mic_level(cards: str, has_capture=None, run=subprocess.run) -> list[str]:
  """The USB mic's own recording level all the way up (most start at half or less, so "Hey comma" had to be said
  loudly): every capture control of the card to 100%, capture on. Best effort; returns the controls set."""
  done = []
  for card in usb_mic_cards(cards, has_capture):
    try:
      out = run(["amixer", "-c", str(card), "scontrols"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
      continue
    for name, idx in MIXER_CTL_RE.findall(out or ""):
      if SKIP_CTL_RE.search(name):
        continue
      ctl = f"{name},{idx}"
      try:
        r = run(["amixer", "-q", "-c", str(card), "sset", ctl, "100%", "cap"], capture_output=True, text=True, timeout=5)
      except Exception:
        continue
      if r.returncode == 0:
        done.append(f"card{card}:{ctl}")
  return done


def _card_has_capture(card: int) -> bool:
  """The card has a capture device (/proc/asound/cardN/pcm*c)."""
  try:
    return any((CARDS.parent / f'card{card}').glob('pcm*c'))
  except OSError:
    return False


def pick_input(devices) -> tuple[int | None, float]:
  """(device index, its sample rate) of the USB-C mic if one is there, else (None: the default, SAMPLE_RATE)."""
  for i, d in enumerate(devices):
    name = str(d.get('name', ''))
    if d.get('max_input_channels', 0) > 0 and USB_MIC_RE.search(name) and name not in ('default', 'sysdefault'):
      return i, float(d.get('default_samplerate') or 44100.0)
  return None, float(SAMPLE_RATE)


def wanted_source(assistant_on: bool, builtin_on: bool, usb_present: bool, home_recording: bool = False,
                  webcam: bool = False) -> str | None:
  """Which mic micd uses: the assistant is the external (USB-C) mic, so with her on and it plugged in, that one; else the
  built-in one only if its setting is on (off by default); else none (nothing listens, no sound level for soundd:
  alerts stay at their volume floor)."""
  if assistant_on and usb_present:
    return 'usb'
  if home_recording:  # recording at home (selfie, or smart camera with sentry): the external mic first, else the built-in one
    return 'usb' if usb_present else 'int'
  if webcam:  # the wifi webcam's mic (webcam.py, /mic.wav): the comma's built-in mic
    return 'int'
  if builtin_on:
    return 'int'
  return None


def to_16k(x: np.ndarray, rate: float) -> np.ndarray:
  """One block at `rate` -> SAMPLE_RATE: a light average against aliasing, then linear interpolation."""
  if abs(rate - SAMPLE_RATE) < 1:
    return x
  k = max(1, int(round(rate / SAMPLE_RATE)))
  if k > 1:
    x = np.convolve(x, np.ones(k) / k, mode='same')
  n = int(round(len(x) * SAMPLE_RATE / rate))
  return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)


def patch_sounddevice(sd):
  # TODO: remove once sounddevice uses np.reshape internally.
  def sounddevice_array(buffer, channels, dtype):
    return np.frombuffer(buffer, dtype=dtype).reshape(-1, channels)

  sd._array = sounddevice_array


@cache
def get_a_weighting_filter():
  # Calculate the A-weighting filter
  # https://en.wikipedia.org/wiki/A-weighting
  freqs = np.fft.fftfreq(FFT_SAMPLES, d=1 / SAMPLE_RATE)
  A = 12194 ** 2 * freqs ** 4 / ((freqs ** 2 + 20.6 ** 2) * (freqs ** 2 + 12194 ** 2) * np.sqrt((freqs ** 2 + 107.7 ** 2) * (freqs ** 2 + 737.9 ** 2)))
  return A / np.max(A)


def calculate_spl(measurements):
  # https://www.engineeringtoolbox.com/sound-pressure-d_711.html
  sound_pressure = np.sqrt(np.mean(measurements ** 2))  # RMS of amplitudes
  if sound_pressure > 0:
    sound_pressure_level = 20 * np.log10(sound_pressure / REFERENCE_SPL)  # dB
  else:
    sound_pressure_level = 0
  return sound_pressure, sound_pressure_level


def apply_a_weighting(measurements: np.ndarray) -> np.ndarray:
  # Generate a Hanning window of the same length as the audio measurements
  measurements_windowed = measurements * np.hanning(len(measurements))

  # Apply the A-weighting filter to the signal
  return np.abs(np.fft.ifft(np.fft.fft(measurements_windowed) * get_a_weighting_filter()))


class Mic:
  def __init__(self):
    self.rk = Ratekeeper(RATE)
    self.pm = messaging.PubMaster(['soundPressure', 'rawAudioData'])

    self.measurements = np.empty(0)

    self.sound_pressure = 0
    self.sound_pressure_weighted = 0
    self.sound_pressure_level_weighted = 0

    self.lock = threading.Lock()
    self.rate = float(SAMPLE_RATE)

  def update(self):
    with self.lock:
      sound_pressure = self.sound_pressure
      sound_pressure_weighted = self.sound_pressure_weighted
      sound_pressure_level_weighted = self.sound_pressure_level_weighted

    msg = messaging.new_message('soundPressure', valid=True)
    msg.soundPressure.soundPressure = float(sound_pressure)
    msg.soundPressure.soundPressureWeighted = float(sound_pressure_weighted)
    msg.soundPressure.soundPressureWeightedDb = float(sound_pressure_level_weighted)

    self.pm.send('soundPressure', msg)
    self.rk.keep_time()

  def callback(self, indata, frames, time, status):
    """
    Using amplitude measurements, calculate an uncalibrated sound pressure and sound pressure level.
    Then apply A-weighting to the raw amplitudes and run the same calculations again.

    Logged A-weighted equivalents are rough approximations of the human-perceived loudness.
    """
    samples = to_16k(indata[:, 0].astype(np.float64), self.rate)
    msg = messaging.new_message('rawAudioData', valid=True)
    audio_data_int_16 = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
    msg.rawAudioData.data = audio_data_int_16.tobytes()
    msg.rawAudioData.sampleRate = SAMPLE_RATE
    self.pm.send('rawAudioData', msg)

    with self.lock:
      self.measurements = np.concatenate((self.measurements, samples))

      while self.measurements.size >= FFT_SAMPLES:
        measurements = self.measurements[:FFT_SAMPLES]

        self.sound_pressure, _ = calculate_spl(measurements)
        measurements_weighted = apply_a_weighting(measurements)
        self.sound_pressure_weighted, self.sound_pressure_level_weighted = calculate_spl(measurements_weighted)

        self.measurements = self.measurements[FFT_SAMPLES:]

  def get_stream(self, sd, want: str):
    """A stream on the wanted mic: 'usb' the USB-C mic, 'int' the built-in one."""
    if want == 'usb':  # before PortAudio lists devices: a mic this user can't open isn't listed at all
      try:
        if fixed := fix_usb_mic_access(CARDS.read_text()):
          cloudlog.warning(f"micd: opened the USB mic's device files to the audio group: {fixed}")
      except Exception as e:
        cloudlog.warning(f"micd: couldn't fix the USB mic's permissions: {e}")
      try:
        cloudlog.info(f"micd: USB mic level at 100%: {max_usb_mic_level(CARDS.read_text())}")
      except Exception as e:
        cloudlog.warning(f"micd: couldn't set the USB mic's level: {e}")
    # reload sounddevice to reinitialize portaudio
    sd._terminate()
    sd._initialize()
    if want == 'usb':
      device, rate = pick_input(sd.query_devices())
      if device is None:
        raise OSError("no USB mic")
    else:
      device, rate = None, float(SAMPLE_RATE)
    self.rate = rate
    stream = sd.InputStream(device=device, channels=1, samplerate=rate, callback=self.callback,
                            blocksize=int(round(SAMPLE_BUFFER * rate / SAMPLE_RATE)))
    _write_source(want)
    return stream

  def micd_thread(self):
    # sounddevice must be imported after forking processes
    import sounddevice as sd
    patch_sounddevice(sd)
    from openpilot.common.params import Params
    params = Params()

    while True:
      want = wanted_source(params.get_bool(VOICE_PARAM), params.get_bool(BUILTIN_PARAM), _usb_present(), _home_recording(params),
                             _webcam(params))
      if want is None:  # neither mic is on: nothing listens
        _write_source('off')
        time.sleep(CHECK_S)
        continue
      try:
        stream = self.get_stream(sd, want)
      except Exception as e:  # the USB mic busy (the dashcam's arecord letting go of it) or gone: try again shortly
        cloudlog.warning(f"micd: {want} mic didn't open: {e}")
        # 'usb-wait' tells the dashcam micd wants the USB-C mic, so its arecord lets go of it (a capture device opens
        # only once: without this, an arecord started first, e.g. in sentry, kept the mic and the assistant never heard anything)
        _write_source('usb-wait' if want == 'usb' else 'off')
        time.sleep(USB_RETRY_S if want == 'usb' else CHECK_S)
        continue
      with stream:
        cloudlog.info(f"micd stream started ({want}): {stream.samplerate=} {stream.channels=} {stream.dtype=} {stream.device=}, {stream.blocksize=}")
        checked = time.monotonic()
        while True:
          self.update()
          if time.monotonic() - checked > CHECK_S:
            checked = time.monotonic()
            now_want = wanted_source(params.get_bool(VOICE_PARAM), params.get_bool(BUILTIN_PARAM), _usb_present(), _home_recording(params),
                             _webcam(params))
            if now_want != want:  # a toggle flipped, or the USB mic plugged in / pulled out: switch over
              cloudlog.event("micd: switching mic", to=now_want)
              break


def _webcam(params) -> bool:
  """The wifi webcam on at home: its mic stream uses the built-in mic."""
  return params.get_bool("HomeOnroadActive") and params.get_bool("WifiWebcam")


def _home_recording(params) -> bool:
  """Recording with sound at home: selfie's record button, or smart camera mode with sentry on."""
  return params.get_bool("HomeOnroadActive") and (params.get_bool("SelfieRecording") or params.get_bool("BlindspotCamSentry") or
                                                  params.get_bool("GoLive"))  # GoLive: the stream's sound (go_live.py)


def _usb_present() -> bool:
  try:
    return usb_card_present(CARDS.read_text())
  except OSError:
    return False


def _write_source(source: str) -> None:
  try:
    SOURCE_FILE.write_text(source)
  except OSError:
    pass


def main():
  mic = Mic()
  mic.micd_thread()


if __name__ == "__main__":
  main()
