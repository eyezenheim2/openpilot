"""The driving screen's tap bar has two screens, one at a time: CAMERA OFFSET (the one a tap opens) and SPEAKER VOLUME
(the narrator's voice, DriveNarrationVolume, % of the alert sounds; openpilot's own alerts set their loudness from the
cabin noise). Planted steering's DAMPING and CENTERING screens were here until Dec 20 2026; those settings are still in
Developer. While the bar is open a left swipe goes to the next screen and a right swipe back (from CAMERA OFFSET it
closes the bar); this comes before the bookmark swipe. Each screen looks like the camera offset bar: the value, - and +
on either side (a tap on the left half steps it down, the right half up), the name under it, and a dot for each screen."""
import raylib_nb as rl

PAGES = ("CAMERA OFFSET", "SPEAKER VOLUME")
VOLUME_PARAM, VOLUME_STEP, VOLUME_MIN, VOLUME_MAX, VOLUME_DEFAULT = "DriveNarrationVolume", 10, 10, 100, 80
SWIPE_MIN_DX = 80  # px sideways (and more sideways than up or down) for a swipe between screens
GREEN, GREY = rl.Color(0, 220, 80, 255), rl.Color(120, 125, 125, 255)
DOT_ON, DOT_OFF = rl.Color(255, 255, 255, 255), rl.Color(90, 95, 100, 255)


def swipe(page: int, dx: float, dy: float) -> int | None:
  """The screen a swipe goes to (-1: close the bar), or None if it isn't a sideways swipe."""
  if abs(dx) < SWIPE_MIN_DX or abs(dx) <= abs(dy):
    return None
  return min(page + 1, len(PAGES) - 1) if dx < 0 else page - 1


def volume_now(params) -> int:
  try:
    v = params.get(VOLUME_PARAM, return_default=True)
    v = VOLUME_DEFAULT if v is None else int(v)
  except (TypeError, ValueError):
    v = VOLUME_DEFAULT
  return min(max(v, VOLUME_MIN), VOLUME_MAX)


def step_volume(params, up: bool) -> int:
  """SPEAKER VOLUME one step down (the left half) or up (the right half). The new volume."""
  v = min(max(volume_now(params) + (VOLUME_STEP if up else -VOLUME_STEP), VOLUME_MIN), VOLUME_MAX)
  params.put(VOLUME_PARAM, v)
  return v


def bar_box(rect: rl.Rectangle) -> tuple[float, float]:
  """(top, height): the camera offset bar's black band."""
  height = min(rect.height * 0.80, max(160.0, rect.height * 0.40))
  return rect.y + (rect.height - height) / 2, height


def draw_dots(rect: rl.Rectangle, page: int, count: int = len(PAGES)) -> None:
  top, height = bar_box(rect)
  y, gap = top + height * 0.90, 22
  x0 = rect.x + rect.width / 2 - gap * (count - 1) / 2
  for i in range(count):
    rl.draw_circle(int(x0 + i * gap), int(y), 6 if i == page else 5, DOT_ON if i == page else DOT_OFF)


def draw_volume(params, rect: rl.Rectangle, font, measure) -> None:
  """SPEAKER VOLUME, laid out like the camera offset bar (measure: measure_text_cached). A grey - or + at the end of
  its range."""
  top, height = bar_box(rect)
  rl.draw_rectangle_rec(rl.Rectangle(rect.x, top, rect.width, height), rl.BLACK)
  volume = volume_now(params)
  value = f"{volume}%"
  m = measure(font, value, 82, 0)
  rl.draw_text_ex(font, value, rl.Vector2(rect.x + (rect.width - m.x) / 2, top + height * 0.24), 82, 0, rl.WHITE)
  for symbol, x, more in (("-", rect.x + rect.width * 0.16, volume > VOLUME_MIN), ("+", rect.x + rect.width * 0.84, volume < VOLUME_MAX)):
    m = measure(font, symbol, 68, 0)
    rl.draw_text_ex(font, symbol, rl.Vector2(x - m.x / 2, top + (height - m.y) / 2), 68, 0, GREEN if more else GREY)
  m = measure(font, PAGES[1], 22, 0)
  rl.draw_text_ex(font, PAGES[1], rl.Vector2(rect.x + (rect.width - m.x) / 2, top + height * 0.72), 22, 0, rl.WHITE)
  draw_dots(rect, 1)
