"""RecordDriverLocal: the driver camera is recorded but never uploaded to comma, even when comma connect asks."""
from openpilot.system.athena import athenad


class _P:
  def __init__(self, on):
    self.on = on

  def get_bool(self, k):
    return self.on if k == "RecordDriverLocal" else False


def test_only_the_driver_camera_is_kept():
  on, off = _P(True), _P(False)
  assert athenad.driver_camera_kept_local("2026-12-10--16-00-00--3/dcamera.hevc", on)
  assert athenad.driver_camera_kept_local("0000014b--abcdef0123--3/dcamera.hevc", on)
  for fn in ("x--3/fcamera.hevc", "x--3/ecamera.hevc", "x--3/qcamera.ts", "x--3/rlog.zst", "x--3/qlog.zst"):
    assert not athenad.driver_camera_kept_local(fn, on)
  assert not athenad.driver_camera_kept_local("x--3/dcamera.hevc", off)  # switch off: as before


def test_comma_asking_for_the_driver_camera_is_refused(monkeypatch, tmp_path):
  seg = tmp_path / "0000014b--abcdef0123--3"
  seg.mkdir()
  (seg / "dcamera.hevc").write_bytes(b"x")
  (seg / "fcamera.hevc").write_bytes(b"x")
  monkeypatch.setattr(athenad.Paths, "log_root", staticmethod(lambda: str(tmp_path)))
  monkeypatch.setattr(athenad, "Params", lambda: _P(True))
  queued = []
  monkeypatch.setattr(athenad.upload_queue, "put_nowait", queued.append)
  monkeypatch.setattr(athenad, "listUploadQueue", list)
  monkeypatch.setattr(athenad.UploadQueueCache, "cache", staticmethod(lambda q: None))
  files = [{"fn": f"{seg.name}/dcamera.hevc", "url": "https://example.com/d", "headers": {}},
           {"fn": f"{seg.name}/fcamera.hevc", "url": "https://example.com/f", "headers": {}}]
  resp = athenad.uploadFilesToUrls(files)
  assert resp["failed"] == [f"{seg.name}/dcamera.hevc"]
  assert [q.path for q in queued] == [str(seg / "fcamera.hevc")]
