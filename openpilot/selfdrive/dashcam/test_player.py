import sys
import types
from fractions import Fraction
from io import BytesIO

import av
from PIL import Image

try:
  from openpilot.common.swaglog import cloudlog  # noqa: F401
except ImportError:  # off the comma without openpilot's full build: only the logger is needed here
  _log = types.SimpleNamespace(**{k: (lambda *a, **kw: None) for k in ('debug', 'info', 'warning', 'error', 'exception')})
  sys.modules['openpilot.common.swaglog'] = types.SimpleNamespace(cloudlog=_log)
from openpilot.selfdrive.dashcam import dashcam, player

T0 = 1796400000.0  # a made-up drive start


def _jpeg(shade: int, size=(1280, 720)) -> bytes:
  b = BytesIO()
  Image.new('RGB', size, (shade, shade, shade)).save(b, 'JPEG', quality=60)
  return b.getvalue()


def _minute(root, cam, start, seconds=3, fps=10, shade=None):
  """An HD minute like hd_mp4 makes (the camera's JPEGs in an .mp4), `seconds` long; each second a brighter grey."""
  d = root / dashcam.HD / dashcam.CAM_DIRS[cam]
  d.mkdir(parents=True, exist_ok=True)
  path = d / f"{dashcam.stamp(start)}_{cam}.mp4"
  c = av.open(str(path), 'w', format='mp4')
  s = c.add_stream('mjpeg', rate=fps)
  s.width, s.height, s.pix_fmt, s.time_base = 1280, 720, 'yuvj420p', Fraction(1, 1000)
  for n in range(seconds * fps):
    p = av.Packet(_jpeg(shade if shade is not None else 20 + 40 * (n // fps)))
    p.pts = p.dts = round(n * 1000 / fps)
    p.time_base, p.stream, p.is_keyframe = Fraction(1, 1000), s, True
    c.mux(p)
  c.close()
  return path


def test_last_drive_is_the_newest_minutes_in_a_row(tmp_path):
  _minute(tmp_path, 'front', T0 - 3600)  # an older drive
  a = _minute(tmp_path, 'front', T0)
  b = _minute(tmp_path, 'front', T0 + 60)
  c = _minute(tmp_path, 'front', T0 + 180)  # a camera drop: 2 min later, still the same drive
  left = _minute(tmp_path, 'left', T0 + 60)
  (tmp_path / dashcam.HD / 'Front' / ".rec_front_x_1_2.avi").write_bytes(b'x')  # being recorded: not shown
  drive = player.last_drive(player.minutes(tmp_path))
  assert abs(drive['start'] - T0) < 1
  assert list(drive['cams']) == ['front', 'left']
  assert [p for _, p in drive['cams']['front']] == [a, b, c]
  assert drive['cams']['left'] == [(60.0, left)]
  assert drive['duration'] == 240.0


def test_no_video(tmp_path):
  assert player.last_drive(player.minutes(tmp_path)) is None


def test_locate():
  parts = [(0.0, 'a'), (60.0, 'b'), (180.0, 'c')]
  assert player.locate(parts, 5.0) == (0, 5.0)
  assert player.locate(parts, 61.5) == (1, 1.5)
  assert player.locate(parts, 130.0) == (2, 0.0)  # in the gap: the next minute's start
  assert player.locate(parts, 241.0) is None


def _shade(pic):
  w, h, rgba = pic
  assert (w, h) == (480, 270)
  return rgba[(h // 2 * w + w // 2) * 4]


def test_plays_seeks_and_switches_camera(tmp_path):
  _minute(tmp_path, 'front', T0)
  _minute(tmp_path, 'front', T0 + 60)
  _minute(tmp_path, 'left', T0, shade=230)
  p = player.Player(player.last_drive(player.minutes(tmp_path)), av)
  assert abs(_shade(p.picture()) - 20) < 8  # second 0
  assert p.picture() is None  # the same picture: not sent again
  p.advance(1.05)
  assert abs(_shade(p.picture()) - 60) < 8  # second 1
  p.seek(62.5)  # the second minute, its third second
  assert abs(_shade(p.picture()) - 100) < 8
  p.seek(2.2)  # back
  assert abs(_shade(p.picture()) - 100) < 8
  p.set_cam('left')
  assert abs(_shade(p.picture()) - 230) < 8
  p.set_cam('rear')  # not in this drive
  assert p.cam == 'left'
  p.seek(1000)
  p.playing = True
  p.advance(1.0)
  assert not p.playing and p.pos == p.drive['duration']
  p.close()


def test_frame_rgba_without_huffman_tables():
  """Many webcams leave the Huffman tables out; the player puts them back like the previews do."""
  jpg = _jpeg(128)
  i = jpg.index(b'\xff\xc4')
  stripped = jpg
  while i >= 0:  # drop every DHT segment
    n = int.from_bytes(stripped[i + 2:i + 4], 'big')
    stripped = stripped[:i] + stripped[i + 2 + n:]
    i = stripped.find(b'\xff\xc4')
  assert abs(_shade(player.frame_rgba(stripped)) - 128) < 8


def test_run_shows_pictures_and_stops_when_the_screen_goes(tmp_path, monkeypatch):
  import json
  import threading
  import time
  _minute(tmp_path, 'front', T0)
  shm = tmp_path / 'shm'
  shm.mkdir()
  for name in ('CMD_PATH', 'STATUS_PATH', 'FRAME_PATH'):
    monkeypatch.setattr(player, name, str(shm / name))
  monkeypatch.setattr(player, 'ALIVE_S', 0.5)
  monkeypatch.setattr(player, 'pick_root', lambda: (tmp_path, False))
  monkeypatch.setattr(dashcam, 'finish_running', lambda: False)
  t = threading.Thread(target=player.run)
  t.start()
  for _ in range(10):  # the screen's heartbeat, asking for second 2
    with open(player.CMD_PATH, 'w') as f:
      json.dump({'alive': time.monotonic(), 'cam': 'front', 'seek': 2.0, 'seq': 1, 'playing': False}, f)
    time.sleep(0.1)
  status = json.loads(open(player.STATUS_PATH).read())
  assert status['state'] == 'ready' and status['cams'] == ['front'] and abs(status['pos'] - 2.0) < 0.01
  data = open(player.FRAME_PATH, 'rb').read()
  w, h, _ = player.HEADER.unpack_from(data)
  assert abs(_shade((w, h, data[player.HEADER.size:])) - 100) < 8
  t.join(timeout=3)  # no more heartbeat: it exits
  assert not t.is_alive()
