import types
from fractions import Fraction

import numpy as np

from openpilot.selfdrive.dashcam import qcam_overlay as q


def _qcam(path, frames=40, w=526, h=330):
  import av
  c = av.open(str(path), 'w', format='mpegts')
  s = c.add_stream('libx264', rate=20)
  s.width, s.height, s.pix_fmt = w, h, 'yuv420p'
  for n in range(frames):
    f = av.VideoFrame.from_ndarray(np.full((h, w, 3), (n * 5) % 255, np.uint8), format='rgb24')
    f.pts, f.time_base = n, Fraction(1, 20)
    c.mux(s.encode(f))
  c.mux(s.encode(None))
  c.close()
  return path


def _msg(which, t, **fields):
  m = types.SimpleNamespace(logMonoTime=t, which=lambda: which)
  setattr(m, which, types.SimpleNamespace(**fields))
  return m


def test_reads_a_segments_data_and_lines_it_up_with_the_frames():
  ns = types.SimpleNamespace
  msgs = [
    _msg('clocks', 0, wallTimeNanos=int(1_796_400_000e9)),
    _msg('gpsLocation', 0, hasFix=True, unixTimestampMillis=1_796_400_000_000),  # the time comes from GPS
    _msg('qNarrowRoadEncodeIdx', 5, frameId=0, timestampEof=1_000),
    _msg('selfdriveState', 10, alertText1='Changing Lanes', experimentalMode=True),
    _msg('carControl', 20, actuators=ns(accel=0.6, torque=-0.3), latActive=True, longActive=True),
    _msg('controlsState', 30, lateralControlState=ns(which=lambda: 'pidState', pidState=ns(steeringAngleDesiredDeg=-6.5))),
    _msg('carState', 100, vEgo=21.5, steeringAngleDeg=-7.0, aEgo=1.18, vCruise=104.6, cruiseState=ns(speed=0.0),
         steeringPressed=True, gasPressed=False, brakePressed=False),
    _msg('qNarrowRoadEncodeIdx', 105, frameId=1, timestampEof=50_000_000),
  ]
  tr = q.read_track(msgs, 'seg--3')
  s = tr.at(60_000_000)
  assert s.alert == 'Changing Lanes' and s.experimental and s.steer_target == -6.5 and s.torque == -0.3
  assert round(s.v_ego * q.MS_TO_MPH) == 48 and s.wall is not None
  assert tr.frame_times == [1_000, 50_000_000]


