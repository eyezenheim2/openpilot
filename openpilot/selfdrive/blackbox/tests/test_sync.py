from openpilot.selfdrive.blackbox import blackbox as bb
from openpilot.selfdrive.blackbox import sync


def _drive(tmp_path, n_clips=2, n_photos=3, works=True):
  sent = []

  def run(cmd, **kw):
    sent.append(cmd)
    if works:  # rclone move: everything leaves the outbox
      for f in (tmp_path / 'outbox').glob('*/*'):
        f.unlink()
  d = bb.DriveSync(outbox=tmp_path / 'outbox', enabled=lambda: True, run=run)
  day = tmp_path / 'outbox' / '2026-12-14'
  day.mkdir(parents=True)
  for i in range(n_clips):
    (day / f'08-0{i}-00.json').write_text('{}')
  for i in range(n_photos):
    (day / f'08-00-00_{i + 1}.jpg').write_bytes(b'jpg')
  return d, sent


def test_parked_it_sends_clips_and_photos(tmp_path):
  d, sent = _drive(tmp_path)
  assert d.waiting() == 5
  sync.main(d, sleep=lambda s: None, rounds=1)
  assert len(sent) == 1 and '*/*.jpg' in sent[0] and '*/*.json' in sent[0]
  assert d.waiting() == 0


def test_nothing_waiting_does_nothing(tmp_path):
  d, sent = _drive(tmp_path, n_clips=0, n_photos=0)
  sync.main(d, sleep=lambda s: None, rounds=3)
  assert sent == []


def test_no_internet_tries_again_each_round(tmp_path):
  d, sent = _drive(tmp_path, works=False)
  naps = []
  sync.main(d, sleep=naps.append, rounds=3)
  assert len(sent) == 3 and d.waiting() == 5 and naps == [bb.SYNC_RETRY_S] * 3


def test_a_failing_send_never_stops_it(tmp_path):
  d, _ = _drive(tmp_path)
  d.run = lambda cmd, **kw: 1 / 0
  sync.main(d, sleep=lambda s: None, rounds=2)  # no exception
  assert d.waiting() == 5


def test_crash_reports_go_to_their_own_folder(tmp_path):
  sent = []

  def run(cmd, **kw):
    sent.append(cmd)
    for f in (tmp_path / 'crashes').glob('*/*'):
      f.unlink()
  crashes = bb.DriveSync(outbox=tmp_path / 'crashes', enabled=lambda: True, run=run, remote_folder='Comma-Blackbox/crashes', kinds=('.txt',))
  (tmp_path / 'crashes' / '2026-12-30').mkdir(parents=True)
  (tmp_path / 'crashes' / '2026-12-30' / '20-41-07_blackboxd.txt').write_text('Traceback ...')
  clips, _ = _drive(tmp_path, n_clips=0, n_photos=0)
  sync.main(clips, sleep=lambda s: None, rounds=1, crashes=crashes)
  assert len(sent) == 1 and any(a.endswith(':Comma-Blackbox/crashes') for a in sent[0]) and '*/*.txt' in sent[0]
  assert crashes.waiting() == 0
