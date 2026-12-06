import numpy as np

from openpilot.system.micd import SAMPLE_RATE, pick_input, to_16k, usb_card_present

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
  assert usb_card_present(cards) and not usb_card_present(" 0 [sdm845tavilsndc]: sdm845-tavil-snd-card\n")


def test_44k_blocks_come_out_at_16k_with_the_tone_kept():
  t = np.arange(2205) / 44100.0
  out = to_16k(np.sin(2 * np.pi * 440 * t), 44100.0)
  assert len(out) == 800  # 50 ms either way
  ref = np.sin(2 * np.pi * 440 * np.arange(800) / SAMPLE_RATE)
  assert np.corrcoef(out[50:-50], ref[50:-50])[0, 1] > 0.99
  assert len(to_16k(np.zeros(800), SAMPLE_RATE)) == 800
