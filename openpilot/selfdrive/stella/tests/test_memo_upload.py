from pathlib import Path

from openpilot.selfdrive.stella.cabin import CabinRecorder
from openpilot.selfdrive.stella.memo import MemoRecorder
from openpilot.selfdrive.stella.memo_upload import FOLDER, MemoUploader, _copy
from openpilot.selfdrive.stella.stellad import Stella
from openpilot.selfdrive.stella.tests.test_stella import FakeParams


def _stella(tmp_path, ok=True, configured=True, names=("memo_20261206_100000.wav", "memo_20261206_110000.wav")):
  d = tmp_path / 'memos'
  d.mkdir(parents=True)
  for n in names:
    (d / n).write_bytes(b"RIFF")
  copied: list[str] = []

  def copy(p: Path) -> bool:
    copied.append(p.name)
    return ok

  up = MemoUploader(sent_file=d / 'sent.txt', copy=copy, configured=lambda: configured, threaded=False)
  said: list = []
  s = Stella(FakeParams(), say=said.append, cabin=CabinRecorder(tmp_path / 'cabin'), warned_file=tmp_path / 'w',
             reference_cfg=tmp_path / 'r.json', memo=MemoRecorder(d), uploader=up)
  return s, said, copied


CAR = {"v_ego": 10.0, "steering_pressed": False, "learned_ratio": 15.3, "engaged": True}


def test_send_the_newest_memo(tmp_path):
  s, said, copied = _stella(tmp_path)
  assert s.hear("stella send my memo to google drive".split(), 0.0).name == "memo_upload"
  assert said[-1] == ["Sending your memo to Google Drive."] and copied == ["memo_20261206_110000.wav"]
  s.tick(1.0, CAR)
  assert said[-1] == ["Memo sent to Google Drive."]


def test_upload_all_sends_each_once(tmp_path):
  s, said, copied = _stella(tmp_path)
  s.hear("stella send my memo".split(), 0.0)
  s.tick(1.0, CAR)
  s.hear("stella upload all my memos".split(), 2.0)
  assert said[-1] == ["Sending your memo to Google Drive."] and copied[-1] == "memo_20261206_100000.wav"  # the other was sent
  s.tick(3.0, CAR)
  s.hear("stella upload all my memos".split(), 4.0)
  assert said[-1] == ["All your memos are already sent."] and len(copied) == 2
  assert s.memo.all()  # still on the comma too


def test_upload_all_of_several(tmp_path):
  s, said, copied = _stella(tmp_path)
  s.hear("stella upload all my memos".split(), 0.0)
  assert said[-1] == ["Sending your memos to Google Drive."] and len(copied) == 2
  s.tick(1.0, CAR)
  assert said[-1] == ["Memos sent to Google Drive."]


def test_no_internet_not_set_up_no_memos(tmp_path):
  s, said, copied = _stella(tmp_path, ok=False)
  s.hear("stella upload my memo".split(), 0.0)
  s.tick(1.0, CAR)
  assert said[-1] == ["Couldn't send it. Check the internet."]
  s.hear("stella upload all my memos".split(), 2.0)  # not marked sent: tried again
  assert len(copied) == 3
  s2, said2, copied2 = _stella(tmp_path / 'b', configured=False)
  s2.hear("stella send my memo to drive".split(), 0.0)
  assert said2[-1] == ["Google Drive isn't set up."] and copied2 == []
  s3, said3, _ = _stella(tmp_path / 'c', names=())
  s3.hear("stella upload my memo".split(), 0.0)
  assert said3[-1] == ["No memos yet."]


def test_the_rclone_command(tmp_path, monkeypatch):
  seen = {}

  class R:
    returncode = 0

  def run(cmd, **kw):
    seen['cmd'] = cmd
    return R()
  monkeypatch.setattr('subprocess.run', run)
  assert _copy(tmp_path / 'memo_20261206_110000.wav')
  cmd = seen['cmd']
  assert cmd[1] == 'copyto' and cmd[3] == f"gdrive:{FOLDER}/memo_20261206_110000.wav" and FOLDER == 'Voice Memos'
