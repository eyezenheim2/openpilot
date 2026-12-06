#!/usr/bin/env python3
"""Tap recorder: knock on the comma anywhere (on the wall socket in the house, or in the car) and see what knockd sees.

  python3 -m openpilot.selfdrive.locationd.knock_rec              record until Ctrl+C
  python3 -m openpilot.selfdrive.locationd.knock_rec FILE.csv     play a recording back through the knock detector

Every reading goes to /data/media/0/knock_rec/knock_<time>.csv (t s, ax ay az m/s^2, dev g). Live, it prints each
knock (how hard, how long) and whether two in a row make a double knock, the way knockd counts them (it doesn't
flip the battery icon). If one doesn't count, it says why. Ctrl+C prints a summary to paste back.

Offroad sensord isn't running, so it reads the accelerometer itself (I2C, 104 Hz, as shake_calibd does); onroad
it listens to sensord's accelerometer messages.
"""
import csv
import sys
import time
from datetime import datetime
from pathlib import Path

from openpilot.selfdrive.locationd.knockd import G, KNOCK_G, KNOCK_GAP_S, KNOCK_MAX_S, QUIET_AFTER_S, QUIET_G, KnockDetector

OUT_DIR = Path('/data/media/0/knock_rec')
RATE_HZ = 104.0
LIGHT_G = 0.12  # g: a tap at least this hard but under KNOCK_G is shown as too light
STALE_S = 1.5 / RATE_HZ  # no new reading flagged this long (shake_calibd read it first): read it anyway


class Taps:
  """Knocks and double knocks from a stream of readings, for printing."""
  def __init__(self, out=print):
    self.det = KnockDetector()
    self.out = out
    self.knocks: list[tuple[float, float, float]] = []  # (t, peak g, ms)
    self.doubles: list[float] = []
    self.rejects: list[str] = []
    self.noise: list[float] = []  # dev between knocks
    self._start: float | None = None
    self._peak = 0.0
    self._light: float | None = None  # a tap under KNOCK_G being read now
    self._light_peak = 0.0
    self.light = 0
    self._why_t = -1e9
    self._open: float | None = None  # last knock, not yet part of a double knock or turned down
    self.t0: float | None = None

  def update(self, t: float, ax: float, ay: float, az: float) -> float:
    if self.t0 is None:
      self.t0 = t
    double = self.det.update(t, ax, ay, az)
    dev = self.det.dev
    rel = t - self.t0
    if dev >= KNOCK_G:
      if self._start is None:
        self._start, self._peak = t, 0.0
      self._peak = max(self._peak, dev)
    elif self._start is not None:
      ms = (t - self._start) * 1000
      self.knocks.append((rel, self._peak, ms))
      long = ms > KNOCK_MAX_S * 1000 + 1000 / RATE_HZ
      self.out(f"{rel:7.2f} s  knock {self._peak:.2f} g, {ms:.0f} ms{'  (too long: counts as a bump)' if long else ''}")
      self._start = None
      self._open = rel
    else:
      self.noise.append(dev)
    if LIGHT_G <= dev < KNOCK_G and self._start is None:
      if self._light is None:
        self._light, self._light_peak = t, 0.0
      self._light_peak = max(self._light_peak, dev)
    elif self._light is not None:
      if dev < LIGHT_G and t - self._light <= 0.1:
        self.light += 1
        self.out(f"{rel:7.2f} s  light tap {self._light_peak:.2f} g (a knock counts from {KNOCK_G} g)")
      self._light = None
    # a reset just now, within a couple of seconds of a knock: say why it didn't count
    if self.det.why_t != self._why_t and self.det.why and self.knocks and rel - self.knocks[-1][0] < 2.0:
      self._reject(rel, self.det.why)
    self._why_t = self.det.why_t
    if double:
      self.doubles.append(rel)
      self.out(f"{rel:7.2f} s  >>> DOUBLE KNOCK (knockd would flip the battery icon)")
      self._open = None
    elif self._open is not None and rel - self._open > KNOCK_GAP_S[1] + QUIET_AFTER_S + 0.2:
      self._reject(rel, f"one knock only (the second has to come {KNOCK_GAP_S[0]}-{KNOCK_GAP_S[1]} s after the first)")
    return dev

  def _reject(self, rel: float, why: str) -> None:
    self.rejects.append(why)
    self.out(f"{rel:7.2f} s     not a double knock: {why}")
    self._open = None

  def summary(self) -> str:
    n = sorted(self.noise)
    quiet = n[int(0.95 * (len(n) - 1))] if n else 0.0
    peaks = sorted(p for _, p, _ in self.knocks)
    lines = [
      f"knocks: {len(self.knocks)}, double knocks: {len(self.doubles)}, light taps: {self.light}",
      f"knock strength: {peaks[0]:.2f}-{peaks[-1]:.2f} g (counts from {KNOCK_G} g)" if peaks else
      f"no knocks reached {KNOCK_G} g",
      f"steady comma, 95% of the time under {quiet:.3f} g (steady means under {QUIET_G} g)",
    ]
    if self.rejects:
      counts: dict[str, int] = {}
      for r in self.rejects:
        counts[r] = counts.get(r, 0) + 1
      lines.append("didn't count: " + "; ".join(f"{r} x{c}" for r, c in counts.items()))
    return "\n".join(lines)


