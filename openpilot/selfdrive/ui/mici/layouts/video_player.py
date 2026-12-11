"""The last drive's video on the comma's screen, GoPro style, while parked: over SSH, `touch /dev/shm/dashcam_play`.

selfdrive/dashcam/player.py does the work in its own process (started when this opens, stopped when it closes): it
finds the newest drive on the USB card (or the comma), mounting the card again if it was put away, and writes the
picture to /dev/shm. This only draws it and sends what's touched:
- tap the picture: pause / play (at the end, play starts over)
- drag along the bar at the bottom: anywhere in the drive (the whole drive is one bar, minute after minute)
- the letters at the top right: which camera (F front, L left, R right, B back), when there's more than one
- swipe down from the top: close. Driving off closes it too (the main layout pops everything when the car moves).
The time at the top left is when that moment was filmed.
"""
import json
import os
import struct
import subprocess
import sys
import threading
import time

import numpy as np
import raylib_nb as rl

from openpilot.common.basedir import BASEDIR
from openpilot.selfdrive.dashcam import player as video
from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialogBase
from openpilot.system.ui.lib.application import FontWeight, MouseEvent, gui_app
from openpilot.system.ui.lib.polygon import draw_polygon
from openpilot.system.ui.lib.text_measure import measure_text_cached

OPEN_PATH = '/dev/shm/dashcam_play'  # `touch /dev/shm/dashcam_play` over SSH opens the player (main.py looks for it)
OPEN_CHECK_S = 0.5
HEARTBEAT_S = 0.5
STATUS_EVERY = 0.2
FRAME_EVERY = 1 / 30
SEEK_EVERY = 0.08  # s between seeks sent while dragging
SCREEN_ON_S = 600  # the screen stays on this long while the player is open (it'd turn off after 30 s offroad)
TAP_MOVE = 24  # px: a press that moved less than this is a tap
BAR_ZONE = 0.68  # the bottom part of the screen (below where a swipe down starts) is the slider
CAM_LETTERS = {'front': 'F', 'left': 'L', 'right': 'R', 'rear': 'B'}
CHIP_W, CHIP_H = 44, 38
AMBER = rl.Color(255, 176, 0, 255)
SHADE = rl.Color(0, 0, 0, 150)


def _triangle(points: list[tuple[float, float]]) -> None:
  """A white play sign. raylib_nb has no draw_triangle (calling it crashes the whole UI): a filled polygon instead."""
  draw_polygon(rl.Rectangle(0, 0, gui_app.width, gui_app.height), np.array(points, dtype=np.float32), color=rl.WHITE)


def fmt_pos(s: float) -> str:
  s = max(0, int(s))
  h, m, sec = s // 3600, (s // 60) % 60, s % 60
  return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_clock(wall: float) -> str:
  t = time.localtime(wall)
  hour = t.tm_hour % 12 or 12
  return f"{time.strftime('%b', t)} {t.tm_mday}  {hour}:{t.tm_min:02d}:{t.tm_sec:02d} {'PM' if t.tm_hour >= 12 else 'AM'}"


class OpenRequest:
  """Opening the player from SSH: `touch /dev/shm/dashcam_play`. True once per touch (the file is removed)."""

  def __init__(self, path: str = OPEN_PATH):
    self._path = path
    self._next = 0.0

  def check(self) -> bool:
    now = time.monotonic()
    if now < self._next:
      return False
    self._next = now + OPEN_CHECK_S
    try:
      os.remove(self._path)
      return True
    except OSError:
      return False


