#!/usr/bin/env python3
"""Black box: everything around every moment worth a look, for troubleshooting a drive (BLACKBOX.md).

Watches the drive 20 times a second and keeps the last PRE_S seconds. When something happens (a trigger, below) it
saves a clip: from PRE_S before to POST_S after the last trigger (at most MAX_S). Each clip is

  - written into the drive's own logs (the qlog, as a blackBox message), so it goes up to comma connect with the drive
    whenever the comma has internet, and comes with the "Ask AI" prompt's qlog links;
  - kept on the comma too: /data/media/0/blackbox/YYYY-MM-DD.jsonl, one clip a line, the last KEEP_DAYS days;
  - sent to Google Drive, one file a clip: Comma-Blackbox/YYYY-MM-DD/HH-MM-SS.json, with the dashcam's rclone sign-in
    and its "google drive" switch (BlindspotSmall). Clips wait in OUTBOX until there's internet (DriveSync).

Triggers: the driver takes over (gas, brake, a push on the wheel, disengaging), "Hey comma, mark that" (MARK_PATH), a
hard brake, a hard pull, a jerk of the wheel, Speed Lock starting or ending, openpilot stopping the car, an alert
asking the driver to act, the car ending up past the model's stop point, a wheel on a lane line without the turn
signal, and the steering held at its limit. Each kind at most once every COOLDOWN_S (a mark always counts).

Each clip also has road photos (the wide road camera, at the first trigger and at each takeover; they go to Google
Drive and stay on the comma in PHOTO_DIR, not in the qlog: too big), what the YOLO detector saw (stopsignd), and the
car's own radar objects (bus 1: the nearest one ahead, plus the raw slots, for decoding the rest later).

/dev/shm/blackbox.json tells the screen what it's doing (net_badge.py: the black box icon).

  python3 -m openpilot.selfdrive.blackbox.blackbox                 today's clips
  python3 -m openpilot.selfdrive.blackbox.blackbox 2026-12-14 3    clip 3 of that day in detail
  python3 -m openpilot.selfdrive.blackbox.blackbox qlog.zst        the clips in a qlog (from comma connect)
"""
import json
import os
import subprocess
import sys
import threading
import time
import zlib
from collections import deque
from pathlib import Path

OUT_DIR = Path('/data/media/0/blackbox')
OUTBOX = OUT_DIR / 'outbox'  # clips not in Google Drive yet: <day>/<time>.json
CRASH_DIR = OUT_DIR / 'crashes'  # any process's crash traceback (manager/process.py save_crash): <day>/<time>_<name>.txt
REMOTE_FOLDER = 'Comma-Blackbox'
SYNC_RETRY_S = 60.0
STATUS_PATH = Path('/dev/shm/blackbox.json')
MARK_PATH = Path('/dev/shm/blackbox_mark')  # the assistant writes the time here on "mark that"
SPEED_LOCK_PATH = Path('/dev/shm/speed_lock.json')
SPEED_LOCK_ENDED_PATH = Path('/dev/shm/speed_lock_ended.json')  # the planner ended it (a slowdown, a person ahead)
HZ = 20
PRE_S, POST_S, MAX_S = 10.0, 10.0, 60.0
KEEP_DAYS = 30
COOLDOWN_S = 15.0
MARKED_SHOW_S = 3.0  # s the icon shows amber after a mark
HARD_BRAKE, HARD_PULL = -2.5, 2.0  # m/s2
WHEEL_JERK_DPS, WHEEL_JERK_MPH = 150.0, 15.0  # deg/s on its own (no hands), above this speed
# A real push on the wheel, not hands resting on it: steeringPressed alone came on 237 times in 13 minutes of the
# Dec 13 drive (resting hands: under 0.3 s, torque 600-1000). A takeover lasts, is firm and turns the wheel; under
# PUSH_MPH it's hand-over-hand corners (the steer recorder's job). Torque in the Accord's own units (steeringTorque).
PUSH_S, PUSH_TORQUE, PUSH_DEG, PUSH_MPH = 1.0, 2000.0, 3.0, 20.0
STOP_MPH = 0.5
ACT_ALERTS = ('userPrompt', 'critical')
MPH = 2.23694
# Past the stop point: where the model planned to stop once that was within COMMIT_M; flagged when the car stops (or
# rolls on, the stop still planned) PAST_M beyond it. It's the model's point, not the painted line, which it can't see.
# The point drifts ahead a little as the car nears it (~2-3 m); a jump of more than RECOMMIT_M is a new stop (or none).
COMMIT_M, PAST_M, RECOMMIT_M, STOP_STALE_S = 15.0, 3.0, 8.0, 1.5
# A wheel on a lane line: the gap from the car's side to the line (the model's lane lines, when it's sure of them), with
# openpilot steering, no turn signal, no hands, above LANE_MPH, for LANE_S.
HALF_WIDTH = 0.93  # m: half the Accord's width (1.86 m)
LANE_PROB, LANE_MPH, LANE_S = 0.5, 25.0, 0.3
# The steering held at its limit (the most torque openpilot may use: not to be raised): SAT_S on end, no hands.
SAT_OUT, SAT_S, SAT_MPH = 0.98, 1.0, 15.0
TAKEOVERS = ('gas', 'brake', 'wheel push', 'disengaged')  # a photo at each
MAX_PHOTOS = 4
PHOTO_DIR = OUT_DIR / 'photos'  # <day>/<clip time>_<n>.jpg, the last KEEP_DAYS days
YOLO_STALE_S = 1.5  # stopsignd checks 2-4 frames a second; older than this: it isn't running
# The car's radar objects (Honda, CAN FD): bus 1, 64-byte slots at 0x062-0x080, 15 Hz. Bytes 6-7: distance (low 12
# bits, x 0.053 m) and status (top 4: 0 empty, 1 normal, 3 far, 7 close); 8-9: lateral ((v - 0x6000) x 0.01 m);
# 29: motion (2 moving, 0 stopped, 1 oncoming, 3/4 stopped-ish: likely); 35: maybe the kind (0-4, not decoded yet).
RADAR_BUS, RADAR_ADDRS = 1, frozenset(range(0x062, 0x082, 2))
RADAR_STALE_S, RADAR_LANE_M, RADAR_RAW_HZ = 0.3, 2.5, 5

