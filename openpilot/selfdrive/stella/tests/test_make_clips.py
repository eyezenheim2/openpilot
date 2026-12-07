import wave

import numpy as np

from openpilot.selfdrive.stella import make_clips


def test_clips_like_the_narrators_own(tmp_path):
  x = np.concatenate([np.zeros(4410), 0.5 * np.sin(np.arange(4410) * 0.1), np.zeros(4410)])  # 0.1 s quiet each side
  y = make_clips.finish(x, 44100)
  assert y.dtype == np.int16 and np.abs(y).max() == make_clips.PEAK
  assert len(y) < 0.15 * make_clips.RATE  # the quiet ends trimmed, at 22050 Hz
  out = tmp_path / "a.wav"
  make_clips.write_wav(out, y)
  with wave.open(str(out)) as w:
    assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (22050, 1, 2)


def test_only_the_missing_clips_are_made(tmp_path):
  (tmp_path / "voice_a").mkdir()
  (tmp_path / "voice_a" / "chill_mode.wav").touch()
  voices = [("voice_a", "Voice A", 832), ("voice_b", "Voice B", 348)]
  jobs = make_clips.todo(["Chill mode.", "One at a time."], voices, tmp_path, force=False)
  assert [(d, line) for d, line, _ in jobs] == [("voice_a", "One at a time."), ("voice_b", "Chill mode."),
                                                ("voice_b", "One at a time.")]
  assert len(make_clips.todo(["Chill mode."], voices, tmp_path, force=True)) == 2