class VideoPlayerDialog(BigDialogBase):
  def __init__(self):
    super().__init__()
    self._proc: subprocess.Popen | None = None
    self._reset()

  def _reset(self) -> None:
    self._status: dict | None = None
    self._dead = False
    self._opened = time.monotonic()
    self._tex: rl.Texture | None = None
    self._tex_size = (0, 0)
    self._counter = -1
    self._cam: str | None = None
    self._playing = True
    self._seek: float | None = None
    self._seek_t = 0.0
    self._seq = 0
    self._dirty = True
    self._next_beat = self._next_status = self._next_frame = self._next_seek = 0.0
    self._press: tuple[float, float] | None = None
    self._scrubbing = False
    self._scrub_pos = 0.0
    self._was_playing = True

  # ---------------------------------------------------------------- the player process

  def show_event(self):
    super().show_event()
    self._reset()
    for p in (video.STATUS_PATH, video.FRAME_PATH):
      try:
        os.remove(p)  # nothing from the last time
      except OSError:
        pass
    self._send(force=True)
    try:
      self._proc = subprocess.Popen([sys.executable, '-m', 'openpilot.selfdrive.dashcam.player'], cwd=BASEDIR,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
    except OSError:
      self._proc = None
    from openpilot.selfdrive.ui.ui_state import device
    device.set_override_interactive_timeout(SCREEN_ON_S)

  def hide_event(self):
    super().hide_event()
    proc, self._proc = self._proc, None
    if proc is not None:
      proc.terminate()  # it puts the card away again (if it took it out) on its way out
      threading.Thread(target=self._reap, args=(proc,), daemon=True).start()
    try:
      with open(video.CMD_PATH, 'w') as f:
        json.dump({'alive': 0}, f)
    except OSError:
      pass
    if self._tex is not None:
      rl.unload_texture(self._tex)
      self._tex = None
    from openpilot.selfdrive.ui.ui_state import device
    device.set_override_interactive_timeout(None)

  @staticmethod
  def _reap(proc: subprocess.Popen) -> None:
    try:
      proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
      proc.kill()
      proc.wait()

  def _send(self, force: bool = False) -> None:
    now = time.monotonic()
    if not (force or self._dirty or now >= self._next_beat):
      return
    self._next_beat = now + HEARTBEAT_S
    self._dirty = False
    cmd = {'alive': now, 'cam': self._cam, 'seek': self._seek, 'seq': self._seq, 'playing': self._playing}
    tmp = f"{video.CMD_PATH}.ui.tmp"
    try:
      with open(tmp, 'w') as f:
        json.dump(cmd, f)
      os.replace(tmp, video.CMD_PATH)
    except OSError:
      pass

  def _seek_to(self, pos: float) -> None:
    self._seek, self._seq, self._dirty = pos, self._seq + 1, True
    self._seek_t = time.monotonic()

  def _read(self) -> None:
    now = time.monotonic()
    if now >= self._next_status and not self._dead:
      self._next_status = now + STATUS_EVERY
      st = video.read_json(video.STATUS_PATH)
      if st is not None and float(st.get('time', 0)) >= self._opened - 1:  # only this player's, not an old one's
        self._status = st
        if self._cam is None and st.get('cam'):
          self._cam = st['cam']
        if st.get('state') == 'ready' and not st.get('playing') and self._playing and not self._scrubbing and \
           float(st.get('pos', 0)) >= float(st.get('duration') or 0) - 0.5:
          self._playing = False  # it reached the end of the drive
    if now >= self._next_frame:
      self._next_frame = now + FRAME_EVERY
      try:
        with open(video.FRAME_PATH, 'rb') as f:
          data = f.read()
        w, h, counter = video.HEADER.unpack_from(data)
        pixels = data[video.HEADER.size:]
        if counter != self._counter and len(pixels) == w * h * 4:
          if self._tex is None or self._tex_size != (w, h):
            if self._tex is not None:
              rl.unload_texture(self._tex)
            img = rl.gen_image_color(w, h, rl.BLACK)
            self._tex = rl.load_texture_from_image(img)
            rl.set_texture_filter(self._tex, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
            rl.unload_image(img)
            self._tex_size = (w, h)
          rl.update_texture(self._tex, pixels)
          self._counter = counter
      except (OSError, struct.error, ValueError):
        pass

  def _update_state(self):
    super()._update_state()
    self._read()
    if self._scrubbing and time.monotonic() >= self._next_seek:
      self._next_seek = time.monotonic() + SEEK_EVERY
      if self._seek != self._scrub_pos:
        self._seek_to(self._scrub_pos)
    self._send()
    state = (self._status or {}).get('state')
    if state not in ('none', 'error') and (self._proc is None or self._proc.poll() is not None):
      self._status = {'state': 'error', 'msg': "Couldn't play the video"}  # it didn't start, or it stopped
      self._dead = True

  # ---------------------------------------------------------------- touch

  def _ready(self) -> bool:
    return (self._status or {}).get('state') == 'ready'

  def _bar(self) -> rl.Rectangle:
    r = self._rect
    return rl.Rectangle(r.x + 70, r.y + r.height - 30, r.width - 90, 8)

  def _chips(self) -> list[tuple[str, rl.Rectangle]]:
    cams = (self._status or {}).get('cams') or []
    if len(cams) < 2:
      return []
    r = self._rect
    x = r.x + r.width - 8 - len(cams) * (CHIP_W + 6) + 6
    return [(c, rl.Rectangle(x + i * (CHIP_W + 6), r.y + 8, CHIP_W, CHIP_H)) for i, c in enumerate(cams)]

  def _pos_at(self, x: float) -> float:
    bar = self._bar()
    frac = min(max((x - bar.x) / bar.width, 0.0), 1.0)
    return frac * float((self._status or {}).get('duration') or 0)

  def _handle_mouse_event(self, mouse_event: MouseEvent) -> None:
    super()._handle_mouse_event(mouse_event)  # swipe down from the top closes it
    pos = mouse_event.pos
    if mouse_event.left_pressed:
      self._press = (pos.x, pos.y)
      if self._ready() and pos.y - self._rect.y > self._rect.height * BAR_ZONE:
        self._scrubbing, self._was_playing = True, self._playing
        self._playing, self._dirty = False, True
        self._scrub_pos = self._pos_at(pos.x)
        self._seek_to(self._scrub_pos)
    elif mouse_event.left_down and self._scrubbing:
      self._scrub_pos = self._pos_at(pos.x)
    elif mouse_event.left_released:
      press, self._press = self._press, None
      if self._scrubbing:
        self._scrubbing = False
        self._scrub_pos = self._pos_at(pos.x)
        self._seek_to(self._scrub_pos)
        self._playing = self._was_playing
        return
      if press is None or self.is_dismissing or abs(pos.x - press[0]) > TAP_MOVE or abs(pos.y - press[1]) > TAP_MOVE:
        return
      if not self._ready():
        return
      for cam, chip in self._chips():
        if rl.check_collision_point_rec(rl.Vector2(pos.x, pos.y), rl.Rectangle(chip.x - 4, chip.y - 4, chip.width + 8, chip.height + 8)):
          self._cam, self._dirty = cam, True
          return
      self._playing, self._dirty = not self._playing, True

  # ---------------------------------------------------------------- drawing

  def _text(self, text: str, x: float, y: float, size: int, color=rl.WHITE, weight=FontWeight.SEMI_BOLD) -> float:
    font = gui_app.font(weight)
    rl.draw_text_ex(font, text, rl.Vector2(x, y), size, 0, color)
    return measure_text_cached(font, text, size, 0).x

  def _render(self, _):
    r = self._rect
    rl.draw_rectangle_rec(r, rl.BLACK)
    st = self._status or {}
    if self._tex is not None:
      tw, th = self._tex_size
      scale = min(r.width / tw, r.height / th)
      dw, dh = tw * scale, th * scale
      rl.draw_texture_pro(self._tex, rl.Rectangle(0, 0, tw, th),
                          rl.Rectangle(r.x + (r.width - dw) / 2, r.y + (r.height - dh) / 2, dw, dh),
                          rl.Vector2(0, 0), 0.0, rl.WHITE)

    if not self._ready():
      msg = st.get('msg') or "Opening the video"
      font = gui_app.font(FontWeight.SEMI_BOLD)
      w = measure_text_cached(font, msg, 36, 0).x
      self._text(msg, r.x + (r.width - w) / 2, r.y + r.height / 2 - 18, 36)
      return

    duration = float(st.get('duration') or 0)
    if self._scrubbing:
      pos = self._scrub_pos
    elif self._seek is not None and time.monotonic() - self._seek_t < 0.6:
      pos = self._seek  # just let go: the player's catching up
    else:
      pos = float(st.get('pos', 0))

    # when it was filmed, top left
    rl.draw_rectangle_rec(rl.Rectangle(r.x, r.y, r.width, 54), rl.Color(0, 0, 0, 110))
    self._text(fmt_clock(float(st.get('start', 0)) + pos), r.x + 12, r.y + 14, 26)

    # cameras, top right
    for cam, chip in self._chips():
      on = cam == (self._cam or st.get('cam'))
      rl.draw_rectangle_rounded(chip, 0.3, 6, AMBER if on else rl.Color(60, 60, 60, 220))
      letter = CAM_LETTERS.get(cam, cam[:1].upper())
      font = gui_app.font(FontWeight.BOLD)
      lw = measure_text_cached(font, letter, 28, 0).x
      self._text(letter, chip.x + (chip.width - lw) / 2, chip.y + 5, 28, rl.BLACK if on else rl.WHITE, FontWeight.BOLD)

    # paused: a big play sign in the middle
    if not self._playing and not self._scrubbing:
      cx, cy = r.x + r.width / 2, r.y + r.height / 2 - 6
      rl.draw_circle(int(cx), int(cy), 40, SHADE)
      _triangle([(cx - 13, cy - 22), (cx - 13, cy + 22), (cx + 23, cy)])

    # the slider, along the bottom
    rl.draw_rectangle_rec(rl.Rectangle(r.x, r.y + r.height - 62, r.width, 62), rl.Color(0, 0, 0, 120))
    if self._playing:  # pause sign
      rl.draw_rectangle_rec(rl.Rectangle(r.x + 18, r.y + r.height - 42, 8, 28), rl.WHITE)
      rl.draw_rectangle_rec(rl.Rectangle(r.x + 32, r.y + r.height - 42, 8, 28), rl.WHITE)
    else:
      bx, by = r.x + 18, r.y + r.height - 42
      _triangle([(bx, by), (bx, by + 28), (bx + 24, by + 14)])
    bar = self._bar()
    frac = min(max(pos / duration, 0.0), 1.0) if duration > 0 else 0.0
    rl.draw_rectangle_rounded(bar, 1.0, 6, rl.Color(255, 255, 255, 70))
    rl.draw_rectangle_rounded(rl.Rectangle(bar.x, bar.y, bar.width * frac, bar.height), 1.0, 6, AMBER)
    rl.draw_circle(int(bar.x + bar.width * frac), int(bar.y + bar.height / 2), 16 if self._scrubbing else 11, rl.WHITE)
    label = f"{fmt_pos(pos)} / {fmt_pos(duration)}"
    font = gui_app.font(FontWeight.SEMI_BOLD)
    lw = measure_text_cached(font, label, 24, 0).x
    self._text(label, bar.x + bar.width - lw, bar.y - 30, 24, rl.Color(230, 230, 230, 255))
