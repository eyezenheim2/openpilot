from openpilot.selfdrive.ui.mici import fingerprint_notice as fn
from openpilot.selfdrive.ui.narration_text import CAR_RECOGNIZED, CHIME, FINGERPRINT_UPDATING, FingerprintSpeech, chime_for_missing


def test_popup_steps():
  n = fn.Notice()
  assert n.step(None, 0.0) == ("", None)
  assert n.step({"id": "1", "state": "updating", "label": "Honda Accord 11G"}, 0.0) == ("open", fn.UPDATING)
  # done fast: "updating" still stays up its minimum
  assert n.step({"id": "1", "state": "recognized", "label": "Honda Accord 11G"}, 0.5) == ("", None)
  action, txt = n.step({"id": "1", "state": "recognized", "label": "Honda Accord 11G"}, fn.UPDATING_MIN_S)
  assert action == "set" and txt[0] == "car recognized" and txt[1].startswith("Honda Accord 11G")
  assert n.step({"id": "1", "state": "recognized"}, fn.UPDATING_MIN_S + 1) == ("", None)
  assert n.step({"id": "1", "state": "recognized"}, fn.UPDATING_MIN_S + fn.RECOGNIZED_S) == ("close", None)
  assert n.step({"id": "1", "state": "recognized"}, 100.0) == ("", None)  # once per update


def test_popup_failed():
  n = fn.Notice()
  n.step({"id": "2", "state": "failed", "label": "Honda Accord 11G"}, 0.0)
  action, txt = n.step({"id": "2", "state": "failed"}, fn.UPDATING_MIN_S)
  assert action == "set" and txt[0] == "dashcam mode"
  assert n.step({"id": "2", "state": "failed"}, fn.UPDATING_MIN_S + fn.FAILED_S)[0] == "close"


def test_speech():
  s = FingerprintSpeech()
  assert s.update(None) == []
  assert s.update({"id": "1", "state": "updating"}) == [FINGERPRINT_UPDATING]
  assert s.update({"id": "1", "state": "updating"}) == []
  assert s.update({"id": "1", "state": "recognized"}) == [CAR_RECOGNIZED]
  assert s.update({"id": "1", "state": "recognized"}) == []
  # finished before the first line was said: both together
  assert s.update({"id": "2", "state": "recognized"}) == [FINGERPRINT_UPDATING, CAR_RECOGNIZED]
  assert s.update({"id": "3", "state": "failed"}) == []


def test_chime_until_clips_made():
  assert chime_for_missing([FINGERPRINT_UPDATING], lambda p: False) == [CHIME]
  assert chime_for_missing([FINGERPRINT_UPDATING, CAR_RECOGNIZED], lambda p: False) == [CHIME, CHIME]
  assert chime_for_missing([CAR_RECOGNIZED], lambda p: True) == [CAR_RECOGNIZED]


def test_popup_counts_tries():
  n = fn.Notice()
  n.step({"id": "4", "state": "updating", "attempt": 1, "attempts": 5}, 0.0)
  action, txt = n.step({"id": "4", "state": "updating", "attempt": 2, "attempts": 5}, 1.0)
  assert action == "set" and "2 of 5" in txt[1]
  assert n.step({"id": "4", "state": "updating", "attempt": 2, "attempts": 5}, 1.5) == ("", None)
  assert n.step({"id": "4", "state": "recognized", "attempt": 3, "attempts": 5}, 5.0)[1][0] == "car recognized"