COLS = ['t', 'mph', 'a', 'gas', 'brake', 'eng', 'lat', 'wheel', 'rate', 'drv', 'press', 'model_deg', 'target_deg', 'out',
        'model_a', 'sent_a', 'stop_x', 'min_v', 'lead_d', 'lead_v', 'set_mph', 'lock_mph', 'blink', 'lane_l', 'lane_r',
        'sat', 'yolo_stop', 'people', 'obj_d', 'obj_lat', 'obj_move', 'obj_kind', 'obj_n']
COL_HELP = {
  't': 's from the first trigger', 'mph': 'speed', 'a': "the car's acceleration (m/s2)", 'gas': 'gas pedal',
  'brake': 'brake pedal', 'eng': 'openpilot engaged', 'lat': 'openpilot steering', 'wheel': 'wheel angle (deg)',
  'rate': 'wheel rate (deg/s)', 'drv': "driver's torque on the wheel", 'press': 'driver pushing the wheel',
  'model_deg': "the model's wheel angle", 'target_deg': "the angle steered to (after Steer Hold's smoothing and holds)",
  'out': 'steering torque sent', 'model_a': 'what the model asked for (m/s2)',
  'sent_a': 'what was sent (with stop-line assist and Speed Lock)', 'stop_x': "the model's planned stop (m ahead)",
  'min_v': "the model's slowest planned speed (m/s)", 'lead_d': 'car ahead (m)', 'lead_v': "its speed (m/s)",
  'set_mph': 'set speed', 'lock_mph': 'Speed Lock holding (mph)', 'blink': 'turn signal (L/R)',
  'lane_l': 'gap from the car to the left lane line (m; 0 or less: on it)', 'lane_r': 'the same, right',
  'sat': 'steering at its limit', 'yolo_stop': 'stop sign seen by the YOLO detector (score %)',
  'people': 'YOLO: person 1, bicycle 2, motorcycle 4 ahead (added up)', 'obj_d': "car's radar: nearest object ahead (m)",
  'obj_lat': 'its side offset (m)', 'obj_move': 'its motion code (2 moving, 0 stopped, 1 oncoming)',
  'obj_kind': 'its kind code (not decoded yet)', 'obj_n': 'radar objects seen',
}


def _r(x, n: int = 2):
  return None if x is None else round(float(x), n)


