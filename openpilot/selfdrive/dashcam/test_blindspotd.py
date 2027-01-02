import io
import struct
from types import SimpleNamespace

from PIL import Image

from openpilot.selfdrive.dashcam import blindspotd as b


def test_find_usb_node(tmp_path):
  for name, vid, pid, bus, dev in (("1-1", "2c7c", "6007", 1, 2), ("3-1.1", "0c45", "636b", 3, 61)):
    d = tmp_path / name
    d.mkdir()
    for f, v in (("idVendor", vid), ("idProduct", pid), ("busnum", str(bus)), ("devnum", str(dev))):
      (d / f).write_text(v + "\n")
  (tmp_path / "usb1").mkdir()  # a root hub without the files
  assert b.find_usb_node(0x0c45, 0x636b, tmp_path) == "/dev/bus/usb/003/061"
  assert b.find_usb_node(0x1234, 0x5678, tmp_path) is None


def test_preview_size_and_mirrored(tmp_path):
  im = Image.new('RGB', (640, 480), (0, 0, 255))
  im.paste((255, 0, 0), (0, 0, 320, 480))  # left half red
  buf = io.BytesIO()
  im.save(buf, 'JPEG', quality=90)
  nv12 = b.preview_nv12(buf.getvalue())
  pw, ph = b.PREVIEW_SIZE
  assert len(nv12) == pw * ph * 3 // 2
  cb, cr = nv12[pw * ph:pw * ph + 2]
  assert cb > 200 and cr < 128  # mirrored: the left edge is now blue
  p = tmp_path / "prev.rgba"
  b.write_preview(nv12, 7, path=str(p))
  w, h, n = b.PREVIEW_HEADER.unpack_from(p.read_bytes())
  assert (w, h, n) == (pw, ph, 7) and len(p.read_bytes()) == b.PREVIEW_HEADER.size + len(nv12)
  assert b.preview_nv12(b"not a jpeg") is None
  assert struct.calcsize('<HHI') == b.PREVIEW_HEADER.size


def test_reopen_backoff():
  assert [b.reopen_delay(n) for n in range(9)] == [0.0, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]


def test_sentry_stop_reason():
  assert b.sentry_stop_reason(None, 100.0, off_since=0.0, low_since=None) is None
  assert "battery" in b.sentry_stop_reason(None, 100.0, off_since=0.0, low_since=100.0 - b.SENTRY_LOW_S)
  assert b.sentry_stop_reason(None, 100.0, off_since=0.0, low_since=90.0) is None  # a dip, not a trend
  assert "hours" in b.sentry_stop_reason(None, b.SENTRY_MAX_S + 1.0, off_since=0.0, low_since=None)


def test_voltage_filter_ignores_bounce():
  f = b.VoltageFilter(tau=30.0)
  cut = b.SENTRY_MIN_VOLTAGE  # the readings from the first night, around the cutoff
  readings = [cut + d for d in (0.02, 0.01, -0.03, 0.05, -0.09, -0.02, -0.05)] * 40  # one every 0.5 s
  t, low_since, first_low, resets = 0.0, None, None, 0
  for v in readings:
    smooth = f.update(v, t)
    new = b.update_low_since(low_since, smooth, t)
    if low_since is not None and new is None:
      resets += 1
    low_since = new
    first_low = first_low if first_low is not None or low_since is None else t
    t += 0.5
  assert abs(smooth - sum(readings[:7]) / 7) < 0.02  # settles on the average, 0.02 V under the cutoff
  assert first_low is not None and first_low < 40.0
  assert resets == 0 and low_since == first_low  # the readings just over the cutoff no longer restart the timer
  assert b.sentry_stop_reason(None, t, off_since=0.0, low_since=low_since) is not None  # so it stops


def test_low_since_recovers_only_clearly_above():
  cut = b.SENTRY_MIN_VOLTAGE
  assert b.update_low_since(None, cut - 0.05, 5.0) == 5.0
  assert b.update_low_since(5.0, cut + 0.02, 6.0) == 5.0  # just over the cutoff: still low
  assert b.update_low_since(5.0, cut + 0.07, 7.0) is None  # really recovered (engine on, charger)
  assert b.update_low_since(None, cut + 0.02, 8.0) is None


