import wave

import numpy as np

from openpilot.selfdrive.stella.memo import MemoRecorder

BLOCK = 800  # 50 ms at 16 kHz, as micd sends


def _block(level: float) -> bytes:
  return (np.sin(np.arange(BLOCK) * 0.3) * level * 1.414).astype('<i2').tobytes()


def _run(m, t0, seconds, level):
  ev, t = None, t0
  for _ in range(int(seconds / 0.05)):
    t += 0.05
    ev = m.feed(_block(level), t) or ev
    if ev:
      break
  return ev, t


def test_a_memo_ends_after_a_few_seconds_of_quiet_and_is_kept(tmp_path):
  m = MemoRecorder(tmp_path, clock=lambda: 1796600000.0)
  _run(m, 0.0, 3.0, 100)  # the cabin's background
  m.start(3.0)
  assert m.recording
  ev, t = _run(m, 3.0, 4.0, 2000)  # talking
  assert ev is None
  ev, t = _run(m, t, 5.0, 100)  # quiet: ends 2.5 s later
  assert ev == "saved" and not m.recording
  assert m.last() is not None and m.last().name.startswith("memo_")
  with wave.open(str(m.last())) as w:
    assert w.getframerate() == 16000 and 5.9 < w.getnframes() / 16000 < 7.5  # 3 s of talk (after the chime) + 3 s quiet


def test_nothing_said_nothing_kept_and_delete(tmp_path):
  m = MemoRecorder(tmp_path)
  _run(m, 0.0, 2.0, 100)
  m.start(2.0)
  ev, _ = _run(m, 2.0, 10.0, 100)
  assert ev == "empty" and m.last() is None
  assert not m.delete_last()


def test_the_longest_memo_is_two_minutes(tmp_path):
  m = MemoRecorder(tmp_path)
  m.start(0.0)
  ev, t = _run(m, 0.0, 130.0, 3000)
  assert ev == "saved" and 121.0 <= t < 121.2  # 2 minutes after the chime


def test_two_memos_in_the_same_second_both_kept(tmp_path):
  m = MemoRecorder(tmp_path, clock=lambda: 1796600000.0)
  for t0 in (0.0, 20.0):
    m.start(t0)
    _run(m, t0, 2.0, 3000)
    _run(m, t0 + 2.0, 4.0, 50)
  assert len(list(tmp_path.glob("memo_*.wav"))) == 2


def test_a_chime_then_a_pause_before_talking_doesnt_end_it(tmp_path):
  """She chimes, you take a breath, then talk: the chime (or a click) isn't talking, so the memo waits for you."""
  m = MemoRecorder(tmp_path)
  _run(m, 0.0, 2.0, 100)
  m.start(2.0)
  ev, t = _run(m, 2.0, 1.3, 3000)  # the chime's tail after the start delay: 0.3 s loud
  ev2, t = _run(m, t, 4.0, 100)  # a 4 s pause before talking
  assert ev is None and ev2 is None and m.recording
  ev, t = _run(m, t, 2.0, 2000)  # talking
  assert ev is None and m.recording
  ev, t = _run(m, t, 4.0, 100)
  assert ev == "saved"