class BlackBox:
  def __init__(self, out_dir: Path = OUT_DIR, context=dict, now_wall=time.time):
    self.out_dir = out_dir
    self.context = context  # -> {'model', 'experimental', 'gps', 'road', 'speed_limit_mph', ...}, at the first trigger
    self.now_wall = now_wall
    self.buf: deque[dict] = deque(maxlen=int(PRE_S * HZ))
    self.prev: dict | None = None
    self.last: dict[str, float] = {}
    self.clip: dict | None = None
    self.saved = 0
    self.push: dict | None = None  # the push on the wheel going on: start t, start wheel, peak torque, counted
    self.odo = 0.0  # m driven
    self.stop_at: float | None = None  # odo where the model planned to stop (once within COMMIT_M)
    self.stop_seen = 0.0
    self.lane_since: dict[str, float] = {}
    self.sat_since: float | None = None
    self.photo = lambda rel: None  # takes a road photo into PHOTO_DIR / rel (main(): the Photos thread)
    self.radar_raw = list  # the radar's raw slots now: [[addr, hex], ...] (main(): Radar)

  def _past_stop(self, p: dict, s: dict) -> float | None:
    """How far past the model's stop point the car ended up, once per stop (else None)."""
    self.odo += max(0.0, s['mph'] / MPH) * max(0.0, s['t'] - p['t'])
    if not s['eng'] or s['gas']:
      self.stop_at = None
      return None
    if s.get('stop_x') is not None and s['mph'] > 1.0:
      if s['stop_x'] <= COMMIT_M and (self.stop_at is None or self.odo + s['stop_x'] > self.stop_at + RECOMMIT_M):
        self.stop_at = self.odo + s['stop_x']
      if self.stop_at is not None:
        self.stop_seen = s['t']
    if self.stop_at is None:
      return None
    past = self.odo - self.stop_at
    if s['mph'] < STOP_MPH:  # stopped: judged once
      self.stop_at = None
      return past if past >= PAST_M else None
    if s['t'] - self.stop_seen > STOP_STALE_S:  # the stop isn't planned any more (a green light): not a miss
      self.stop_at = None
      return None
    if past >= PAST_M and s.get('stop_x') is not None:  # rolling on past it, the stop still planned
      self.stop_at = None
      return past
    return None

  def _on_line(self, s: dict) -> str | None:
    """'L' / 'R' once the car's side has been on that lane line for LANE_S (once until it leaves the line)."""
    hit = None
    for side in ('l', 'r'):
      gap = s.get('lane_' + side)
      if gap is not None and gap <= 0.0 and s['lat'] and not s.get('blink') and not s['press'] and s['mph'] >= LANE_MPH:
        since = self.lane_since.setdefault(side, s['t'])
        if since is not None and s['t'] - since >= LANE_S:
          hit = hit or side.upper()
          self.lane_since[side] = None
      else:
        self.lane_since.pop(side, None)
    return hit

  def _held_at_limit(self, s: dict) -> bool:
    """True once the steering has been at its limit for SAT_S (once until it comes off it)."""
    if not (s.get('sat') and s['lat'] and not s['press'] and s['mph'] >= SAT_MPH):
      self.sat_since = None
      return False
    if self.sat_since is None:
      self.sat_since = s['t']
    if s['t'] - self.sat_since >= SAT_S:
      self.sat_since = float('inf')
      return True
    return False

  def _push(self, s: dict) -> bool:
    """True once per push, when it turns out to be a real one (PUSH_*)."""
    if not (s['press'] and s['lat']):
      self.push = None
      return False
    drv, wheel = abs(s.get('drv') or 0.0), s.get('wheel') or 0.0
    if self.push is None:
      self.push = {'t': s['t'], 'wheel': wheel, 'peak': drv, 'moved': 0.0, 'counted': False}
    p = self.push
    p['peak'], p['moved'] = max(p['peak'], drv), max(p['moved'], abs(wheel - p['wheel']))
    if not p['counted'] and s['t'] - p['t'] >= PUSH_S and p['peak'] >= PUSH_TORQUE and p['moved'] >= PUSH_DEG \
       and s['mph'] >= PUSH_MPH:
      p['counted'] = True
      return True
    return False

  def triggers(self, p: dict, s: dict, marked: bool) -> list[str]:
    """What happened between two samples (p before s)."""
    out = ['mark'] if marked else []
    if p['eng']:
      if s['gas'] and not p['gas']:
        out.append('gas')
      if s['brake'] and not p['brake']:
        out.append('brake')
      if not s['eng']:
        out.append('disengaged')
      if s['mph'] < STOP_MPH <= p['mph']:
        out.append('stopped')
    if self._push(s):
      out.append('wheel push')
    if s['eng'] and not s['brake'] and s['a'] <= HARD_BRAKE < p['a']:
      out.append('hard brake')
    if s['eng'] and s['a'] >= HARD_PULL > p['a']:
      out.append('hard pull')
    if s['lat'] and not s['press'] and s['mph'] > WHEEL_JERK_MPH and abs(s['rate']) >= WHEEL_JERK_DPS > abs(p['rate']):
      out.append('wheel jerk')
    if (s['lock_mph'] is None) != (p['lock_mph'] is None):
      out.append('speed lock on' if s['lock_mph'] is not None else 'speed lock off')
    if s.get('alert') and s.get('alert_level') in ACT_ALERTS and s.get('alert') != p.get('alert'):
      out.append(f"alert: {s['alert']}")
    past = self._past_stop(p, s)
    if past is not None:
      out.append(f'past stop point ({past:.1f} m)')
    side = self._on_line(s)
    if side:
      out.append(f'on lane line ({side})')
    if self._held_at_limit(s):
      out.append('steering at limit')
    keep = []
    for k in out:
      kind = 'alert' if k.startswith('alert') else k.split(' (')[0]
      if k == 'mark' or s['t'] - self.last.get(kind, -1e9) >= COOLDOWN_S:
        self.last[kind] = s['t']
        keep.append(k)
    return keep

  def add(self, s: dict, marked: bool = False) -> dict | None:
    """One sample (t in s, plus the COLS, alert, alert_level); returns a clip when one is done."""
    hits = self.triggers(self.prev, s, marked) if self.prev is not None else (['mark'] if marked else [])
    self.prev = s
    self.buf.append(s)
    done = None
    if self.clip is not None:
      self.clip['samples'].append(s)
      self.clip['n'] += 1
      if self.clip['n'] % (HZ // RADAR_RAW_HZ) == 0:
        self._add_radar(s['t'])
    if hits:
      if self.clip is None:
        ctx = {}
        try:
          ctx = self.context() or {}
        except Exception:
          pass
        self.clip = {'t0': s['t'], 'wall': self.now_wall(), 'samples': list(self.buf), 'hits': [], 'ctx': ctx,
                     'photos': [], 'radar': [], 'n': 0}
        self._add_radar(s['t'])
        self._take_photo(s['t'])
      elif any(h in TAKEOVERS for h in hits):
        self._take_photo(s['t'])
      self.clip['hits'] += [(s['t'], h) for h in hits]
      self.clip['end'] = min(s['t'] + POST_S, self.clip['t0'] + MAX_S)
    if self.clip is not None and s['t'] >= self.clip['end']:
      done = self.finish()
    return done

  def _take_photo(self, t: float) -> None:
    c = self.clip
    if c is None or len(c['photos']) >= MAX_PHOTOS:
      return
    name = time.strftime('%H-%M-%S', time.localtime(c['wall'])) + f"_{len(c['photos']) + 1}.jpg"
    c['photos'].append([t, name])
    try:
      self.photo(time.strftime('%Y-%m-%d', time.localtime(c['wall'])) + '/' + name)
    except Exception:
      pass

  def _add_radar(self, t: float) -> None:
    try:
      slots = self.radar_raw()
    except Exception:
      slots = []
    if slots:
      self.clip['radar'].append([t, slots])

  def finish(self) -> dict | None:
    c, self.clip = self.clip, None
    if c is None:
      return None
    t0 = c['t0']
    rows = [[_r(x['t'] - t0)] + [x.get(k) for k in COLS[1:]] for x in c['samples']]
    out = {'v': 1, 'time': round(c['wall']), 'local': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(c['wall'])),
           'triggers': [[_r(t - t0), h] for t, h in c['hits']], 'ctx': c['ctx'], 'cols': COLS, 'rows': rows}
    if c.get('photos'):
      out['photos'] = [[_r(t - t0), n] for t, n in c['photos']]  # in PHOTO_DIR/<day>/ and Drive's <day>/
    if c.get('radar'):
      out['radar'] = [[_r(t - t0), sl] for t, sl in c['radar']]  # [[addr, 64 bytes hex], ...] RADAR_RAW_HZ a second
    return out

  @property
  def saving(self) -> bool:
    return self.clip is not None

  def save(self, clip: dict) -> None:
    try:
      self.out_dir.mkdir(parents=True, exist_ok=True)
      with open(self.out_dir / (clip['local'][:10] + '.jsonl'), 'a') as f:
        f.write(json.dumps(clip, separators=(',', ':')) + '\n')
      self.saved += 1
      prune(self.out_dir, self.now_wall())
    except OSError:
      pass


