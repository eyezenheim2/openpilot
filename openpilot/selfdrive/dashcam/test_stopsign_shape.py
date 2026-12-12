"""Stop signs by their look (stopsign_shape.py), on drawn street scenes at the sign check's picture size."""
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from openpilot.selfdrive.dashcam import stopsign_shape as ss
from openpilot.selfdrive.dashcam import stopsignd

W, H = ss.SIGN_SIZE
RED, WHITE = (190, 30, 40), (240, 240, 240)


def _street(night=False):
  im = Image.new('RGB', (W, H))
  d = ImageDraw.Draw(im)
  for y in range(H // 2):  # sky, then the road from the horizon down
    t = y / (H / 2)
    d.line([(0, y), (W, y)], fill=(20, 22, 30) if night else (int(120 + 60 * t), int(160 + 40 * t), int(220 + 20 * t)))
  d.rectangle([0, H // 2, W, H], fill=(25, 25, 25) if night else (95, 95, 100))
  d.rectangle([0, int(H * 0.3), 250, H // 2], fill=(10, 15, 10) if night else (40, 80, 40))  # trees
  d.rectangle([1000, int(H * 0.25), W, H // 2], fill=(15, 15, 18) if night else (150, 140, 130))  # a building
  return im


def _octagon(cx, cy, r, sx=1.0):
  a = np.deg2rad(22.5 + 45 * np.arange(8))
  return [(cx + sx * r * np.cos(t), cy + r * np.sin(t)) for t in a]


def _stop_sign(im, cx, cy, size, sx=1.0, red=RED, white=WHITE, text='STOP'):
  """A sign `size` px tall on a post, drawn 4x and shrunk (soft edges like a camera's)."""
  big = 4
  r = size / 2 / np.cos(np.deg2rad(22.5)) * big
  S = int(size * big * 1.3) + 8
  layer = Image.new('RGBA', (S, S), (0, 0, 0, 0))
  d = ImageDraw.Draw(layer)
  c = S / 2
  d.polygon(_octagon(c, c, r, sx), fill=white + (255,))
  d.polygon(_octagon(c, c, r * 0.9, sx), fill=red + (255,))
  if text:
    f = ImageFont.load_default(size=int(size * big * 0.36))
    tw = d.textlength(text, font=f)
    t = Image.new('RGBA', (int(tw) + 4, int(size * big * 0.5)), (0, 0, 0, 0))
    ImageDraw.Draw(t).text((2, 0), text, font=f, fill=white + (255,))
    t = t.resize((max(1, int(t.width * sx * 0.95 * (2 * r * 0.78) / tw)), t.height))
    layer.alpha_composite(t, (int(c - t.width / 2), int(c - t.height * 0.45)))
  layer = layer.resize((S // big, S // big), Image.LANCZOS)
  im.paste(layer, (int(cx - S / big / 2), int(cy - S / big / 2)), layer)
  ImageDraw.Draw(im).rectangle([cx - max(1, size // 20), cy + size / 2 + 1, cx + max(1, size // 20), max(cy + size, H // 2 + size * 2)],
                               fill=(120, 120, 120))


def _finish(im, night=False, seed=0):
  a = np.asarray(im.filter(ImageFilter.GaussianBlur(0.6))).astype(np.int16)
  a += np.random.default_rng(seed).integers(-4, 5, a.shape, dtype=np.int16)
  if night:
    a = (a * 0.8).astype(np.int16)
  return np.clip(a, 0, 255).astype(np.uint8)


def _scene(draw, night=False):
  im = _street(night)
  draw(ImageDraw.Draw(im), im)
  return _finish(im, night)


SIGNS = {
  'close': lambda d, im: _stop_sign(im, 900, 250, 100),
  'mid': lambda d, im: _stop_sign(im, 800, 300, 40),
  'far (~40 m)': lambda d, im: _stop_sign(im, 760, 320, 24),
  'turned toward a diagonal street': lambda d, im: _stop_sign(im, 900, 280, 60, sx=0.72),
  'on the left': lambda d, im: _stop_sign(im, 300, 250, 60),
  'faded pink': lambda d, im: _stop_sign(im, 900, 280, 50, red=(200, 95, 105)),
  'in the shade': lambda d, im: _stop_sign(im, 900, 280, 50, red=(100, 30, 35), white=(150, 150, 150)),
}


@pytest.mark.parametrize('name', list(SIGNS))
def test_finds_the_stop_sign(name):
  found = ss.find_stop_signs_shape(_scene(SIGNS[name]))
  assert len(found) == 1, name
  assert found[0][0] >= stopsignd.MIN_SCORE


def test_finds_it_at_night_in_the_headlights():
  rgb = _scene(lambda d, im: _stop_sign(im, 900, 280, 50, red=(150, 25, 30), white=(200, 200, 200)), night=True)
  assert len(ss.find_stop_signs_shape(rgb)) == 1


def test_the_box_is_the_sign():
  score, (x0, y0, x1, y1) = ss.find_stop_signs_shape(_scene(SIGNS['close']))[0]
  assert abs((x0 + x1) / 2 - 900) < 6 and abs((y0 + y1) / 2 - 250) < 6 and 85 <= y1 - y0 <= 100


def _dne(d, im):
  cx, cy, size = 900, 280, 60
  d.ellipse([cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2], fill=WHITE)
  d.ellipse([cx - size * 0.45, cy - size * 0.45, cx + size * 0.45, cy + size * 0.45], fill=RED)
  d.rectangle([cx - size * 0.35, cy - size * 0.08, cx + size * 0.35, cy + size * 0.08], fill=WHITE)


def _red_car(cx, bottom, w):
  def draw(d, im):
    d.rectangle([cx - w / 2, bottom - w * 0.6, cx + w / 2, bottom], fill=(170, 25, 30))
    d.rectangle([cx - w * 0.4, bottom - w * 0.55, cx + w * 0.4, bottom - w * 0.35], fill=(30, 30, 40))
  return draw


def _tail_lights(d, im):
  for x in (580, 700):
    d.ellipse([x - 14, 463, x + 14, 477], fill=(255, 40, 40))
    d.ellipse([x - 5, 468, x + 5, 472], fill=(255, 230, 230))


def _red_lamp(d, im):  # a red traffic light at night: a red ring round a blown-out white middle
  d.rectangle([626, 108, 654, 164], fill=(5, 5, 5))
  d.ellipse([629, 139, 651, 161], fill=(230, 30, 40))
  d.ellipse([634, 144, 646, 156], fill=(255, 250, 250))


def _billboard(text, w, h):
  def draw(d, im):
    d.rectangle([700, 150, 700 + w, 150 + h], fill=RED)
    d.text((700 + w * 0.1, 150 + h * 0.2), text, font=ImageFont.load_default(size=int(h * 0.5)), fill=WHITE)
  return draw


NOT_SIGNS = {
  'do not enter': (_dne, False),
  'red car ahead': (_red_car(640, 560, 300), False),
  'red car far ahead': (_red_car(640, 430, 60), False),
  'tail lights at night': (_tail_lights, True),
  'red traffic light at night': (_red_lamp, True),
  'red billboard': (_billboard('SALE', 120, 80), False),
  'square red sign saying STOP': (_billboard('STOP', 80, 80), False),
  'cross street sign seen edge-on': (lambda d, im: _stop_sign(im, 900, 280, 60, sx=0.35), False),
  'too far to read': (lambda d, im: _stop_sign(im, 760, 320, 16), False),
  'a red octagon without letters': (lambda d, im: _stop_sign(im, 900, 280, 60, text=''), False),
}


@pytest.mark.parametrize('name', list(NOT_SIGNS))
def test_not_a_stop_sign(name):
  draw, night = NOT_SIGNS[name]
  assert ss.find_stop_signs_shape(_scene(draw, night)) == [], name


def test_a_sign_below_the_horizon_isnt_one():
  # a STOP painted on a truck's tailgate or a sign lying in the road: below the camera, so not a sign on a post
  assert ss.find_stop_signs_shape(_scene(lambda d, im: _stop_sign(im, 640, 520, 60))) == []


def test_a_picture_full_of_red_is_skipped():
  rgb = _scene(lambda d, im: d.rectangle([0, 40, W, int(H * 0.55)], fill=RED))
  assert ss.find_stop_signs_shape(rgb) == []


def test_blobs_join_diagonal_steps_and_keep_apart_others():
  m = np.zeros((6, 8), bool)
  m[0, 0] = m[1, 1] = m[2, 2] = True  # one diagonal line
  m[0, 6:8] = m[1, 6:8] = True  # another blob
  got = sorted(ss.blobs(m, 1))
  assert got == [(0, 0, 3, 3, 3), (6, 0, 8, 2, 4)]


def test_the_detector_without_yolo_needs_no_model_and_reports_like_yolo():
  det = stopsignd.ShapeDetector()  # no onnxruntime, no model file
  big = _scene(SIGNS['close'])
  small = np.asarray(Image.fromarray(big).resize(stopsignd.DECODE_SIZE))
  found, red = det.detect_all(small, False, None, big)
  assert red is None and len(found) == 1
  score, (x0, y0, x1, y1) = found[0]
  assert abs((x0 + x1) / 2 - 450) < 4 and 42 <= y1 - y0 <= 50  # in the small picture's pixels, like YOLO's boxes
  raw = stopsignd.payload(found)
  assert stopsignd.parse(raw) and raw[3] == (y1 - y0) // 4
  confirm = stopsignd.Confirm()
  assert not confirm.update(bool(found), 0.0) and confirm.update(bool(det.detect_all(small, False, None, big)[0]), 0.3)


def test_the_detector_without_yolo_still_reads_traffic_lights():
  det = stopsignd.ShapeDetector()
  rgb = _scene(lambda d, im: None)
  found, red = det.detect_all(rgb, True, rgb, rgb)
  assert found == [] and red is None and det.last_state == (None, None)
