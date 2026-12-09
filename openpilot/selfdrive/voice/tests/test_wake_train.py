import json
import time

import numpy as np

from openpilot.selfdrive.voice.cabin import CabinRecorder
from openpilot.selfdrive.voice.voiced import CHIME, Voice
from openpilot.selfdrive.voice.wake_train import RATE, Segmenter, WakeMatcher, WakeTrainer, dtw, features
from openpilot.selfdrive.voice.tests.test_voice import FakeParams

BLOCK = 1600  # 100 ms, as micd


def word(freqs, rng, dur=0.35, amp=6000.0):
  """A made-up 'word': a few tones gliding, with a little noise (stands in for a syllable)."""
  t = np.arange(int(dur * RATE)) / RATE
  f0, f1 = freqs
  ph = 2 * np.pi * (f0 * t + (f1 - f0) * t * t / (2 * dur))
  x = amp * (np.sin(ph) + 0.5 * np.sin(2.3 * ph)) * np.hanning(len(t))
  return x + rng.normal(0, 80, len(t))


def hey_comma(rng, speed=1.0):
  return np.concatenate([word((500, 900), rng, 0.3 * speed), np.zeros(int(0.06 * RATE)),
                         word((700, 400), rng, 0.25 * speed), word((400, 600), rng, 0.3 * speed)])


def other(rng):
  return np.concatenate([word((1500, 1100), rng, 0.4), word((300, 1800), rng, 0.45)])


def blocks(x):
  x = np.clip(x, -32768, 32767).astype('<i2')
  x = np.concatenate([x, np.zeros((-len(x)) % BLOCK, '<i2')])
  return [x[i:i + BLOCK].tobytes() for i in range(0, len(x), BLOCK)]


def quiet(rng, s):
  return rng.normal(0, 40, int(s * RATE))


def test_segmenter_cuts_talk_between_pauses():
  rng = np.random.default_rng(0)
  seg = Segmenter()
  got = [x for b in blocks(np.concatenate([quiet(rng, 1.0), hey_comma(rng), quiet(rng, 1.0)])) if (x := seg.feed(b)) is not None]
  assert len(got) == 1 and 0.7 < len(got[0]) / RATE < 1.4


def test_dtw_closer_for_the_same_words():
  rng = np.random.default_rng(1)
  a, b, c = features(hey_comma(rng)), features(hey_comma(rng, 1.15)), features(other(rng))
  assert dtw(a, b) < 0.7 * dtw(a, c)


def run_session(trainer, rng, takes, t0=0.0):
  t, events = t0, []
  stream = [quiet(rng, 2.0)]
  for i in range(takes):
    stream += [hey_comma(rng, 0.9 + 0.03 * i), quiet(rng, 1.8)]
  for b in blocks(np.concatenate(stream)):
    t += 0.1
    ev = trainer.feed(b, t)
    if ev:
      events.append(ev)
  return events, t


def test_recording_a_set_then_hearing_it(tmp_path):
  rng = np.random.default_rng(2)
  tr = WakeTrainer(tmp_path / 'wake', takes=6)
  tr.start(("hey", "comma"), 0.0)
  assert tr.state(0.0)["phase"] == "wait" and tr.state(0.0)["take"] == 1
  events, t = run_session(tr, rng, 6)
  assert events == ["take"] * 5 + ["done"]
  assert not tr.active and tr.state(t)["phase"] == "done"
  meta = json.loads((tmp_path / 'wake' / 'meta.json').read_text())
  assert meta["wake"] == "hey comma" and meta["takes"] >= 5
  assert len(list((tmp_path / 'wake').glob('take_*.wav'))) == meta["takes"]

  m = WakeMatcher(tmp_path / 'wake')
  assert m.load() and m.usable(("hey", "comma")) and not m.usable(("hey", "juniper"))
  def heard(x):
    return any(m.feed(b) for b in blocks(np.concatenate([quiet(rng, 1.0), x, quiet(rng, 1.0)])))
  assert heard(hey_comma(rng, 1.05))
  assert not heard(other(rng))
  t0 = time.monotonic()
  m.score(hey_comma(rng).astype('<i2'))
  assert time.monotonic() - t0 < 0.5  # quick enough to run on each pause