def _drive_on() -> bool:
  from openpilot.selfdrive.dashcam import small, upload
  return upload.configured() and small.enabled()


class DriveSync:
  """Clips to Google Drive: each one waits as a file in the outbox; rclone moves the outbox up (a clip leaves the
  outbox once it's in Drive), right after a clip and every SYNC_RETRY_S while any wait (no internet, it fails and tries
  again). Clips left from an earlier drive go up at the next start."""
  def __init__(self, outbox: Path = OUTBOX, enabled=_drive_on, run=subprocess.run, remote_folder: str = REMOTE_FOLDER,
               kinds: tuple[str, ...] = ('.json', '.jpg')):
    self.outbox, self.enabled, self.run = outbox, enabled, run
    self.remote_folder, self.kinds = remote_folder, kinds
    self.wake = threading.Event()

  def add(self, clip: dict) -> bool:
    """Puts the clip in the outbox (if Google Drive is on) and wakes the sender."""
    try:
      if not self.enabled():
        return False
      d = self.outbox / clip['local'][:10]
      d.mkdir(parents=True, exist_ok=True)
      (d / (clip['local'][11:].replace(':', '-') + '.json')).write_text(json.dumps(clip, separators=(',', ':')))
      self.wake.set()
      return True
    except Exception:
      return False

  def waiting(self) -> int:
    return sum(1 for f in self.outbox.glob('*/*') if f.suffix in self.kinds) if self.outbox.exists() else 0

  def send(self) -> bool:
    """One try: everything in the outbox up to Drive. True when nothing is left waiting."""
    if not self.waiting():
      return True
    try:
      if not self.enabled():
        return False
      from openpilot.selfdrive.dashcam import upload
      includes = [x for k in self.kinds for x in ('--include', f'*/*{k}')]
      cmd = [str(upload.RCLONE), 'move', str(self.outbox), f"{upload.REMOTE}:{self.remote_folder}", *includes,
             '--delete-empty-src-dirs', '--contimeout', '15s', '--timeout', '60s'] + upload._rclone_opts(upload.CONFIG)
      self.run(cmd, timeout=300, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
      pass
    return not self.waiting()

  def loop(self) -> None:
    while True:
      self.wake.wait(SYNC_RETRY_S)
      self.wake.clear()
      self.send()

  def start(self) -> None:
    threading.Thread(target=self.loop, daemon=True, name='blackbox-drive').start()
    self.wake.set()  # anything left from before


def prune(out_dir: Path, now: float, keep_days: int = KEEP_DAYS) -> None:
  """Delete the day files (and day photo folders) older than keep_days."""
  import shutil
  cutoff = time.strftime('%Y-%m-%d', time.localtime(now - keep_days * 86400))
  for f in out_dir.glob('????-??-??.jsonl'):
    if f.stem < cutoff:
      try:
        f.unlink()
      except OSError:
        pass
  for d in (out_dir / PHOTO_DIR.name).glob('????-??-??'):
    if d.name < cutoff:
      shutil.rmtree(d, ignore_errors=True)


def mark(path: Path = MARK_PATH) -> None:
  """Mark this moment (the assistant's "mark that")."""
  try:
    path.write_text(str(time.time()))
  except OSError:
    pass


def write_status(saving: bool, marked_until: float, path: Path = STATUS_PATH) -> None:
  try:
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps({'pid': os.getpid(), 'saving': saving, 'marked_until': marked_until}))
    tmp.replace(path)
  except OSError:
    pass