def test_cutoff_keeps_the_battery_well_above_the_comma_shutdown():
  assert b.SENTRY_MIN_VOLTAGE >= 12.2


def test_preview_keeps_the_cameras_shape():
  assert b.preview_size((1920, 1080)) == (960, 540) and b.preview_size((1280, 720)) == (640, 360)
  assert b.preview_size((640, 480)) == (640, 480)
  # the open side view: 720p whole, 1080p still halved (too slow whole)
  assert b.preview_size((1280, 720), hd=True) == (1280, 720) and b.preview_size((1920, 1080), hd=True) == (960, 540)
  assert b.preview_size(None) == b.PREVIEW_SIZE


def test_common_hub_is_the_nearest_hub_above_every_camera():
  assert b.common_hub(['3-1.3', '3-1.4.2', '3-1.4.3']) == '3-1'
  assert b.common_hub(['3-1.4.2', '3-1.4.3']) == '3-1.4'
  assert b.common_hub(['3-1', '3-1.4.2']) is None  # one straight on the comma's port: no hub above both
  assert b.common_hub(['3-1.3', '4-1.2']) is None  # different buses
  assert b.common_hub(['3-1.3', 'x; reboot']) is None
  assert b.common_hub([]) is None


def test_hub_reset_only_when_every_camera_is_stuck():
  slots = {r: b.CamSlot(r, p) for r, p in (('left', '3-1.3'), ('right', '3-1.4.2'), ('rear', '3-1.4.3'))}
  assert not b.all_cameras_stuck(slots)
  for sl in slots.values():
    sl.fail_streak = b.HUB_RESET_STREAK
  assert b.all_cameras_stuck(slots)
  slots['right'].cam = object()  # one still streaming: it's not the hub
  assert not b.all_cameras_stuck(slots)
  assert not b.all_cameras_stuck({'left': slots['left']})  # one camera: its own reset handles it


def test_reset_hub_needs_the_hub_in_sysfs(tmp_path):
  assert not b.reset_hub('3-1', sys_usb=tmp_path)


def test_raise_usbfs_memory_leaves_a_high_or_no_cap(tmp_path):
  cap = tmp_path / 'usbfs_memory_mb'
  cap.write_text('0\n')
  assert b.raise_usbfs_memory(str(cap)) == 0  # no cap: left alone
  cap.write_text('512\n')
  assert b.raise_usbfs_memory(str(cap)) == 512
  assert b.raise_usbfs_memory(str(tmp_path / 'missing')) is None


def test_one_stuck_camera_restarts_the_recorder():
  slots = {r: b.CamSlot(r, p) for r, p in (('left', '3-1.3'), ('right', '3-1.4.2'))}
  assert not b.camera_stuck(slots)
  slots['right'].fail_streak = b.CAM_RESTART_STREAK
  assert b.camera_stuck(slots)
  assert not b.all_cameras_stuck(slots)  # the left is fine: no hub reconnect, just the restart


def test_drops_carry_over_only_a_restart(tmp_path):
  path = str(tmp_path / 'drops.json')
  assert b.load_drops(100.0, path) == 0  # nothing saved yet
  b.save_drops(5, None, path)
  assert b.load_drops(100.0, path) == 0  # the last recorder just stopped: a new drive
  b.save_drops(5, 90.0, path)
  assert b.load_drops(100.0, path) == 5  # it restarted itself 10 s ago: same drive
  assert b.load_drops(90.0 + b.DROPS_CARRY_S + 1, path) == 0


def test_view_camera_follows_the_side_a_lone_camera_is_saved_as():
  from openpilot.selfdrive.dashcam.blindspotd import view_camera
  lone = {None: 'cam'}
  # Dec 15 2026: one camera on the right side, its port saved as right: the right blinker shows it, the left doesn't
  assert view_camera(lone, True, False, None, True) == ('cam', True)
  assert view_camera(lone, False, False, None, True) == (None, False)
  # a lone camera not saved as the right one: the left blinker's, as before
  assert view_camera(lone, False, False, None, False) == ('cam', False)
  assert view_camera(lone, True, False, None, False) == ('cam', False)
  # several cameras: by role
  both = {'left': 'L', 'right': 'R'}
  assert view_camera(both, True, False, None, False) == ('R', True)
  assert view_camera(both, False, False, None, False) == ('L', False)
  assert view_camera({'left': 'L', 'rear': 'B'}, False, True, 'B', False) == ('B', False)  # after a flash: the rear