def test_turning_it_off_part_way_keeps_the_old_set(tmp_path):
  rng = np.random.default_rng(3)
  tr = WakeTrainer(tmp_path / 'wake', takes=6)
  tr.start(("hey", "comma"), 0.0)
  run_session(tr, rng, 6)
  before = (tmp_path / 'wake' / 'meta.json').read_text()
  tr.start(("hey", "comma"), 100.0)
  run_session(tr, rng, 2, 100.0)
  tr.stop()
  assert (tmp_path / 'wake' / 'meta.json').read_text() == before and tr.state(200.0) is None


def test_too_long_is_asked_again(tmp_path):
  rng = np.random.default_rng(4)
  tr = WakeTrainer(tmp_path / 'wake', takes=6)
  tr.start(("hey", "comma"), 0.0)
  t, events = 0.0, []
  for b in blocks(np.concatenate([quiet(rng, 2.0)] + [word((500, 900), rng, 0.4)] * 10 + [quiet(rng, 1.0)])):
    t += 0.1
    if (ev := tr.feed(b, t)):
      events.append(ev)
  assert events == ["redo"] and tr.got == []


def test_trigger_words_heard_twice_one_chime(tmp_path):
  said = []
  s = Voice(FakeParams(), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'), warned_file=tmp_path / 'w',
            reference_cfg=tmp_path / 'r.json')
  s.wake_heard(10.0)  # your own takes, as you pause
  assert s.hear(["hey", "comma"], 10.6) is None  # the recognizer, a moment later
  assert said == [[CHIME]] and s.listen_until > 14.0
  s.hear(["hey", "comma"], 20.0)
  assert said == [[CHIME], [CHIME]]


def test_a_stray_word_after_the_chime_is_not_a_sorry(tmp_path):
  said = []
  s = Voice(FakeParams(ExperimentalMode=False), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'),
            warned_file=tmp_path / 'w', reference_cfg=tmp_path / 'r.json')
  s.wake_heard(10.0)  # your takes heard "hey comma": the chime
  assert s.hear(["the"], 10.5) is None  # the chime's echo, heard as a word
  assert said == [[CHIME]] and s.caption[0] == "" and s.listen_until > 13.0  # no "Sorry", still listening
  s.hear("experimental mode on".split(), 11.5)
  assert s.params.get_bool("ExperimentalMode")


def test_a_real_try_that_isnt_a_command_still_asks_again(tmp_path):
  said = []
  s = Voice(FakeParams(), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'), warned_file=tmp_path / 'w',
            reference_cfg=tmp_path / 'r.json')
  s.hear(["hey", "comma", "the", "the", "the"], 1.0)
  assert s.caption[0] == "Sorry, say that again?"
  said.clear()
  s2 = Voice(FakeParams(), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin2'), warned_file=tmp_path / 'w2',
             reference_cfg=tmp_path / 'r2.json')
  assert s2.hear(["hey", "comma", "on", "the"], 1.0) is None  # two stray words: her name alone, no "Sorry"
  assert said == [[CHIME]] and s2.caption[0] == ""


def test_hey_comma_and_a_stray_word_is_just_hey_comma(tmp_path):
  said = []
  s = Voice(FakeParams(), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'), warned_file=tmp_path / 'w',
            reference_cfg=tmp_path / 'r.json')
  assert s.hear(["hey", "comma", "uh"], 1.0) is None
  assert said == [[CHIME]] and s.caption[0] == "" and s.listen_until > 4.0


def test_the_command_after_a_pause_is_heard(tmp_path):
  """"Hey comma," a short pause (your takes chime), then "experimental mode on": the recognizer still has it all."""
  said = []
  s = Voice(FakeParams(ExperimentalMode=False), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'),
            warned_file=tmp_path / 'w', reference_cfg=tmp_path / 'r.json')
  s.wake_heard(10.0)
  s.hear("hey comma experimental mode on".split(), 11.2)
  assert s.params.get_bool("ExperimentalMode") and said[0] == [CHIME] and len(said) == 2