def test_renders_the_video_with_the_panel_beside_it(tmp_path):
  import av
  src = _qcam(tmp_path / 'qcamera.ts')
  tr = q.Track(times=[0], samples=[q.Sample(v_ego=21.5, v_cruise=104.6, steer_actual=-7.0, steer_target=-6.5, torque=-0.3,
                                             accel_cmd=0.6, long_active=True, alert='Changing Lanes', experimental=True)],
               name='0000008f--9a85--3')
  out = tmp_path / 'out.mp4'
  assert q.render([(src, tr), (src, None)], out)
  with av.open(str(out)) as c:
    st = c.streams.video[0]
    frames = list(c.decode(st))
    k = q.VIDEO_SCALE  # the road, panel and header all VIDEO_SCALE larger (op-replay-clipper's proportions)
    vw, pw, hh = int(526 * k) // 2 * 2, int(q.PANEL_W * k) // 2 * 2, int(q.HEADER_H * k) // 2 * 2
    assert (st.codec_context.width, st.codec_context.height) == (vw + pw, int(330 * k) // 2 * 2 + hh)
    assert len(frames) == 80  # both minutes, one after the other
  img = frames[0].to_image()
  assert img.getpixel((vw + pw // 2, hh + int((28 + 34) * k))) != (0, 0, 0)  # the panel's wheel is drawn


def test_the_wheel_turns_left_for_a_left_angle():
  left = q.panel(330, q.Sample(steer_actual=45.0))
  r, cx, cy = 34, (q.PANEL_W - q.CONF_W) // 2, 30 + 34
  dot_left = (round(cx - (r + 3) * 0.7071), round(cy - (r + 3) * 0.7071))
  assert left.getpixel(dot_left) == q.WHITE  # the actual-angle dot moved up-left


def test_the_planned_path_is_drawn_on_the_road_ahead():
  import types
  import numpy as np
  from openpilot.selfdrive.dashcam import qcam_overlay as q
  t = np.array(q.T_IDXS)
  x = 15.0 * t
  c = np.polynomial.polynomial.polyfit(t, np.stack([x, 0 * x, 0 * x], 1), 4)  # straight ahead, fitted like modeld
  pts = q.path_points(types.SimpleNamespace(xCoefficients=c[:, 0], yCoefficients=c[:, 1], zCoefficients=c[:, 2]))
  assert abs(pts[-1][0] - 150) < 0.5 and abs(pts[-1][1]) < 0.05
  s = q.Sample(path=pts, rpy=(0.0, 0.0, 0.0))
  (far_x, far_y), = q.project(s, [(1000.0, 0.0, 0.0)], q.QCAM_SIZE)
  assert abs(far_x - 263) < 1 and abs(far_y - 165) < 1  # straight ahead, far away: the middle of the picture
  (near_x, near_y), = q.project(s, [(10.0, 0.0, s.height)], q.QCAM_SIZE)
  assert abs(near_x - 263) < 1 and near_y > 200  # the road just ahead: low in the picture
  img = q.video_overlay(q.QCAM_SIZE, s)
  assert img.getpixel((263, 300))[3] > 0 and img.getpixel((20, 300))[3] == 0  # the path in the middle, not the sides


def test_the_path_reddens_the_harder_openpilot_plans_to_brake():
  from openpilot.selfdrive.dashcam.qcam_overlay import path_color
  speed_up, hold, gentle, firm, hard = path_color(1.0), path_color(0.0), path_color(-0.5), path_color(-1.0), path_color(-2.5)
  assert speed_up == hold and hold[1] > hold[0] and hold[1] > hold[2]  # green, holding speed too
  assert gentle[0] > 200 and gentle[1] > 200 and gentle[2] < 80  # yellow
  assert firm[0] > 200 and 80 < firm[1] < 160  # orange
  assert hard[0] > 200 and hard[1] < 40 and hard[2] < 40  # red


def test_the_header_and_panel_draw_with_and_without_the_segments_info():
  from openpilot.selfdrive.dashcam import qcam_overlay as q
  s = q.Sample(wall=1764921669.0, blinker_r=True, accel_out=-0.85, dm_seen=True, dm_active=True, dm_face=True)
  info = dict(device='mici', car='HONDA_ACCORD_11G', dongle='6504a94602f1de53', remote='https://github.com/x/openpilot.git',
              branch='planted_steering2', commit='a806cbee0f', commit_date="'1796518261 2026-12-05 16:51:01 -0800'", dirty=False)
  assert q.header(876, s, '00000219--2ecf329963--3', 69.0, info).size == (876, q.HEADER_H)
  assert q.header(876, q.Sample(), 'x', 0.0).size == (876, q.HEADER_H)
  assert q.panel(330, s, 'ANGLE').size == (q.PANEL_W, 330)
  ys, xs, cols = q.video_frame(526, 330)
  assert len(ys) and (0, 0) in set(zip(ys.tolist(), xs.tolist()))  # the corners and the border are covered


def test_the_narrators_caption_and_stop_signs_come_from_its_log_and_are_drawn():
  import json
  ns = types.SimpleNamespace
  cap = json.dumps({'v': 1, 'title': 'Stop sign', 'sub': 'Stopping', 'accent': [230, 70, 60], 'stop_sign': True}).encode()
  off = json.dumps({'v': 1, 'title': '', 'sub': '', 'accent': [0, 0, 0], 'stop_sign': False}).encode()
  state = dict(vEgo=5.0, steeringAngleDeg=0.0, aEgo=0.0, vCruise=0.0, cruiseState=ns(speed=0.0), steeringPressed=False,
               gasPressed=False, brakePressed=False)
  m_cap, m_off = _msg('customReservedRawData0', 5, x=0), _msg('customReservedRawData0', 150, x=0)
  m_cap.customReservedRawData0, m_off.customReservedRawData0 = cap, off
  tr = q.read_track([m_cap, _msg('carState', 100, **state), m_off, _msg('carState', 200, **state)], 'seg--1')
  shown, gone = tr.at(100), tr.at(200)
  assert shown.caption == ('Stop sign', 'Stopping', (230, 70, 60)) and shown.stop_sign
  assert gone.caption == () and not gone.stop_sign
  with_box, without = q.video_overlay(q.QCAM_SIZE, shown), q.video_overlay(q.QCAM_SIZE, gone)
  yb = 330 - q.border(526) - int(330 * 0.03) - 5
  assert with_box.getpixel((263, yb))[3] > 0 and without.getpixel((263, yb))[3] == 0  # the box at the bottom
  x, y = q.QCAM_SIZE[0] - q.BORDER - 10 - int(330 * 0.105), q.BORDER + 10 + int(330 * 0.21) + 10 + int(330 * 0.09)
  assert with_box.getpixel((x, y))[:3] != (0, 0, 0) and without.getpixel((x, y))[3] == 0  # the stop sign pops up


def test_the_narrators_lines_come_from_its_log_and_become_a_sound_track():
  import json
  import numpy as np
  say = _msg('customReservedRawData0', 50, x=0)
  say.customReservedRawData0 = json.dumps({'v': 1, 'say': {'voice': 'ava', 'parts': ['Slowing down']}}).encode()
  tr = q.read_track([say], 'seg--1')
  assert tr.speech == [(50, 'ava', ['Slowing down'])] and tr.samples == []  # a line, not a caption

  class Player:  # stands in for soundd's NarrationPlayer: each line 0.5 s of a constant
    def build(self, voice, parts):
      if parts == ['missing']:
        raise OSError("no clip")
      return np.full(int(0.5 * q.AUDIO_RATE), 0.25 if parts == ['a'] else 0.5, np.float32)
  track = q.speech_track([(1.0, 'v', ['a']), (1.2, 'v', ['b']), (3.0, 'v', ['missing'])], 4.0, player=Player())
  r = q.AUDIO_RATE
  assert len(track) == 4 * r and track[int(0.5 * r)] == 0
  assert track[int(1.1 * r)] == 0.25 and track[int(1.3 * r)] == 0.5  # the second line cuts the first off, like soundd
  assert track[int(1.8 * r)] == 0 and not track[int(3.0 * r):].any()  # a missing clip is left out
  assert q.speech_track([], 4.0, player=Player()) is None


def test_the_clock_comes_only_from_the_gps_logged_in_the_drive():
  ns = types.SimpleNamespace
  state = dict(vEgo=5.0, steeringAngleDeg=0.0, aEgo=0.0, vCruise=0.0, cruiseState=ns(speed=0.0), steeringPressed=False,
               gasPressed=False, brakePressed=False)
  afternoon = 1796511600.0  # 2:20 PM: the GPS
  wrong = afternoon - 4 * 3600  # the comma's clock, not set yet
  clocks = _msg('clocks', 1_000_000_000, wallTimeNanos=int((wrong + 1.0) * 1e9))
  no_fix = _msg('gpsLocation', 2_000_000_000, hasFix=False, unixTimestampMillis=0)
  fix = _msg('gpsLocation', 30_000_000_000, hasFix=True, unixTimestampMillis=int((afternoon + 30.0) * 1000))
  tr = q.read_track([clocks, _msg('carState', 5_000_000_000, **state), no_fix, fix], 'r--2')
  assert abs(tr.at(5_000_000_000).wall - (afternoon + 5.0)) < 0.01  # before the fix too: the GPS's time
  only_clock = q.read_track([clocks, _msg('carState', 5_000_000_000, **state)], 'r--3')
  assert only_clock.at(5_000_000_000).wall is None  # no fix: no time shown (not the comma's clock)


def test_driver_monitoring_uses_openpilots_own_icon(tmp_path, monkeypatch):
  from PIL import Image
  for n in ('dm_background', 'dm_person', 'dm_cone'):
    im = Image.new('RGBA', (128, 128), (0, 0, 0, 0))
    im.paste((255, 255, 255, 255), (40, 40, 88, 88) if n != 'dm_cone' else (60, 0, 68, 40))  # the cone points up
    im.save(tmp_path / f'{n}.png')
  monkeypatch.setattr(q, 'DM_ICONS', tmp_path)
  q._dm_png.cache_clear()
  watching = q.Sample(dm_seen=True, dm_active=True, dm_face=True)
  icon = q.dm_icon(30, watching)
  assert icon is not None and icon.size == (60, 60)
  green = [px for px in icon.getdata() if px[3] > 200 and px[1] > 200 and px[0] < 60]
  assert green  # the cone, green while attentive
  distracted = q.dm_icon(30, q.Sample(dm_seen=True, dm_active=True, dm_face=True, dm_distracted=True))
  assert not [px for px in distracted.getdata() if px[3] > 200 and px[1] > 200 and px[0] < 60]  # orange now
  hands_only = q.dm_icon(30, q.Sample(dm_seen=True))
  assert max(px[3] for px in hands_only.getdata()) < 160  # faded ...
  assert not [px for px in hands_only.getdata() if px[1] > 2 * px[0] + 20]  # ... and no cone
  q._dm_png.cache_clear()
  monkeypatch.setattr(q, 'DM_ICONS', tmp_path / 'missing')
  assert q.dm_icon(30, watching) is None  # without the files: the drawn face
  q._dm_png.cache_clear()


def test_the_border_is_green_engaged_white_grey_on_override_and_dark_blue_off():
  ns = types.SimpleNamespace

  def cs(t, gas=False, steer=False):
    return _msg('carState', t, vEgo=20.0, steeringAngleDeg=0.0, aEgo=0.0, vCruise=100.0, cruiseState=ns(speed=0.0),
                steeringPressed=steer, gasPressed=gas, brakePressed=False)

  def cc(t, lat, lon):
    return _msg('carControl', t, actuators=ns(accel=0.0, torque=0.0), latActive=lat, longActive=lon)

  def sd(t, enabled, state):
    return _msg('selfdriveState', t, alertText1='', experimentalMode=False, enabled=enabled, state=state)
  ms = 1_000_000
  msgs = [cs(0),                                                  # off
          sd(10 * ms, True, 'enabled'), cc(10 * ms, True, True), cs(100 * ms),   # engaged
          sd(150 * ms, True, 'overriding'), cs(200 * ms, gas=True),              # the gas: override
          sd(250 * ms, True, 'enabled'), cs(300 * ms),                         # just after: still override (held)
          cs(800 * ms),                                                      # engaged again
          cs(900 * ms, steer=True),                                          # steering, lateral on: override
          sd(950 * ms, False, 'disabled'), cc(950 * ms, False, False), cs(2000 * ms)]  # off
  tr = q.read_track(msgs, 'seg--1')
  assert [s.status for s in tr.samples] == ['off', 'engaged', 'override', 'override', 'engaged', 'override', 'off']
  colours = {st: q.video_frame(526, 330, q.BORDER_COLORS[st])[2] for st in q.BORDER_COLORS}
  assert tuple(colours['engaged'][len(colours['engaged']) // 2]) in (q.BORDER_COLORS['engaged'], q.BG)
  assert any(tuple(c) == q.BORDER_COLORS['override'] for c in colours['override'])


def test_chill_mode_shows_the_steering_wheel_mark_where_experimental_shows_the_atom():
  chill = q.video_overlay((790, 496), q.Sample(experimental=False))
  exp = q.video_overlay((790, 496), q.Sample(experimental=True))
  r = int(496 * 0.105)
  m0 = q.border(790) + int(496 * 0.03)
  c = (790 - m0 - r, m0 + r)  # the mark's centre
  assert chill.getpixel(c)[3] > 200 and exp.getpixel(c)[3] > 200
  assert chill.getpixel(c)[:3] != exp.getpixel(c)[:3]


def test_the_frame_is_as_thick_for_its_size_as_op_replay_clipper_s():
  assert q.border(526) == q.BORDER and q.border(790) == 14
