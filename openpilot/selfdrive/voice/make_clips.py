#!/usr/bin/env python3
"""The assistant's narrator clips: every line she says (voiced.LINES), plus the narrator's lines made on the comma
(narration_text.ON_DEVICE_CLIPS: "Updating fingerprint.", "Car recognized.", "Red light, stopping." ...), in all four narrator voices, so she answers out loud
instead of with a chime. Run once on the comma while it's online (it fetches Piper and its LibriTTS voice, ~80 MB,
into /data/voice/piper); clips already there are kept (--force remakes them):

  cd /data/openpilot && python3 -m openpilot.selfdrive.voice.make_clips

The narrator's voices are Piper's LibriTTS voice (CC BY 4.0), one speaker each (narration_text.VOICES). The clips are
made like the narrator's own: 22050 Hz mono 16-bit, the silence at either end trimmed, the same peak level.
"""
import argparse
import json
import subprocess
import sys
import urllib.request
import wave
from pathlib import Path

import numpy as np

from openpilot.selfdrive.voice.voiced import LINES
from openpilot.selfdrive.ui.narration_text import ON_DEVICE_CLIPS, VOICES, clip_name

NARRATION = Path(__file__).resolve().parents[1] / 'assets' / 'sounds' / 'narration'
PIPER_DIR = Path('/data/voice/piper')
MODEL = 'en_US-libritts_r-medium.onnx'
MODEL_URL = 'https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/libritts_r/medium/'
RATE = 22050
PEAK = 29162  # the narrator's clips' peak
SILENCE = 300  # |sample| below this at the ends is trimmed
EDGE_S = 0.02  # kept around the speech


PYLIB = Path('/data/voice/pylib')  # piper-tts goes here: the comma's Python (/usr/local/venv) is read-only


def ensure_piper(lib: Path = PYLIB):
  """Piper from /data/voice/pylib, installed there the first time. Only piper-tts and pathvalidate: its other
  dependencies (onnxruntime, numpy) are the comma's own."""
  if str(lib) not in sys.path:
    sys.path.insert(0, str(lib))
  try:
    import piper  # noqa: F401
  except ImportError:
    print(f"installing piper-tts into {lib} ...")
    lib.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '--target', str(lib), 'piper-tts', 'pathvalidate'],
                   check=True)
    import importlib
    importlib.invalidate_caches()


def ensure_model(d: Path) -> Path:
  d.mkdir(parents=True, exist_ok=True)
  for f in (MODEL, MODEL + '.json'):
    out = d / f
    if not out.exists() or out.stat().st_size == 0:
      print(f"downloading {f} ...")
      tmp = out.with_suffix(out.suffix + '.part')
      urllib.request.urlretrieve(MODEL_URL + f, tmp)
      tmp.replace(out)
  return d / MODEL


def finish(x: np.ndarray, rate: int) -> np.ndarray:
  """Float audio -> the narrator's format: RATE, ends trimmed, peak at PEAK, int16."""
  x = np.asarray(x, dtype=np.float64)
  if rate != RATE and len(x):
    n = int(round(len(x) * RATE / rate))
    x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
  peak = np.max(np.abs(x)) if len(x) else 0.0
  if peak <= 0:
    return np.zeros(0, dtype=np.int16)
  x = x * (PEAK / peak)
  loud = np.flatnonzero(np.abs(x) >= SILENCE)
  edge = int(EDGE_S * RATE)
  x = x[max(0, loud[0] - edge):loud[-1] + 1 + edge]
  return np.clip(np.round(x), -32768, 32767).astype(np.int16)


def write_wav(path: Path, x: np.ndarray) -> None:
  tmp = path.with_suffix('.tmp')
  with wave.open(str(tmp), 'wb') as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(RATE)
    w.writeframes(x.tobytes())
  tmp.replace(path)


def synth(voice, text: str, speaker_id: int) -> tuple[np.ndarray, int]:
  from piper import SynthesisConfig
  chunks = list(voice.synthesize(text, syn_config=SynthesisConfig(speaker_id=speaker_id)))
  rate = chunks[0].sample_rate if chunks else RATE
  x = np.concatenate([c.audio_float_array for c in chunks]) if chunks else np.zeros(0)
  return x, rate


def speaker_index(cfg: dict, speaker: int) -> int | None:
  """The model's index for a LibriTTS speaker (its speaker_id_map), else the number itself if it's a valid index."""
  m = cfg.get('speaker_id_map') or {}
  if str(speaker) in m:
    return int(m[str(speaker)])
  return speaker if 0 <= speaker < int(cfg.get('num_speakers', 0)) else None


def todo(lines, voices, narration: Path, force: bool) -> list[tuple[str, str, Path]]:
  """(voice dir, line, clip path) for every clip still to make."""
  out = []
  for vdir, _label, _speaker in voices:
    for line in lines:
      path = narration / vdir / f"{clip_name(line)}.wav"
      if force or not path.exists():
        out.append((vdir, line, path))
  return out


def main() -> None:
  from openpilot.selfdrive.voice.voiced import move_old_root
  move_old_root()  # /data/stella -> /data/voice, if voiced hasn't run since the rename
  ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  ap.add_argument('--force', action='store_true', help="remake clips that are already there")
  args = ap.parse_args()

  jobs = todo(LINES + ON_DEVICE_CLIPS, VOICES, NARRATION, args.force)
  if not jobs:
    print("all of the assistant's clips are there")
    return
  ensure_piper()
  from piper import PiperVoice
  model = ensure_model(PIPER_DIR)
  cfg = json.loads(Path(str(model) + '.json').read_text())
  voice = PiperVoice.load(str(model))
  sids = {d: speaker_index(cfg, spk) for d, _label, spk in VOICES}
  for i, (vdir, line, path) in enumerate(jobs, 1):
    if sids[vdir] is None:
      print(f"skipped {vdir}: its speaker isn't in the model")
      continue
    x, rate = synth(voice, line, sids[vdir])
    path.parent.mkdir(parents=True, exist_ok=True)
    write_wav(path, finish(x, rate))
    print(f"[{i}/{len(jobs)}] {vdir}/{path.name}  \"{line}\"")
  print("done: the assistant answers in the narrator's voice now (no reboot needed)")


if __name__ == '__main__':
  main()