def i2c_readings():
  from openpilot.system.sensord.sensors.lsm6ds3_accel import LSM6DS3_Accel
  s = LSM6DS3_Accel(1)
  s.init()
  scale = G * 2.0 / (1 << 15)
  last = time.monotonic()
  while True:
    now = time.monotonic()
    ready = s.read(s.LSM6DS3_ACCEL_I2C_REG_STAT_REG, 1)[0] & s.LSM6DS3_ACCEL_DRDY_XLDA
    if ready or now - last > STALE_S:
      b = s.read(s.LSM6DS3_ACCEL_I2C_REG_OUTX_L_XL, 6)
      last = now
      yield now, s.parse_16bit(b[0], b[1]) * scale, s.parse_16bit(b[2], b[3]) * scale, s.parse_16bit(b[4], b[5]) * scale
    time.sleep(0.001)


def sensord_readings(sock):
  import openpilot.cereal.messaging as messaging
  while True:
    for msg in messaging.drain_sock(sock, wait_for_one=True):
      v = msg.accelerometer.acceleration.v
      if len(v) >= 3:
        yield msg.accelerometer.timestamp * 1e-9, v[0], v[1], v[2]


def readings():
  try:
    import openpilot.cereal.messaging as messaging
    sock = messaging.sub_sock('accelerometer', timeout=1500)
    if messaging.recv_one(sock) is not None:
      print("onroad: reading sensord's accelerometer")
      return sensord_readings(sock)
  except Exception:
    pass
  print("offroad: reading the accelerometer directly")
  return i2c_readings()


def record() -> None:
  OUT_DIR.mkdir(parents=True, exist_ok=True)
  path = OUT_DIR / f"knock_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
  taps = Taps()
  print(f"recording to {path}\nwait 2 s, then knock (two knocks like on a door: knock-knock). Ctrl+C to stop.\n")
  with open(path, 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['t', 'ax', 'ay', 'az', 'dev_g'])
    try:
      for t, ax, ay, az in readings():
        dev = taps.update(t, ax, ay, az)
        w.writerow([f"{t:.4f}", f"{ax:.4f}", f"{ay:.4f}", f"{az:.4f}", f"{dev:.4f}"])
    except KeyboardInterrupt:
      pass
  print(f"\n{taps.summary()}\nsaved {path}")


def replay(path: str) -> None:
  taps = Taps()
  with open(path) as f:
    for row in csv.DictReader(f):
      taps.update(float(row['t']), float(row['ax']), float(row['ay']), float(row['az']))
  print(f"\n{taps.summary()}")


if __name__ == "__main__":
  if len(sys.argv) > 1:
    replay(sys.argv[1])
  else:
    record()
