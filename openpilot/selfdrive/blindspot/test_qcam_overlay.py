import types
from fractions import Fraction

import numpy as np

from openpilot.selfdrive.blindspot import qcam_overlay as q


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
    assert (st.codec_context.width, st.codec_context.height) == (526 + q.PANEL_W, 330 + q.HEADER_H)
    assert len(frames) == 80  # both minutes, one after the other
  img = frames[0].to_image()
  assert img.getpixel((526 + q.PANEL_W // 2, q.HEADER_H + 28 + 34)) != (0, 0, 0)  # the panel's wheel is drawn


def test_the_wheel_turns_left_for_a_left_angle():
  left = q.panel(330, q.Sample(steer_actual=45.0))
  r, cx, cy = 34, (q.PANEL_W - q.CONF_W) // 2, 30 + 34
  dot_left = (round(cx - (r + 3) * 0.7071), round(cy - (r + 3) * 0.7071))
  assert left.getpixel(dot_left) == q.WHITE  # the actual-angle dot moved up-left


def test_the_model_being_tested_is_named_from_the_segments_params():
  from openpilot.selfdrive.blindspot.qcam_overlay import model_name
  small = b'{"displayName": "North Nevada v3 (NNV3)", "internalName": "nnv3"}'
  assert model_name({'ModelManager_ActiveBundle': small}) == 'North Nevada v3 (NNV3)'
  assert model_name({'ModelManager_ActiveBundle': small, 'ChestnutActive': b'1'}).endswith('(Default)')  # big slot empty
  assert model_name({}).endswith('(Default)')


def test_the_planned_path_is_drawn_on_the_road_ahead():
  import types
  import numpy as np
  from openpilot.selfdrive.blindspot import qcam_overlay as q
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
  from openpilot.selfdrive.blindspot.qcam_overlay import path_color
  speed_up, hold, brake, hard = path_color(1.0), path_color(0.0), path_color(-1.0), path_color(-2.5)
  assert speed_up[1] > speed_up[0] and speed_up[1] > speed_up[2]  # green
  assert min(hold) > 230  # holding speed: nearly white
  assert brake[0] > brake[1] and hard[0] > hard[1] and hard[1] < brake[1]  # red, deeper the harder


def test_the_header_and_panel_draw_with_and_without_the_segments_info():
  from openpilot.selfdrive.blindspot import qcam_overlay as q
  s = q.Sample(wall=1764921669.0, blinker_r=True, accel_out=-0.85, dm_seen=True, dm_active=True, dm_face=True)
  info = dict(device='mici', car='HONDA_ACCORD_11G', dongle='6504a94602f1de53', remote='https://github.com/x/openpilot.git',
              branch='planted_steering2', commit='a806cbee0f', commit_date="'2026-12-05 09:05:00 -0800'", dirty=False)
  assert q.header(876, s, '00000219--2ecf329963--3', 69.0, 'North Nevada v3 (NNV3)', info).size == (876, q.HEADER_H)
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
  assert with_box.getpixel((263, q.BORDER + 10))[3] > 0 and without.getpixel((263, q.BORDER + 10))[3] == 0  # the box on top
  x, y = q.QCAM_SIZE[0] - q.BORDER - 10 - int(330 * 0.105), q.BORDER + 10 + int(330 * 0.21) + 10 + int(330 * 0.09)
  assert with_box.getpixel((x, y))[:3] != (0, 0, 0) and without.getpixel((x, y))[3] == 0  # the stop sign pops up


def test_the_big_model_is_named_while_it_drives_though_it_loads_after_the_drive_starts():
  ns = types.SimpleNamespace
  small = b'{"displayName": "North Nevada v3 (NNV3)"}'
  init = _msg('initData', 1, params=ns(entries=[ns(key='ModelManager_ActiveBundle', value=small)]), deviceType='mici',
              dongleId='d', gitRemote='r', gitBranch='b', gitCommit='c', gitCommitDate='', dirty=False)
  poly = ns(xCoefficients=[], yCoefficients=[], zCoefficients=[])
  state = dict(vEgo=5.0, steeringAngleDeg=0.0, aEgo=0.0, vCruise=0.0, cruiseState=ns(speed=0.0), steeringPressed=False,
               gasPressed=False, brakePressed=False)
  tr = q.read_track([init, _msg('drivingModelData', 5, path=poly, big=False), _msg('carState', 10, **state),
                     _msg('drivingModelData', 50, path=poly, big=True), _msg('carState', 60, **state)], 'seg--0')
  assert tr.model_at(tr.at(10)) == 'North Nevada v3 (NNV3)'
  assert tr.model_at(tr.at(60)).startswith('Fairy Tale')  # the big slot is empty: its Default
