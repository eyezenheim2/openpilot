import numpy as np

from openpilot.system import micd

from openpilot.system.micd import SAMPLE_RATE, fix_usb_mic_access, pick_input, to_16k, usb_card_present, wanted_source

DEVICES = [  # as the comma lists them, with the USB-C mic plugged in
  {'name': 'sdm845-tavil-snd-card: - (hw:0,0)', 'max_input_channels': 8, 'default_samplerate': 44100.0},
  {'name': 'Type-C Microphone: USB Audio (hw:1,0)', 'max_input_channels': 1, 'default_samplerate': 44100.0},
  {'name': 'sysdefault', 'max_input_channels': 128, 'default_samplerate': 44100.0},
  {'name': 'default', 'max_input_channels': 128, 'default_samplerate': 44100.0},
]


def test_the_usb_c_mic_comes_first_else_the_built_in_one():
  assert pick_input(DEVICES) == (1, 44100.0)
  assert pick_input([DEVICES[0], DEVICES[2], DEVICES[3]]) == (None, SAMPLE_RATE)


def test_usb_card_seen_in_proc_asound_cards():
  cards = " 0 [sdm845tavilsndc]: sdm845-tavil-snd-card\n 1 [Microphone     ]: USB-Audio - Type-C Microphone\n"
  rec = lambda card: card == 1  # noqa: E731
  assert usb_card_present(cards, rec) and not usb_card_present(" 0 [sdm845tavilsndc]: sdm845-tavil-snd-card\n", rec)


def test_a_usb_speaker_is_not_a_mic():
  """The USB speaker (playback only) on the hub made micd want a USB mic that wasn't there: "comma: mic busy"."""
  cards = " 0 [sdm845tavilsndc]: sdm845-tavil-snd-card\n 3 [Device         ]: USB-Audio - USB Audio Device\n"
  assert not usb_card_present(cards, lambda card: False)
  assert usb_card_present(cards, lambda card: card == 3)  # a USB speaker with its own mic does count


def test_44k_blocks_come_out_at_16k_with_the_tone_kept():
  t = np.arange(2205) / 44100.0
  out = to_16k(np.sin(2 * np.pi * 440 * t), 44100.0)
  assert len(out) == 800  # 50 ms either way
  ref = np.sin(2 * np.pi * 440 * np.arange(800) / SAMPLE_RATE)
  assert np.corrcoef(out[50:-50], ref[50:-50])[0, 1] > 0.99
  assert len(to_16k(np.zeros(800), SAMPLE_RATE)) == 800


def test_voice_is_the_external_mic_and_the_built_in_one_is_off_by_default():
  assert wanted_source(assistant_on=True, builtin_on=False, usb_present=True) == 'usb'
  assert wanted_source(assistant_on=True, builtin_on=False, usb_present=False) is None  # no USB mic: nothing listens
  assert wanted_source(assistant_on=False, builtin_on=False, usb_present=True) is None  # the assistant off: the USB mic left alone
  assert wanted_source(assistant_on=False, builtin_on=True, usb_present=True) == 'int'
  assert wanted_source(assistant_on=True, builtin_on=True, usb_present=False) == 'int'


def test_the_usb_mics_files_opened_to_the_audio_group(tmp_path, monkeypatch):
  """AGNOS leaves a USB card's /dev/snd files closed to us, so PortAudio didn't list the mic ("comma: mic busy")."""
  for f in ("controlC3", "pcmC3D0p", "controlC4", "pcmC4D0c"):
    (tmp_path / f).touch()
  monkeypatch.setattr(micd.os, "access", lambda f, mode: False)  # as AGNOS leaves them (root can open anything)
  cards = (" 0 [sdm845tavilsndc]: sdm845-tavil-snd-card\n 3 [Device         ]: USB-Audio - USB Composite Device\n"
           " 4 [Microphone     ]: USB-Audio - Type-C Microphone\n")
  ran = []
  stuck = fix_usb_mic_access(cards, tmp_path, has_capture=lambda card: card == 4, run=lambda cmd, **kw: ran.append(cmd))
  assert stuck == [str(tmp_path / "controlC4"), str(tmp_path / "pcmC4D0c")]  # the mic only, not the speaker
  assert ran[0][:4] == ["sudo", "-n", "chgrp", "audio"] and ran[1][:4] == ["sudo", "-n", "chmod", "g+rw"]


def test_the_usb_mic_level_all_the_way_up():
  from types import SimpleNamespace
  from openpilot.system.micd import max_usb_mic_level
  cards = " 0 [sdm845tavilsn ]: sdm845-tavil-s - sdm845-tavil-snd-card\n 1 [Microphone     ]: USB-Audio - Type-C Microphone\n"
  calls = []
  def run(cmd, **kw):
    calls.append(cmd)
    if cmd[-1] == "scontrols":
      return SimpleNamespace(stdout="Simple mixer control 'Mic',0\nSimple mixer control 'Auto Gain Control',0\n", returncode=0)
    return SimpleNamespace(stdout="", returncode=0)
  done = max_usb_mic_level(cards, has_capture=lambda n: n == 1, run=run)
  assert done == ["card1:Mic,0"]
  assert ["amixer", "-q", "-c", "1", "sset", "Mic,0", "100%", "cap"] in calls
  assert not any("Auto Gain Control,0" in c for c in calls)  # left as it is


def test_recording_at_home_takes_the_external_mic_first():
  from openpilot.system.micd import wanted_source
  assert wanted_source(False, False, True, home_recording=True) == 'usb'
  assert wanted_source(False, False, False, home_recording=True) == 'int'  # no USB-C mic: the built-in one
  assert wanted_source(False, False, False) is None  # not recording: as before


def test_the_wifi_webcam_uses_the_built_in_mic():
  from openpilot.system.micd import wanted_source
  assert wanted_source(False, False, True, webcam=True) == 'int'
  assert wanted_source(False, False, False) is None