def test_the_chimes_echo_right_after_the_trigger_words_is_ignored(tmp_path):
  said = []
  s = Voice(FakeParams(), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'), warned_file=tmp_path / 'w',
            reference_cfg=tmp_path / 'r.json')
  s.wake_heard(10.0)
  assert s.hear(["hey", "comma", "the"], 10.6) is None
  assert said == [[CHIME]] and s.caption[0] == "" and s.listen_until > 13.0


def test_experimental_mode_on_the_cars_own_cruise_says_so(tmp_path):
  said = []
  s = Voice(FakeParams(ExperimentalMode=False), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'),
            warned_file=tmp_path / 'w', reference_cfg=tmp_path / 'r.json')
  s.car = dict(s.car, own_cruise=False)
  s.hear("hey comma experimental mode on".split(), 1.0)
  assert not s.params.get_bool("ExperimentalMode") and "gas and brakes" in s.caption[0]
  s.car = dict(s.car, own_cruise=True)
  s.hear("hey comma experimental mode on".split(), 5.0)
  assert s.params.get_bool("ExperimentalMode") and s.caption[0] == "Experimental mode on"



def test_hey_comma_squeezed_out_of_talk_doesnt_call_her(tmp_path):
  from openpilot.selfdrive.voice.voiced import wake_conf
  said = []
  s = Voice(FakeParams(ExperimentalMode=False), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'),
            warned_file=tmp_path / 'w', reference_cfg=tmp_path / 'r.json')
  wc = wake_conf([("so", 0.4), ("hey", 0.5), ("comma", 0.62), ("mode", 0.3)], ("hey", "comma"))
  assert wc == 0.5
  assert s.hear("so hey comma mode".split(), 1.0, 0.3, wc) is None and said == []
  wc = wake_conf([("hey", 0.97), ("comma", 0.93), ("experimental", 0.9), ("mode", 0.95), ("on", 0.9)], ("hey", "comma"))
  s.hear("hey comma experimental mode on".split(), 5.0, 0.9, wc)
  assert s.params.get_bool("ExperimentalMode")


def test_your_takes_only_count_after_a_pause(tmp_path):
  rng = np.random.default_rng(7)
  tr = WakeTrainer(tmp_path / 'wake', takes=6)
  tr.start(("hey", "comma"), 0.0)
  run_session(tr, rng, 6)
  m = WakeMatcher(tmp_path / 'wake')
  assert m.load()
  # right after other talk (no pause before): not the trigger words
  talk = np.concatenate([quiet(rng, 1.0), other(rng), quiet(rng, 0.32), hey_comma(rng, 1.05), quiet(rng, 1.0)])
  assert not any(m.feed(b) for b in blocks(talk))
  # after a pause: it is
  assert any(m.feed(b) for b in blocks(np.concatenate([quiet(rng, 1.0), hey_comma(rng, 1.05), quiet(rng, 1.0)])))



def test_experimental_mode_is_answered_once_openpilot_shows_it(tmp_path):
  s = Voice(FakeParams(ExperimentalMode=False), cabin=CabinRecorder(tmp_path / 'cabin'), warned_file=tmp_path / 'w',
            reference_cfg=tmp_path / 'r.json')
  car = dict(s.car, own_cruise=True, experimental=False)
  s.tick(0.0, car)
  s.hear("hey comma experimental mode on".split(), 1.0)
  assert s.caption[0] == ""  # not yet: openpilot still shows chill
  s.tick(1.2, dict(car, experimental=True))
  assert s.caption[0] == "Experimental mode on"
  s.hear("hey comma chill mode".split(), 10.0)
  s.tick(11.0, dict(car, experimental=True))
  s.tick(13.0, dict(car, experimental=True))  # never changed
  assert s.caption[0] == "Experimental mode didn't switch"



def test_the_stalk_bit_is_read():
  from types import SimpleNamespace as NS
  from openpilot.selfdrive.voice.voiced import stalk_bit
  frame = lambda b5, addr=884, src=0: NS(address=addr, src=src, dat=bytes([0, 0, 0, 0, 0, b5, 0, 0]))
  assert stalk_bit([frame(0x80)]) is True and stalk_bit([frame(0x20)]) is False
  assert stalk_bit([frame(0x80, addr=885)]) is None and stalk_bit([frame(0x80, src=128)]) is None
