"""Home sentry's low-res video: the road, wide and driver cameras side by side in one picture, straight from camerad.

  +----------+----------+
  |  ROAD    |  WIDE    |     1052 x 660, 10 fps. Each camera fits its 524 x 328 square (kept in shape, centred).
  +----------+----------+     The fourth square has the date, the time and SENTRY.
  |  DRIVER  |  clock   |
  +----------+----------+

Each camera's frame is shrunk by picking pixels (no filtering) right out of camerad's NV12 buffer, so a frame of all
three costs a few ms. Two outputs per minute:
  - an MJPEG AVI (avi.py) at 1052 x 660 for the sentry folder: plays in VLC, no video encoder needed;
  - comma connect's qcamera.ts (H.264, 526 x 330 like comma's own) when PyAV with libx264 is there. That one also has
    the USB cameras (usb_share.py), each in its own square (ConnectGrid):

      up to 4 squares: 2 x 2     up to 6: 3 x 2     up to 8: 4 x 2
      road, wide, driver, then left, right, rear, front; the clock in a square left over
"""
from datetime import datetime
from fractions import Fraction
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FPS = 10
W, H = 1052, 660
TILE_W, TILE_H = 524, 328
GAP = 4
SPOTS = ((0, 0), (TILE_W + GAP, 0), (0, TILE_H + GAP), (TILE_W + GAP, TILE_H + GAP))  # road, wide, driver, clock
ROAD, WIDE, DRIVER, CLOCK = range(4)
LABELS = {ROAD: "ROAD", WIDE: "WIDE", DRIVER: "DRIVER"}
QCAM_W, QCAM_H = 526, 330  # comma connect's video size
JPEG_QUALITY = 70
TS_CODEC = {'preset': 'ultrafast', 'crf': '28', 'g': str(2 * FPS)}
BLACK_Y, GREY_C = 16, 128  # video levels (camerad's NV12 is limited range)
TEXT_Y, SHADOW_Y = 235, 16
FONTS = Path(__file__).resolve().parents[1] / 'assets' / 'fonts'
# JPEG wants full-range YCbCr: stretch the video levels
Y_FULL = np.clip((np.arange(256) - 16) * 255 / 219, 0, 255).round().astype(np.uint8)
C_FULL = np.clip((np.arange(256) - 128) * 255 / 224 + 128, 0, 255).round().astype(np.uint8)


