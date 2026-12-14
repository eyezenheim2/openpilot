#!/usr/bin/env python3
"""Scroll wheel recorder: find which CAN message the steering wheel's LEFT scroll wheel sends, for a future toggle.

The Accord's left thumb wheel (roll up, roll down, press) isn't in opendbc's Honda DBC, and on Hondas the steering
wheel's audio controls may only be on the body bus, which the comma might not see. This records everything the comma
sees on CAN and finds the bytes that change in bursts, the way a thumb wheel does. (A whole drive can't tell it: Dec 14
route 175 had 396 rarely-changing bytes, and SCM_BUTTONS' unnamed byte 1 stayed 0; it takes knowing when it moved.)

  python3 -m openpilot.selfdrive.car.scroll_rec            record until Ctrl+C (or SECONDS_LIMIT=60), then list candidates
  python3 -m openpilot.selfdrive.car.scroll_rec FILE.jsonl  list the candidates in a recording again

With the car on (pandad running), parked: start it, wait ~5 s, roll the left wheel UP 5 clicks (a second apart),
wait ~5 s, roll it DOWN 5 clicks, wait ~5 s, PRESS it 3 times, wait ~5 s, Ctrl+C. The wheel's byte shows three bursts
at those times (5, 5 and 3 changes); a byte that changes all the time (a counter, a checksum) is left out.

Only frames whose data changed are kept: /data/media/0/scroll_rec/scroll_<time>.jsonl, one line a frame
{"t": s, "bus": n, "addr": n, "dat": hex}, and a first line {"frames": {"bus:addr": count}} written at the end.
"""
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

OUT_DIR = Path('/data/media/0/scroll_rec')
BUSY_SHARE = 0.3  # a byte changing in more than this share of its message's frames is a counter or a checksum
MIN_CHANGES, MAX_CHANGES = 2, 80  # a thumb wheel: a few changes, not a constantly moving signal
BURST_GAP_S = 2.0  # changes this far apart start a new burst
TOP = 12


def bursts(times: list[float], gap: float = BURST_GAP_S) -> list[list[float]]:
  out: list[list[float]] = []
  for t in sorted(times):
    if out and t - out[-1][-1] <= gap:
      out[-1].append(t)
    else:
      out.append([t])
  return out


def candidates(frames: list[dict], counts: dict[tuple[int, int], int]) -> list[dict]:
  """The bytes that change rarely and in bursts: [{bus, addr, byte, changes, bursts: [(start s, n, values)]}],
  most burst-like first. frames: changed frames in time order (t, bus, addr, dat bytes); counts: every frame seen."""
  last: dict[tuple[int, int], bytes] = {}
  changes: dict[tuple[int, int, int], list[tuple[float, int]]] = defaultdict(list)
  t0 = frames[0]['t'] if frames else 0.0
  for f in frames:
    key = (f['bus'], f['addr'])
    prev = last.get(key)
    if prev is not None:
      for i in range(min(len(prev), len(f['dat']))):
        if prev[i] != f['dat'][i]:
          changes[key + (i,)].append((f['t'] - t0, f['dat'][i]))
    last[key] = f['dat']
  out = []
  for (bus, addr, i), ch in changes.items():
    n_frames = max(counts.get((bus, addr), len(ch)), 1)
    if not (MIN_CHANGES <= len(ch) <= MAX_CHANGES) or len(ch) > BUSY_SHARE * n_frames:
      continue
    bs = bursts([t for t, _ in ch])
    vals = dict(ch)
    out.append({'bus': bus, 'addr': addr, 'byte': i, 'changes': len(ch),
                'bursts': [(round(b[0], 1), len(b), sorted({vals[t] for t in b})) for b in bs]})
  # most burst-like: several bursts, few changes each, the fewest changes overall
  out.sort(key=lambda c: (-min(len(c['bursts']), 4), c['changes']))
  return out


def report(cands: list[dict], out=print) -> None:
  if not cands:
    out("Nothing changed in bursts: the left wheel isn't on a bus the comma sees (or it wasn't moved).")
    return
  out(f"{len(cands)} candidate byte(s); the wheel's shows one burst per thing you did (up, down, press):")
  for c in cands[:TOP]:
    b = '  '.join(f"{s:5.1f}s x{n} {[hex(v) for v in vals][:4]}" for s, n, vals in c['bursts'][:5])
    out(f"  bus {c['bus']}  0x{c['addr']:X}  byte {c['byte']}  ({c['changes']} changes): {b}")


def load(path: Path) -> tuple[list[dict], dict]:
  frames, counts = [], {}
  for line in open(path):
    d = json.loads(line)
    if 'frames' in d:
      counts = {tuple(int(x) for x in k.split(':')): n for k, n in d['frames'].items()}
    else:
      frames.append({'t': d['t'], 'bus': d['bus'], 'addr': d['addr'], 'dat': bytes.fromhex(d['dat'])})
  return frames, counts


def record(seconds: float | None = None) -> Path:
  import openpilot.cereal.messaging as messaging
  OUT_DIR.mkdir(parents=True, exist_ok=True)
  path = OUT_DIR / f"scroll_{datetime.now():%Y-%m-%d_%H-%M-%S}.jsonl"
  sock = messaging.sub_sock('can', timeout=100)
  last: dict[tuple[int, int], bytes] = {}
  counts: dict[tuple[int, int], int] = defaultdict(int)
  lines = []
  start = time.monotonic()
  print(f"Recording CAN to {path}. Wait ~5 s, roll the LEFT wheel UP 5 clicks, wait, DOWN 5 clicks, wait, PRESS 3 times,"
        " wait, then Ctrl+C.")
  try:
    while seconds is None or time.monotonic() - start < seconds:
      for msg in messaging.drain_sock(sock, wait_for_one=True):
        t = msg.logMonoTime / 1e9
        for c in msg.can:
          key = (c.src, c.address)
          counts[key] += 1
          dat = bytes(c.dat)
          if last.get(key) != dat:
            last[key] = dat
            lines.append(json.dumps({'t': round(t, 3), 'bus': c.src, 'addr': c.address, 'dat': dat.hex()}))
  except KeyboardInterrupt:
    pass
  if not counts:
    print("No CAN at all: is the car on (pandad running)?")
  with open(path, 'w') as f:
    f.write(json.dumps({'frames': {f'{b}:{a}': n for (b, a), n in counts.items()}}) + '\n')
    f.write('\n'.join(lines) + ('\n' if lines else ''))
  return path


def main(argv: list[str]) -> None:
  if len(argv) > 1:
    path = Path(argv[1])
  else:
    secs = os.environ.get('SECONDS_LIMIT')
    path = record(float(secs) if secs else None)
  frames, counts = load(path)
  print(f"{path}: {len(frames)} changed frames, {len(counts)} messages")
  report(candidates(frames, counts))


if __name__ == '__main__':
  main(sys.argv)