def test_peek_until_reads_the_screens_swipe(tmp_path):
  p = tmp_path / "peek"
  assert b.peek_until(str(p)) == 0.0  # no swipe yet
  p.write_text("1234.500")
  assert b.peek_until(str(p)) == 1234.5
  p.write_text("0.000")  # a tap closed it
  assert b.peek_until(str(p)) == 0.0
  p.write_text("garbage")
  assert b.peek_until(str(p)) == 0.0


def test_dashboard_cameras_each_on_its_side():
  assert b.dashboard_cameras({None: 'cam'}, True) == [('cam', True)]  # one camera, saved as the right one
  assert b.dashboard_cameras({None: 'cam'}, False) == [('cam', False)]
  assert b.dashboard_cameras({'left': 'L', 'right': 'R', 'rear': 'B'}, False) == [('L', False), ('R', True)]
  assert b.dashboard_cameras({'rear': 'B'}, False) == []


def test_dashboard_pictures_as_often_as_the_screen_draws(monkeypatch):
  monkeypatch.setattr(b, 'PREVIEW_FPS_DASHBOARD', 20.0)
  for cam_fps, want in ((30, 20), (17, 17), (10, 10)):
    left, right = (SimpleNamespace(frame=b'x', last_frame_t=0.0, total=0) for _ in range(2))
    cams, seen, due, made = [(left, False), (right, True)], {}, {}, {False: [], True: []}
    for i in range(1250):  # 10 s of the recorder's 8 ms loop
      now = 100.0 + i * 0.008
      for c, late in ((left, 0.0), (right, 0.004)):
        if (n := int((now - 100.0 - late) * cam_fps) + 1) != c.total:
          c.total, c.last_frame_t = n, now
      cam, side = b.next_picture(cams, seen, due, now)
      if cam is not None:
        seen[id(cam)] = cam.total
        made[side].append(now)
    for t in made.values():
      assert abs(len(t) / 10 - want) <= 0.5
      assert max(y - x for x, y in zip(t, t[1:], strict=False)) <= max(1 / cam_fps, 0.067) + 0.017  # no long gaps


def test_dashboard_picture_goes_on_when_the_other_camera_stops():
  left, right = (SimpleNamespace(frame=b'x', last_frame_t=5.0, total=1) for _ in range(2))
  cams, due = [(left, False), (right, True)], {}
  right.last_frame_t = 3.0
  assert b.next_picture(cams, {}, due, 5.0) == (left, False)
  assert b.next_picture(cams, {id(left): 1}, due, 5.2) == (None, False)  # nothing new


def test_preview_maker_keeps_both_cameras_waiting():
  m = b.PreviewMaker()
  m.stop()  # its thread ended: only what waits
  for jpeg, path in ((b'l1', 'left'), (b'r1', 'right'), (b'l2', 'left')):
    m.submit(jpeg, (640, 360), False, 0, path)
  assert [(p, j[0]) for p, j in m._jobs.items()] == [('left', b'l2'), ('right', b'r1')]


def test_peek_left(tmp_path):
  p = tmp_path / 'peek'
  assert not b.peek_left(str(p))
  p.write_text("1234.500")
  assert not b.peek_left(str(p)) and b.peek_until(str(p)) == 1234.5
  p.write_text("1234.500 left")
  assert b.peek_left(str(p)) and b.peek_until(str(p)) == 1234.5


def test_peek_shows_the_side_camera_like_signalling_right():
  # the swipe is passed to view_camera as if signalling right: the lone right camera shows (it wouldn't otherwise),
  # and with a left camera only, that one shows
  assert b.view_camera({None: 'cam'}, True, False, None, True) == ('cam', True)
  assert b.view_camera({'left': 'L'}, True, False, None, False) == ('L', False)