@lru_cache(maxsize=8)
def font(size: int) -> ImageFont.FreeTypeFont:
  for path in (FONTS / 'Inter-Bold.ttf', Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')):
    try:
      return ImageFont.truetype(str(path), size)
    except OSError:
      continue
  return ImageFont.load_default(size)


def fit(w: int, h: int, tw: int = TILE_W, th: int = TILE_H) -> tuple[int, int, int, int]:
  """A w x h frame inside a tw x th square, kept in shape: (width, height, x, y), all even."""
  s = min(tw / w, th / h)
  fw, fh = max(2, int(w * s) // 2 * 2), max(2, int(h * s) // 2 * 2)
  return fw, fh, (tw - fw) // 4 * 2, (th - fh) // 4 * 2


class Shrinker:
  """Picks a camera's small picture out of an NV12 buffer of one size (rows and columns worked out once)."""
  def __init__(self, width: int, height: int, stride: int, uv_offset: int, tw: int = TILE_W, th: int = TILE_H):
    self.key = (width, height, stride, uv_offset)
    self.stride, self.uv_offset, self.height = stride, uv_offset, height
    fw, fh, self.x, self.y = fit(width, height, tw, th)
    self.rows = (np.arange(fh) * height // fh)[:, None]
    self.cols = (np.arange(fw) * width // fw)[None, :]
    self.rows2 = (np.arange(fh // 2) * (height // 2) // (fh // 2))[:, None]
    cols2 = np.arange(fw // 2) * (width // 2) // (fw // 2)
    self.u_cols, self.v_cols = (2 * cols2)[None, :], (2 * cols2 + 1)[None, :]

  def __call__(self, data) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    a = np.frombuffer(data, dtype=np.uint8)
    y = a[:self.stride * self.height].reshape(self.height, self.stride)
    uv = a[self.uv_offset:self.uv_offset + self.stride * (self.height // 2)].reshape(self.height // 2, self.stride)
    return y[self.rows, self.cols], uv[self.rows2, self.u_cols], uv[self.rows2, self.v_cols]


def _text_mask(w: int, h: int, lines: list[tuple[str, int, int, int]]) -> np.ndarray:
  """255 where the text is, 1 on its dark outline, 0 elsewhere. lines: (text, size, x, y)."""
  im = Image.new('L', (w, h), 0)
  d = ImageDraw.Draw(im)
  for text, size, x, y in lines:
    d.text((x, y), text, font=font(size), fill=255, stroke_width=2, stroke_fill=1)
  return np.asarray(im)


class Grid:
  """The picture of all three cameras, kept as video-level YUV 4:2:0 (Y: H x W, U and V: H/2 x W/2)."""
  def __init__(self, title: str = "SENTRY"):
    self.title = title  # the clock square's heading (go_live.py: LIVE)
    self.y = np.full((H, W), BLACK_Y, np.uint8)
    self.u = np.full((H // 2, W // 2), GREY_C, np.uint8)
    self.v = np.full((H // 2, W // 2), GREY_C, np.uint8)
    self.shrinkers: dict[int, Shrinker] = {}
    self.labels = {i: _text_mask(130, 34, [(t, 22, 10, 6)]) for i, t in LABELS.items()}
    self.clock_for = ""
    for i in LABELS:
      self._label(i)

  def _label(self, i: int) -> None:
    m, (x, y) = self.labels[i], SPOTS[i]
    r = self.y[y:y + m.shape[0], x:x + m.shape[1]]
    r[m == 255] = TEXT_Y
    r[m == 1] = SHADOW_Y

  def put(self, i: int, buf) -> None:
    """Camera i's newest frame (a VisionBuf: data, width, height, stride, uv_offset)."""
    key = (buf.width, buf.height, buf.stride, buf.uv_offset)
    s = self.shrinkers.get(i)
    if s is None or s.key != key:
      s = self.shrinkers[i] = Shrinker(*key)
      self.blank(i)  # the old picture's edges, if the size changed
    py, pu, pv = s(buf.data)
    x, y = SPOTS[i][0] + s.x, SPOTS[i][1] + s.y
    self.y[y:y + py.shape[0], x:x + py.shape[1]] = py
    self.u[y // 2:y // 2 + pu.shape[0], x // 2:x // 2 + pu.shape[1]] = pu
    self.v[y // 2:y // 2 + pv.shape[0], x // 2:x // 2 + pv.shape[1]] = pv
    self._label(i)

  def blank(self, i: int) -> None:
    x, y = SPOTS[i]
    self.y[y:y + TILE_H, x:x + TILE_W] = BLACK_Y
    self.u[y // 2:(y + TILE_H) // 2, x // 2:(x + TILE_W) // 2] = GREY_C
    self.v[y // 2:(y + TILE_H) // 2, x // 2:(x + TILE_W) // 2] = GREY_C
    if i in LABELS:
      self._label(i)

  def clock(self, t: float) -> None:
    """The fourth square: SENTRY, the date and the time (redrawn when the second changes)."""
    now = datetime.fromtimestamp(t)
    s = now.strftime("%Y-%m-%d %H:%M:%S")
    if s == self.clock_for:
      return
    self.clock_for = s
    m = _text_mask(TILE_W, TILE_H, [(self.title, 44, 40, 70), (now.strftime("%a %b %-d %Y"), 30, 40, 150),
                                    (now.strftime("%-I:%M:%S %p"), 52, 40, 200)])
    x, y = SPOTS[CLOCK]
    r = self.y[y:y + TILE_H, x:x + TILE_W]
    r[:] = BLACK_Y
    r[m == 255] = TEXT_Y

  def jpeg(self) -> bytes:
    cb = Image.fromarray(C_FULL[self.u]).resize((W, H), Image.NEAREST)
    cr = Image.fromarray(C_FULL[self.v]).resize((W, H), Image.NEAREST)
    im = Image.merge('YCbCr', (Image.fromarray(Y_FULL[self.y]), cb, cr))
    out = BytesIO()
    im.save(out, 'JPEG', quality=JPEG_QUALITY)
    return out.getvalue()

  def yuv420p(self) -> np.ndarray:
    """The frame as PyAV's yuv420p ndarray: (H * 3/2) x W."""
    return np.concatenate([self.y, self.u.reshape(-1, W), self.v.reshape(-1, W)])


CONNECT_GAP = 2
CONNECT_LABEL = 11  # px: the AVI's labels come out this size in the comma cameras' squares too


def connect_layout(n: int, width: int = QCAM_W, height: int = QCAM_H) -> tuple[int, int, int, int]:
  """n squares in a width x height video (526 x 330: connect's): (columns, rows, square width, square height), even."""
  cols = 2 if n <= 4 else max(3, math.ceil(n / 2))
  rows = 2 if n > 1 else 1
  w = (width - CONNECT_GAP * (cols - 1)) // cols // 2 * 2
  h = (height - CONNECT_GAP * (rows - 1)) // rows // 2 * 2
  return cols, rows, w, h


def _shrink(a: np.ndarray, w: int, h: int) -> np.ndarray:
  rows = (np.arange(h) * a.shape[0] // h)[:, None]
  cols = (np.arange(w) * a.shape[1] // w)[None, :]
  return a[rows, cols]


# a full-range JPEG's YCbCr to video levels, like camerad's
Y_VIDEO = (np.arange(256) * 219 / 255 + 16).round().astype(np.uint8)
C_VIDEO = ((np.arange(256) - 128) * 224 / 255 + 128).round().astype(np.uint8)


class ConnectGrid:
  """comma connect's picture: the comma cameras' squares out of the AVI's Grid, and each USB camera's newest JPEG.
  526 x 330 for the uploaded minutes; the live view (live_grid.py) uses it at the AVI's 1052 x 660."""
  def __init__(self, width: int = QCAM_W, height: int = QCAM_H):
    self.width, self.height = width, height
    self.label_px = max(CONNECT_LABEL, round(CONNECT_LABEL * height / QCAM_H))
    self.y = np.full((height, width), BLACK_Y, np.uint8)
    self.u = np.full((height // 2, width // 2), GREY_C, np.uint8)
    self.v = np.full((height // 2, width // 2), GREY_C, np.uint8)
    self.usb: dict[str, tuple[int, np.ndarray, np.ndarray, np.ndarray]] = {}  # name -> (mtime_ns, Y, U, V) at size
    self.usb_size = (0, 0)
    self.labels: dict[str, np.ndarray] = {}

  def _label(self, text: str) -> np.ndarray:
    if text not in self.labels:
      lw, lh = self.label_px * 7, round(self.label_px * 1.7)
      m = _text_mask(lw, lh, [(text, self.label_px, 5, 3)])
      used = np.nonzero(m.any(axis=0))[0]
      self.labels[text] = m[:, :min(lw, int(used[-1]) + 5 if len(used) else lw)]
    return self.labels[text]

  def _usb_frame(self, name: str, path: Path, mtime_ns: int, w: int, h: int):
    """The camera's frame fitted in w x h, as video-level Y, U, V (decoded again only when it's a new one)."""
    old = self.usb.get(name)
    if old is not None and old[0] == mtime_ns and self.usb_size == (w, h):
      return old[1:]
    try:
      im = Image.open(path)
      im.draft('YCbCr', (w, h))  # JPEG: decoded straight at 1/2, 1/4 or 1/8 size: a few ms
      im = im.convert('YCbCr')
    except (OSError, ValueError, SyntaxError):
      return old[1:] if old is not None else None
    fw, fh, _, _ = fit(im.width, im.height, w, h)
    a = np.asarray(im.resize((fw, fh), Image.BILINEAR))
    y, u, v = Y_VIDEO[a[..., 0]], C_VIDEO[a[::2, ::2, 1]], C_VIDEO[a[::2, ::2, 2]]
    self.usb[name] = (mtime_ns, y, u, v)
    return y, u, v

  def _put(self, x: int, y: int, w: int, h: int, py, pu, pv, label: str | None, box: bool = False) -> None:
    fw, fh = py.shape[1], py.shape[0]
    x, y = x + (w - fw) // 4 * 2, y + (h - fh) // 4 * 2
    self.y[y:y + fh, x:x + fw] = py
    self.u[y // 2:y // 2 + pu.shape[0], x // 2:x // 2 + pu.shape[1]] = pu
    self.v[y // 2:y // 2 + pv.shape[0], x // 2:x // 2 + pv.shape[1]] = pv
    if label:
      m = self._label(label)
      r = self.y[y:y + m.shape[0], x:x + m.shape[1]]
      mm = m[:r.shape[0], :r.shape[1]]
      if box:  # over the AVI's own (shrunk) label
        r[:] = BLACK_Y
        self.u[y // 2:(y + r.shape[0]) // 2, x // 2:(x + r.shape[1]) // 2] = GREY_C
        self.v[y // 2:(y + r.shape[0]) // 2, x // 2:(x + r.shape[1]) // 2] = GREY_C
      r[mm == 255] = TEXT_Y
      r[mm == 1] = SHADOW_Y

  def compose(self, grid: 'Grid', usb: list[tuple[str, Path, int]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The frame (Y, U, V planes, width x height): the three comma cameras, then usb (usb_share.fresh())."""
    from openpilot.selfdrive.dashcam import usb_share
    n = 3 + len(usb)
    cols, rows, w, h = connect_layout(n + 1 if n % 2 else n, self.width, self.height)  # odd: a square for the clock
    if self.usb_size != (w, h):
      self.usb = {}
    self.usb_size = (w, h)
    self.y[:] = BLACK_Y
    self.u[:] = GREY_C
    self.v[:] = GREY_C
    squares = [(i, None) for i in (ROAD, WIDE, DRIVER)] + [(None, u) for u in usb]
    if n % 2:
      squares.append((CLOCK, None))
    for k, (cam, u) in enumerate(squares):
      x, y = (k % cols) * (w + CONNECT_GAP), (k // cols) * (h + CONNECT_GAP)
      if cam is not None:  # one of the AVI's squares (its label and the clock come with it)
        gx, gy = SPOTS[cam]
        fw, fh, _, _ = fit(TILE_W, TILE_H, w, h)
        py = _shrink(grid.y[gy:gy + TILE_H, gx:gx + TILE_W], fw, fh)
        pu = _shrink(grid.u[gy // 2:(gy + TILE_H) // 2, gx // 2:(gx + TILE_W) // 2], fw // 2, fh // 2)
        pv = _shrink(grid.v[gy // 2:(gy + TILE_H) // 2, gx // 2:(gx + TILE_W) // 2], fw // 2, fh // 2)
        self._put(x, y, w, h, py, pu, pv, LABELS.get(cam) if cols > 2 else None, box=True)  # 2 x 2: the AVI's own
      else:
        name, path, mtime_ns = u
        f = self._usb_frame(name, path, mtime_ns, w, h)
        if f is not None:
          self._put(x, y, w, h, *f, usb_share.LABELS.get(name, name.upper()))
    return self.y, self.u, self.v


def video_frame(av, planes: tuple[np.ndarray, np.ndarray, np.ndarray]):
  """A yuv420p VideoFrame from Y, U, V planes (each row padded to the frame's own line size)."""
  h, w = planes[0].shape
  f = av.VideoFrame(w, h, 'yuv420p')
  for plane, a in zip(f.planes, planes, strict=True):
    if plane.line_size != a.shape[1]:
      a = np.pad(a, ((0, 0), (0, plane.line_size - a.shape[1])))
    plane.update(np.ascontiguousarray(a).tobytes())
  return f


class TsWriter:
  """comma connect's qcamera.ts for one minute: H.264 at 526 x 330, frames timed by when they were taken."""
  def __init__(self, path: Path, av):
    self.av = av
    self.c = av.open(str(path), 'w', format='mpegts')
    self.s = self.c.add_stream('libx264', rate=FPS, options=dict(TS_CODEC))
    self.s.width, self.s.height, self.s.pix_fmt = QCAM_W, QCAM_H, 'yuv420p'
    self.s.codec_context.time_base = Fraction(1, FPS)
    self.s.codec_context.thread_count = 1
    self.t0: float | None = None
    self.last_pts = -1
    self.frames = 0

  def add(self, planes: tuple[np.ndarray, np.ndarray, np.ndarray], t: float) -> None:
    """planes: the 526 x 330 frame's Y, U, V (ConnectGrid.compose)."""
    self.t0 = t if self.t0 is None else self.t0
    pts = round((t - self.t0) * FPS)
    if pts <= self.last_pts:
      return
    f = video_frame(self.av, planes)
    f.pts, f.time_base = pts, Fraction(1, FPS)
    self.c.mux(self.s.encode(f))
    self.last_pts = pts
    self.frames += 1

  def close(self) -> None:
    try:
      self.c.mux(self.s.encode(None))
    finally:
      self.c.close()