def pack(clip: dict) -> bytes:
  """The clip as it goes into the qlog (blackBox.data): zlib-compressed JSON."""
  return zlib.compress(json.dumps(clip, separators=(',', ':')).encode(), 9)


def unpack(data: bytes) -> dict:
  return json.loads(zlib.decompress(data))


def from_qlog(path: str) -> list[dict]:
  """The clips in a qlog / rlog (.zst or not). Needs this branch's cereal (blackBox is CustomReserved11 upstream)."""
  from openpilot.tools.lib.logreader import LogReader
  return [unpack(bytes(m.blackBox.data)) for m in LogReader(path) if m.which() == 'blackBox']


def load(day: str, out_dir: Path = OUT_DIR) -> list[dict]:
  try:
    return [json.loads(x) for x in (out_dir / f'{day}.jsonl').read_text().splitlines() if x.strip()]
  except (OSError, ValueError):
    return []


def report(clips: list[dict], n: int | None = None) -> str:
  if not clips:
    return 'no clips'
  if n is not None:
    c = clips[n - 1]
    out = [f"clip {n}: {c['local']}  " + ', '.join(f"{h} at {t:+.1f}s" for t, h in c['triggers']),
           '  ' + '  '.join(f"{k}={v}" for k, v in c['ctx'].items()),
           '  ' + ' '.join(f"{k:>7}" for k in c['cols'])]
    out += ['  ' + ' '.join(f"{'-' if v is None else v!s:>7}" for v in r) for r in c['rows'][::max(1, HZ // 4)]]
    return '\n'.join(out)
  return '\n'.join(f"{i:3d}  {c['local'][11:]}  " + ', '.join(h for _, h in c['triggers']) for i, c in enumerate(clips, 1))


def sample(sm, gps_service: str, lock_mph) -> dict:
  """One sample from the drive's messages."""
  import numpy as np
  cs, cc, ss, lp, md = sm['carState'], sm['carControl'], sm['selfdriveState'], sm['longitudinalPlan'], sm['modelV2']
  lcs = sm['controlsState'].lateralControlState
  pid = lcs.pidState if lcs.which() == 'pidState' else None
  lead = sm['radarState'].leadOne
  v, x = np.asarray(md.velocity.x), np.asarray(md.position.x)
  stop_x = min_v = None
  if v.size and v.size == x.size:
    idx = np.nonzero(v < 0.3)[0]
    stop_x = _r(x[idx[0]], 1) if idx.size else None
    min_v = _r(v.min())
  return {
    't': sm.logMonoTime['carState'] / 1e9, 'mph': _r(cs.vEgo * MPH, 1), 'a': _r(cs.aEgo), 'gas': int(cs.gasPressed),
    'brake': int(cs.brakePressed), 'eng': int(ss.enabled), 'lat': int(cc.latActive), 'wheel': _r(cs.steeringAngleDeg, 1),
    'rate': _r(cs.steeringRateDeg, 1), 'drv': _r(cs.steeringTorque, 0), 'press': int(cs.steeringPressed),
    'model_deg': _r(pid.steeringAngleDesiredDeg, 1) if pid is not None else None,
    'target_deg': _r(cs.steeringAngleDeg + pid.angleError, 1) if pid is not None else None,
    'out': _r(pid.output, 3) if pid is not None else None, 'model_a': _r(md.action.desiredAcceleration),
    'sent_a': _r(lp.aTarget), 'stop_x': stop_x, 'min_v': min_v,
    'lead_d': _r(lead.dRel, 1) if lead.present else None, 'lead_v': _r(lead.vLead, 1) if lead.present else None,
    'set_mph': _r(cs.vCruise / 1.609344, 0) if cs.vCruise > 0 else None, 'lock_mph': lock_mph,
    'blink': 'L' if cs.leftBlinker else 'R' if cs.rightBlinker else None,
    'alert': str(ss.alertText1) if ss.alertText1 else '', 'alert_level': str(ss.alertStatus),
    **lane_gaps(md), 'sat': int(pid is not None and abs(pid.output) >= SAT_OUT),
  }


def lane_gaps(md) -> dict:
  """The gap from each side of the car to its lane line, where the car is now (m; None when the model isn't sure)."""
  out: dict = {'lane_l': None, 'lane_r': None}
  try:
    lines, probs = md.laneLines, md.laneLineProbs
    if len(lines) >= 3 and len(probs) >= 3:
      for key, i, sign in (('lane_l', 1, -1.0), ('lane_r', 2, 1.0)):
        if probs[i] >= LANE_PROB and len(lines[i].y):
          out[key] = _r(sign * lines[i].y[0] - HALF_WIDTH)
  except (AttributeError, IndexError, TypeError):
    pass
  return out


class Yolo:
  """stopsignd's newest message (customReservedRawData2): (version, stop 0/1, score %, box height / 4, people flags)."""
  VERSION = 1

  def __init__(self):
    self.raw, self.t = b'', -1e9

  def feed(self, raw: bytes, t: float) -> None:
    if len(raw) >= 2 and raw[0] == self.VERSION:
      self.raw, self.t = bytes(raw), t

  def fields(self, t: float) -> dict:
    if t - self.t > YOLO_STALE_S:
      return {'yolo_stop': None, 'people': None}  # not running (the YoloStopSign switch is off)
    r = self.raw
    return {'yolo_stop': r[2] if r[1] == 1 and len(r) > 2 else 0, 'people': r[4] if len(r) > 4 else 0}


class Radar:
  """The car's radar object slots (RADAR_* above), the newest of each."""
  def __init__(self):
    self.slots: dict[int, tuple[float, bytes]] = {}

  def feed(self, frames, t: float) -> None:
    """frames: (address, bus, data) of one can message."""
    for addr, bus, dat in frames:
      if bus == RADAR_BUS and addr in RADAR_ADDRS and len(dat) >= 64:
        self.slots[addr] = (t, bytes(dat[:64]))

  def _live(self, t: float):
    for addr, (ts, d) in sorted(self.slots.items()):
      if t - ts <= RADAR_STALE_S and (d[6] | d[7] << 8) != 0:
        yield addr, d

  @staticmethod
  def decode(d: bytes) -> dict:
    dr = d[6] | d[7] << 8
    return {'d': round((dr & 0xFFF) * 0.053, 1), 'status': dr >> 12, 'lat': round(((d[8] | d[9] << 8) - 0x6000) * 0.01, 1),
            'move': d[29], 'kind': d[35]}

  def fields(self, t: float) -> dict:
    objs = [self.decode(d) for _, d in self._live(t)]
    ahead = [o for o in objs if abs(o['lat']) <= RADAR_LANE_M]
    o = min(ahead, key=lambda o: o['d']) if ahead else None
    return {'obj_d': o['d'] if o else None, 'obj_lat': o['lat'] if o else None, 'obj_move': o['move'] if o else None,
            'obj_kind': o['kind'] if o else None, 'obj_n': len(objs)}

  def raw(self, t: float) -> list:
    return [[addr, d.hex()] for addr, d in self._live(t)]


class Photos:
  """Road photos, taken in their own thread so the 20 Hz loop never waits: the wide road camera's newest frame, shrunk
  to 640x400, as a JPEG into PHOTO_DIR/<day>/, and the outbox's <day>/ too when Google Drive is on."""
  def __init__(self, drive: 'DriveSync | None' = None, photo_dir: Path = PHOTO_DIR):
    self.drive, self.photo_dir = drive, photo_dir
    self.todo: deque[str] = deque(maxlen=8)
    self.wake = threading.Event()

  def take(self, rel: str) -> None:
    self.todo.append(rel)
    self.wake.set()

  def save(self, rel: str, jpeg: bytes) -> None:
    to_drive = self.drive is not None and self.drive.enabled()
    for base in [self.photo_dir] + ([self.drive.outbox] if to_drive else []):
      p = base / rel
      p.parent.mkdir(parents=True, exist_ok=True)
      p.write_bytes(jpeg)
    if to_drive:
      self.drive.wake.set()

  def loop(self) -> None:
    import io
    from PIL import Image
    from msgq.visionipc import VisionIpcClient
    from openpilot.cereal.visionipc import VisionStreamType
    from openpilot.selfdrive.dashcam.stopsignd import FrameShrinker
    client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_WIDE_ROAD, True)
    shrink = FrameShrinker()
    while True:
      self.wake.wait()
      self.wake.clear()
      while self.todo:
        rel = self.todo.popleft()
        try:
          if not (client.is_connected() or client.connect(False)):
            continue
          buf = client.recv(timeout_ms=200)
          if buf is None:
            continue
          out = io.BytesIO()
          Image.fromarray(shrink(buf)).save(out, 'JPEG', quality=75)
          self.save(rel, out.getvalue())
        except Exception:
          pass

  def start(self) -> None:
    threading.Thread(target=self.loop, daemon=True, name='blackbox-photos').start()


def _lock_mph() -> float | None:
  try:
    d = json.loads(SPEED_LOCK_PATH.read_text())
    if not d.get('active'):
      return None
    try:
      if json.loads(SPEED_LOCK_ENDED_PATH.read_text()).get('since') == d.get('since'):
        return None  # card still has it, but the planner ended it: off (and on again if it comes back after a light)
    except (OSError, ValueError, AttributeError):
      pass
    return _r(d['kph'] / 1.609344, 0)
  except (OSError, ValueError, KeyError, TypeError):
    return None


def _mark_time() -> float:
  try:
    return MARK_PATH.stat().st_mtime
  except OSError:
    return 0.0


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.gps import get_gps_location_service
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.controls.lib.stop_recorder import _model_name
  params = Params()
  gps_service = get_gps_location_service(params)
  sm = messaging.SubMaster(['carState', 'carControl', 'controlsState', 'selfdriveState', 'longitudinalPlan', 'modelV2',
                            'radarState', 'liveMapDataSP', gps_service], poll='carState',
                           ignore_alive=['liveMapDataSP', gps_service])
  pm = messaging.PubMaster(['blackBox'])
  can_sock = messaging.sub_sock('can', conflate=False, timeout=0)
  yolo_sock = messaging.sub_sock('customReservedRawData2', conflate=True, timeout=0)
  radar, yolo = Radar(), Yolo()

  def context() -> dict:
    ctx: dict = {'model': _model_name(bool(getattr(sm['modelV2'], 'big', False))),
                 'experimental': params.get_bool('ExperimentalMode'), 'planted': params.get_bool('PlantedSteering'),
                 'stop_line_assist': params.get_bool('StopLineAssist')}
    g = sm[gps_service]
    if sm.recv_frame[gps_service] > 0 and g.hasFix:
      ctx['gps'] = [round(g.latitude, 5), round(g.longitude, 5)]
      ctx['heading'] = round(g.bearingDeg)
    if sm.recv_frame['liveMapDataSP'] > 0:
      m = sm['liveMapDataSP']
      if m.speedLimitValid:
        ctx['speed_limit_mph'] = round(m.speedLimit * MPH)
      if m.roadName:
        ctx['road'] = str(m.roadName)
    return ctx

  box = BlackBox(context=context)
  drive = DriveSync()
  drive.start()
  photos = Photos(drive)
  photos.start()
  box.photo = photos.take
  box.radar_raw = lambda: radar.raw(time.monotonic())
  n, lock, seen_mark, marked_until = 0, None, _mark_time(), 0.0
  write_status(False, 0.0)
  cloudlog.info("blackbox: started")
  while True:
    sm.update()
    n += 1
    try:
      now = time.monotonic()
      for m in messaging.drain_sock(can_sock):  # every message, so no radar slot is missed
        radar.feed(((f.address, f.src, f.dat) for f in m.can if f.src == RADAR_BUS and f.address in RADAR_ADDRS), now)
    except Exception as e:
      cloudlog.warning(f"blackbox: radar {e}")
    if n % (100 // HZ):
      continue
    try:
      m = messaging.recv_sock(yolo_sock)
      if m is not None:
        yolo.feed(bytes(m.customReservedRawData2), now)
      marked = False
      if n % 25 == 0:  # 4 times a second
        lock = _lock_mph()
        mt = _mark_time()
        if mt > seen_mark:
          seen_mark, marked, marked_until = mt, True, time.time() + MARKED_SHOW_S
      was = box.saving
      s = sample(sm, gps_service, lock)
      s.update(yolo.fields(now), **radar.fields(now))
      clip = box.add(s, marked)
      if clip is not None:
        msg = messaging.new_message('blackBox')
        msg.blackBox.data = pack(clip)
        pm.send('blackBox', msg)
        box.save(clip)
        drive.add(clip)
        cloudlog.event("blackbox: clip", triggers=[h for _, h in clip['triggers']])
      if marked or box.saving != was or n % 500 == 0:
        write_status(box.saving, marked_until)
    except Exception as e:
      cloudlog.warning(f"blackbox: {e}")


if __name__ == "__main__":
  a = sys.argv[1:]
  if a and a[0] == '--run':
    main()
  elif a and (a[0].endswith('.zst') or 'log' in a[0]):
    print(report(from_qlog(a[0]), int(a[1]) if len(a) > 1 else None))
  else:
    print(report(load(a[0] if a else time.strftime('%Y-%m-%d')), int(a[1]) if len(a) > 1 else None))
