"""Scroll wheel recorder: picks out a byte that changes in a few bursts, not counters, checksums or steady signals."""
import json

from openpilot.selfdrive.car import scroll_rec as sr


def _drive(tmp_path):
  """60 s at 50 Hz: a counter byte, a steady signal byte, and a 'wheel' byte rolled up x5, down x5, pressed x3."""
  frames, counts, wheel = [], {}, 0
  events = {10.0 + i: 1 for i in range(5)} | {25.0 + i: -1 for i in range(5)} | {40.0 + i: 'press' for i in range(3)}
  for n in range(3000):
    t = n / 50
    for k, v in list(events.items()):
      if abs(t - k) < 1e-9:
        wheel = (wheel + v) % 256 if v != 'press' else wheel ^ 0x80
    frames.append({'t': t, 'bus': 0, 'addr': 0x123, 'dat': bytes([n % 4, 7, wheel])})  # counter, steady, wheel
    frames.append({'t': t, 'bus': 1, 'addr': 0x456, 'dat': bytes([int(t * 10) % 256])})  # a moving signal
  counts = {(0, 0x123): 3000, (1, 0x456): 3000}
  path = tmp_path / 'scroll.jsonl'
  with open(path, 'w') as f:
    f.write(json.dumps({'frames': {f'{b}:{a}': n for (b, a), n in counts.items()}}) + '\n')
    for fr in frames:
      f.write(json.dumps({'t': fr['t'], 'bus': fr['bus'], 'addr': fr['addr'], 'dat': fr['dat'].hex()}) + '\n')
  return path


def test_finds_the_wheel_in_three_bursts(tmp_path):
  frames, counts = sr.load(_drive(tmp_path))
  cands = sr.candidates(frames, counts)
  assert cands and (cands[0]['bus'], cands[0]['addr'], cands[0]['byte']) == (0, 0x123, 2)
  assert [n for _, n, _ in cands[0]['bursts']] == [5, 5, 3]
  assert not any(c['addr'] == 0x456 or c['byte'] in (0, 1) for c in cands)  # the counter, the steady byte, the signal


def test_says_so_when_nothing_moved():
  out = []
  sr.report([], out.append)
  assert "isn't on a bus the comma sees" in out[0]
