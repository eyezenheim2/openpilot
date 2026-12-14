import math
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


def test_renders_the_video_with_the_cards_under_it(tmp_path):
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
    vw, vh = int(526 * q.VIDEO_SCALE) // 2 * 2, int(int(330 * q.VIDEO_SCALE) // 2 * 2 * q.DRIVE_KEEP) // 2 * 2  # hood trimmed
    assert (st.codec_context.width, st.codec_context.height) == ((vw + 2 * q.PAD) // 2 * 2,
                                                                  (q.PAD + vh + q.GAP + q.CARDS_H + q.PAD) // 2 * 2)
    assert len(frames) == 80  # both minutes, one after the other
  img = frames[0].to_image()
  card_y = q.PAD + vh + q.GAP
  assert max(img.getpixel((q.PAD + 80, card_y + 130))) > 150  # the steering card's wheel is drawn


def test_the_wheel_turns_left_for_a_left_angle():
  straight, left = q.steering_wheel(34, 0.0), q.steering_wheel(34, 45.0)
  assert straight.size == left.size == (68, 68) and list(straight.getdata()) != list(left.getdata())
  ring, cx, cy = 46, 30 + 46, (40 + q.CARDS_H - 1) // 2 + 4  # steering_card's ring round the wheel
  a = math.radians(247.5)  # half way along a 45 degree turn to the left, from the top
  px = (round(cx + ring * math.cos(a)), round(cy + ring * math.sin(a)))
  assert q.cards(1052, q.Sample(steer_actual=45.0)).getpixel(px) == q.WHITE  # the angle's arc, up and to the left
  assert q.cards(1052, q.Sample(steer_actual=0.0)).getpixel(px) != q.WHITE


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


def test_the_cards_draw_with_and_without_the_segments_info():
  s = q.Sample(wall=1764921669.0, blinker_r=True, accel_out=-0.85, dm_seen=True, dm_active=True, dm_face=True, des_lat=0.4,
               act_lat=0.3, torque=0.2, torque_out=0.18, stiffness=0.997, steer_ratio=16.91, confidence=0.29)
  info = {'device': 'mici', 'car': 'HONDA_ACCORD_11G', 'branch': 'planted_steering2', 'commit': 'a806cbee0f', 'steer': 'TORQUE'}
  assert q.cards(1052, s, '00000219--2ecf329963--3', info).size == (1052, q.CARDS_H)
  assert q.cards(1052, q.Sample()).size == (1052, q.CARDS_H)  # nothing known: dashes
  assert q.cards(1052, q.Sample(steer_target=3.0, steer_applied=2.5), 'x', {'steer': 'ANGLE'}).size == (1052, q.CARDS_H)
  ys, xs, cols = q.video_frame(526, 330)
  assert len(ys) and (0, 0) in set(zip(ys.tolist(), xs.tolist()))  # the corners and the border are covered
  thin = q.video_frame(1052, 660, q.BORDER_RGB, 5, 17)
  assert len(thin[0]) < len(q.video_frame(1052, 660)[0])  # the Drive video's frame is thinner than comma connect's


def test_reads_the_controllers_lateral_accel_the_learned_params_and_the_confidence():
  ns = types.SimpleNamespace
  state = dict(vEgo=5.0, steeringAngleDeg=0.0, aEgo=0.0, vCruise=0.0, cruiseState=ns(speed=0.0), steeringPressed=False,
               gasPressed=False, brakePressed=False)
  torque = ns(desiredLateralAccel=0.8, actualLateralAccel=0.6)
  msgs = [_msg('controlsState', 1, lateralControlState=ns(which=lambda: 'torqueState', torqueState=torque)),
          _msg('carOutput', 2, actuatorsOutput=ns(steeringAngleDeg=0.0, accel=-0.5, torque=0.25)),
          _msg('vehicleParameters', 3, stiffnessFactor=0.997, steerRatio=16.91),
          _msg('modelDataV2SP', 4, modelConfidence=0.29),
          _msg('carState', 10, **state),
          _msg('modelDataV2SP', 11, modelConfidence=-1.0),  # not logged by this model daemon
          _msg('carState', 20, **state)]
  tr = q.read_track(msgs, 'r--1')
  s = tr.at(10)
  assert (s.des_lat, s.act_lat, s.torque_out, s.stiffness, s.steer_ratio, s.confidence) == (0.8, 0.6, 0.25, 0.997, 16.91, 0.29)
  assert tr.at(20).confidence is None


def test_the_narrators_caption_and_stop_signs_come_from_its_log():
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
  m0 = q.border(526) + int(330 * 0.03)
  x, y = 526 - m0 - int(330 * 0.11), m0 + int(330 * 0.08)  # the top right, where a stop sign used to pop up
  assert with_box.getpixel((x, y))[3] == 0 and without.getpixel((x, y))[3] == 0  # no stop sign drawn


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


def test_the_clock_comes_from_gps_else_the_commas_own_clock():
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
  assert abs(only_clock.at(5_000_000_000).wall - (wrong + 5.0)) < 0.01  # no GPS fix at all: the comma's clock
  unset = q.read_track([_msg('clocks', 1_000_000_000, wallTimeNanos=10**18), _msg('carState', 5_000_000_000, **state)], 'r--4')
  assert unset.at(5_000_000_000).wall is None  # a clock still at 2001: not set yet, no time shown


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


def test_the_driver_icon_is_at_the_top_right_and_no_experimental_mark():
  w, h = 1052, 660
  m0 = q.border(w) + int(h * 0.03)
  r_dm = int(h * 0.11)
  cx = w - m0 - r_dm
  dm = q.Sample(dm_seen=True)
  assert q.video_overlay((w, h), dm).getpixel((cx, m0 + r_dm))[3] > 0  # the driver icon in the corner
  below = (cx, m0 + 2 * r_dm + int(h * 0.025) + int(h * 0.07))  # where the Experimental atom used to be
  assert q.video_overlay((w, h), q.Sample(dm_seen=True, experimental=True)).getpixel(below)[3] == 0
  assert list(q.video_overlay((w, h), dm).getdata()) == list(q.video_overlay((w, h), q.Sample(dm_seen=True, experimental=True)).getdata())


def test_the_frame_is_as_thick_for_its_size_as_op_replay_clipper_s():
  assert q.border(526) == q.BORDER and q.border(790) == 14


def test_without_its_files_the_driver_icon_is_drawn_like_openpilots():
  up_right = q.drawn_dm_icon(60, True, False, False, 60)  # the cone up and to the right, green
  rim = up_right.getpixel((round(60 + 41 * math.cos(math.radians(60))), round(60 - 41 * math.sin(math.radians(60)))))
  assert rim[1] > 150 and rim[0] < 100 and rim[3] > 200
  assert up_right.getpixel((60, 48))[:3] == up_right.getpixel((60, 80))[:3] != (0, 0, 0)  # the head and shoulders, grey
  distracted = q.drawn_dm_icon(60, True, True, False, 60)
  assert distracted.getpixel((60, 48))[0] > 200 and distracted.getpixel((60, 48))[2] < 60  # orange
  hands_only = q.drawn_dm_icon(60, False, False, True, 60)
  assert hands_only.getpixel((60, 48))[3] < 160  # faded, no cone


def test_connect_gets_the_drive_videos_layout_at_a_lower_resolution():
  drive, connect = q.Layout(q.QCAM_SIZE), q.Layout(q.QCAM_SIZE, q.CONNECT_SCALE)
  assert (drive.W, drive.H) == (1080, 790)
  assert (connect.vw, connect.full_h) == q.QCAM_SIZE  # connect's road at the qcamera's own pixels
  assert connect.W < drive.W and connect.H < drive.H and connect.vh < connect.full_h  # smaller, hood trimmed too
  s = q.Sample(v_ego=20.0, status='engaged', confidence=0.8)
  for lay in (drive, connect):
    img = lay.frame(np.full((lay.full_h, lay.vw, 3), 90, np.uint8), s, 'r--1', {'steer': 'TORQUE'})
    assert img.shape == (lay.H, lay.W, 3)
    assert img[lay.cy + lay.cards_h // 2, lay.pad + lay.vw // 2].tolist() != list(q.BG)  # the cards are drawn
    assert img[lay.pad, lay.pad + lay.vw // 2].tolist() == list(q.BORDER_COLORS['engaged'])  # the frame, green


def test_pid_steering_gets_its_lateral_accel_from_the_curvature():
  ns = types.SimpleNamespace
  state = {'vEgo': 20.0, 'steeringAngleDeg': 0.0, 'aEgo': 0.0, 'vCruise': 0.0, 'cruiseState': ns(speed=0.0), 'steeringPressed': False,
           'gasPressed': False, 'brakePressed': False}
  pid = ns(steeringAngleDesiredDeg=4.0)  # the Accord: pidState, no lateral accel in it
  msgs = [_msg('carState', 1, **state),
          _msg('controlsState', 2, lateralControlState=ns(which=lambda: 'pidState', pidState=pid), desiredCurvature=0.002, curvature=0.0015),
          _msg('carState', 3, **state)]
  s = q.read_track(msgs, 'r--1').at(3)
  assert abs(s.des_lat - 0.8) < 1e-6 and abs(s.act_lat - 0.6) < 1e-6 and s.steer_target == 4.0  # 0.002 * 20^2, 0.0015 * 20^2


def test_a_minute_starts_with_its_slower_values_not_dashes():
  ns = types.SimpleNamespace
  state = {'vEgo': 10.0, 'steeringAngleDeg': 0.0, 'aEgo': 0.0, 'vCruise': 0.0, 'cruiseState': ns(speed=0.0),
           'steeringPressed': False, 'gasPressed': False, 'brakePressed': False}
  msgs = [_msg('carState', 1, **state),  # the minute's first sample: nothing slower has come yet
          _msg('carState', 2, **state),
          _msg('vehicleParameters', 3, stiffnessFactor=0.997, steerRatio=16.6),
          _msg('modelDataV2SP', 4, modelConfidence=0.3),
          _msg('carState', 5, **state),
          _msg('vehicleParameters', 6, stiffnessFactor=1.001, steerRatio=16.5),
          _msg('carState', 7, **state)]
  tr = q.read_track(msgs, 'r--1')
  assert [(s.stiffness, s.steer_ratio, s.confidence) for s in tr.samples] == [
    (0.997, 16.6, 0.3), (0.997, 16.6, 0.3), (0.997, 16.6, 0.3), (1.001, 16.5, 0.3)]  # no "--" at the start
  assert q.read_track([_msg('carState', 1, **state)], 'r--2').samples[0].stiffness is None  # none in the minute: "--"


def test_a_speed_lock_turns_the_frame_purple_in_both_videos():
  import json
  ns = types.SimpleNamespace
  state = {'vEgo': 30.0, 'steeringAngleDeg': 0.0, 'aEgo': 0.0, 'vCruise': 0.0, 'cruiseState': ns(speed=0.0), 'steeringPressed': False,
           'gasPressed': False, 'brakePressed': False}
  logs = []
  for t, lock in ((5, 1.0), (150, 0.4), (250, 0.0)):
    m = _msg('customReservedRawData0', t, x=0)
    m.customReservedRawData0 = json.dumps({'v': 1, 'title': '', 'sub': '', 'accent': [0, 0, 0], 'stop_sign': False, 'lock': lock}).encode()
    logs.append(m)
  old = _msg('customReservedRawData0', 350, x=0)  # a log from before the speed lock was logged: no lock
  old.customReservedRawData0 = json.dumps({'v': 1, 'title': '', 'sub': '', 'accent': [0, 0, 0], 'stop_sign': False}).encode()
  tr = q.read_track([logs[0], _msg('carState', 100, **state), logs[1], _msg('carState', 200, **state), logs[2],
                     _msg('carState', 300, **state), old, _msg('carState', 400, **state)], 'seg--1')
  assert [tr.at(t).lock for t in (100, 200, 300, 400)] == [1.0, 0.4, 0.0, 0.0]
  green = q.BORDER_COLORS['engaged']
  # two rings while locked: openpilot's state inside, the speed lock's purple outside
  assert q.frame_rgb(q.Sample(status='engaged', lock=1.0)) == (green, q.SPEED_LOCK_RGB)
  inner, dim = q.frame_rgb(q.Sample(status='engaged', lock=0.4))
  assert inner == green and dim not in (q.BG, q.SPEED_LOCK_RGB) and dim[2] > q.BG[2]  # dimmer: a car ahead holds you under it
  assert q.frame_rgb(q.Sample(status='engaged', lock=0.0)) == (green, None)  # no lock: one ring, as before
  for st in ('override', 'off'):  # purple only while engaged, like the screen
    assert q.frame_rgb(q.Sample(status=st, lock=1.0)) == (q.BORDER_COLORS[st], None)
  # drawn: the purple ring outside the green one, in the same thickness as the plain frame
  one = q.video_frame(526, 330, green)
  two = q.video_frame(526, 330, green, None, None, q.SPEED_LOCK_RGB)
  cols = {tuple(c) for c in two[2]}
  assert q.SPEED_LOCK_RGB in cols and green in cols
  row = [(x, tuple(c)) for y, x, c in zip(*two, strict=True) if y == 165]
  left = [c for x, c in sorted(row) if x < 2 * q.border(526) + 4]
  assert left[0] == q.SPEED_LOCK_RGB and left[-1] == green and q.BG in left  # outside purple, a dark line, inside green
  assert len(two[0]) > len(one[0])  # two rings: thicker than the plain frame while locked
  s = q.Sample(v_ego=30.0, status='engaged', lock=1.0)
  for lay in (q.Layout(q.QCAM_SIZE), q.Layout(q.QCAM_SIZE, q.CONNECT_SCALE)):  # the Drive video and comma connect's
    img = lay.frame(np.full((lay.full_h, lay.vw, 3), 90, np.uint8), s, 'r--1', {'steer': 'TORQUE'})
    assert img[lay.pad, lay.pad + lay.vw // 2].tolist() == list(q.SPEED_LOCK_RGB)