def test_preview_turned_for_a_camera_on_its_side():
  im = Image.new('RGB', (640, 360), (0, 0, 255))
  im.paste((255, 0, 0), (0, 0, 640, 60))  # the top edge red
  buf = io.BytesIO()
  im.save(buf, 'JPEG', quality=90)
  for turn in (90, 270):
    nv12 = b.preview_nv12(buf.getvalue(), (640, 360), mirror=False, turn=turn)
    w, h = b.turned_size((640, 360), turn)
    assert (w, h) == (360, 640) and len(nv12) == w * h * 3 // 2
    uv = nv12[w * h:]
    right_edge, left_edge = uv[w - 2:w], uv[:2]  # (Cb, Cr)
    # turned clockwise, the top goes to the right edge; turned 270, to the left
    red = right_edge if turn == 90 else left_edge
    assert red[1] > 200 and red[0] < 128


def test_preview_maker_writes_the_newest_frame(tmp_path):
  im = Image.new('RGB', (1280, 720), (0, 255, 0))
  buf = io.BytesIO()
  im.save(buf, 'JPEG', quality=80)
  p = tmp_path / "prev.rgba"
  m = b.PreviewMaker()
  try:
    m.submit(buf.getvalue(), b.preview_size((1280, 720)), True, 90, str(p))
    import time
    end = time.monotonic() + 5
    while not p.exists() and time.monotonic() < end:
      time.sleep(0.01)
  finally:
    m.stop()
  w, h, n = b.PREVIEW_HEADER.unpack_from(p.read_bytes())
  assert (w, h, n) == (360, 640, 1)  # turned 90: tall


def test_lone_right_camera_records_at_720p():
  sl = b.CamSlot(None, '3-1')
  assert sl.sizes == b.SIZES
  sl.lone_side = True
  assert sl.sizes == b.SIDE_SIZES and sl.sizes[0] == (1280, 720)


def test_finish_alive_sees_a_running_finish(tmp_path):
  (tmp_path / '12').mkdir()
  (tmp_path / '12' / 'cmdline').write_bytes(b'python3\0-m\0openpilot.selfdrive.dashcam.dashcam\0finish\0/x\0')
  (tmp_path / 'self').mkdir()
  assert b.finish_alive(str(tmp_path))
  (tmp_path / '12' / 'cmdline').write_bytes(b'python3\0-m\0openpilot.selfdrive.dashcam.blindspotd\0')
  assert not b.finish_alive(str(tmp_path))


def test_lone_side_camera_records_as_passenger():
  sl = b.CamSlot(None, '3-1')
  assert sl.rec_role is None
  sl.lone_side = True
  assert sl.rec_role == 'right'
  from openpilot.selfdrive.dashcam import dashcam
  assert dashcam.cam_dir(sl.rec_role) == 'Passenger'


def test_dark_watch_only_at_full_rate_in_the_dark():
  def run(fps, mean, seconds=100):
    w = b.DarkWatch()
    return [t for t in range(seconds) if w.stuck(float(t), t * fps, lambda: mean)]
  assert run(30, 2) == [10, 70]  # stuck: told at once, then at most every DARK_RETRY
  assert run(17, 2) == []  # slowed down for the dark, as it should
  assert run(30, 90) == []  # daylight


def test_dark_watch_starts_over_with_a_new_count():
  w = b.DarkWatch()
  w.stuck(0.0, 5000, lambda: 0)
  assert not w.stuck(20.0, 10, lambda: 0) and w.start == (20.0, 10)


def test_cam_view_preview_shows_both_sides_as_they_film():
  # Cam View (OnroadStyle 5): never mirrored, whatever is saved; the other views as before
  for role, side in (('left', 'left'), ('right', 'right'), (None, 'left')):
    assert not b.mirrored(role, side, set(), cam_view=True)
    assert not b.mirrored(role, side, {side}, cam_view=True)
    assert b.mirrored(role, side, set(), cam_view=False)
    assert not b.mirrored(role, side, {side}, cam_view=False)
  assert not b.mirrored('front', 'left', set(), cam_view=True)
  assert b.mirrored('rear', 'left', set(), cam_view=True)


def test_webcam_main_view_camera():
  from openpilot.selfdrive.dashcam import blindspotd as b
  assert b.main_camera({None: 'lone'}) == 'lone'
  assert b.main_camera({'left': 'L', 'front': 'F', 'rear': 'R'}) == 'F'
  assert b.main_camera({'rear': 'R', 'left': 'L'}) == 'L'
  assert b.main_camera({'right': 'X'}) == 'X'
  assert b.main_camera({}) is None
